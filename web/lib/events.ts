/**
 * K2 — the kernel event stream client.
 *
 * ONE EventSource over `/events/stream` (the ledger journal) shared by every
 * panel, replacing the seven independent setInterval polling loops. Panels
 * subscribe with a filter and refetch when a relevant event lands; each keeps
 * only a SLOW fallback interval for resilience (stream down ≠ stale UI).
 *
 * Lifecycle: connects on the first subscriber, disconnects when the last one
 * leaves, auto-reconnects with backoff and resumes from the last seen seq so
 * a dropped connection loses nothing (the journal is append-only).
 *
 * ONE STREAM PER BROWSER, NOT PER TAB (R8, the 2026-12-08 audit). Each tab held its own
 * never-ending EventSource, and over HTTP/1.1 a browser opens at most six connections to a
 * host: at about six tabs every other read in every tab queued behind the streams — pages sat
 * on "Loading…" for 20–60 s while curl answered the same route in under a second. Now the tabs
 * elect a leader with a Web Lock (`navigator.locks`): the tab holding the lock opens the one
 * stream and hands each event to the others over a BroadcastChannel. When the leader closes —
 * or its last subscriber leaves — the browser releases its lock and the next waiting tab takes
 * it, reopening the stream from the last seq every tab has seen, so the handover loses nothing.
 * A browser without either API keeps one stream per tab, as before.
 */
import { getApiBase, onApiBaseChange } from "./config";
export interface KernelEvent {
  seq: number;
  at: string;
  kind: string;
  conn_id: string | null;
  canvas_id: string | null;
  job_id: string | null;
  payload: Record<string, unknown> | null;
}

interface Subscription {
  cb: (ev: KernelEvent) => void;
  kinds?: string[];        // prefix match, e.g. "exploration." matches exploration.phase
  connId?: string;
  canvasId?: string;
}

const subs = new Set<Subscription>();
let lastSeq = 0;

// This tab's own EventSource — open only while it is the leader (or cannot share).
let es: EventSource | null = null;
let retryMs = 1000;
let retryTimer: ReturnType<typeof setTimeout> | null = null;

// Sharing across tabs.
let channel: BroadcastChannel | null = null;
let joinedBase = "";
let leader = false;
let lockAbort: AbortController | null = null;
let releaseLock: (() => void) | null = null;

/** The lock and the channel are named by the backend: tabs pointed at two backends share nothing. */
export function streamName(base: string): string {
  return `pramanyx.events:${base}`;
}

function canShare(): boolean {
  return typeof BroadcastChannel !== "undefined"
    && typeof navigator !== "undefined"
    && typeof navigator.locks?.request === "function";
}

function matches(s: Subscription, ev: KernelEvent): boolean {
  if (s.kinds && !s.kinds.some(k => ev.kind === k || ev.kind.startsWith(k))) return false;
  // Unscoped events (api.started etc.) pass every scope filter.
  if (s.connId && ev.conn_id && ev.conn_id !== s.connId) return false;
  if (s.canvasId && ev.canvas_id && ev.canvas_id !== s.canvasId) return false;
  return true;
}

/** One event to this tab's subscribers — once: a seq already seen is not handed out again. */
function deliver(ev: KernelEvent) {
  if (ev.kind === "stream.open") {
    if (ev.seq) lastSeq = Math.max(lastSeq, ev.seq);
    return;
  }
  if (ev.seq) {
    if (ev.seq <= lastSeq) return;
    lastSeq = ev.seq;
  }
  for (const s of subs) {
    if (matches(s, ev)) {
      try { s.cb(ev); } catch { /* one bad subscriber must not break the bus */ }
    }
  }
}

function openStream() {
  if (es || subs.size === 0 || typeof window === "undefined") return;
  const url = `${getApiBase()}/events/stream${lastSeq ? `?since_seq=${lastSeq}` : ""}`;
  es = new EventSource(url, { withCredentials: true });
  es.onmessage = (m) => {
    retryMs = 1000;
    let ev: KernelEvent;
    try { ev = JSON.parse(m.data); } catch { return; }
    // The other tabs first, then this one's own subscribers.
    if (leader && channel) {
      try { channel.postMessage({ type: "event", ev }); } catch { /* a closed channel: the tab is leaving */ }
    }
    deliver(ev);
  };
  es.onerror = () => {
    es?.close();
    es = null;
    if (subs.size > 0 && !retryTimer) {
      retryTimer = setTimeout(() => {
        retryTimer = null;
        if (leader || !canShare()) openStream();
      }, retryMs);
      retryMs = Math.min(retryMs * 2, 30_000);
    }
  };
}

function closeStream() {
  es?.close();
  es = null;
  if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
}

/** Take part in the browser's one stream: wait for the lock, and listen to the leader meanwhile. */
function join() {
  if (subs.size === 0 || typeof window === "undefined") return;
  if (!canShare()) { openStream(); return; }
  if (channel) return;                           // already the leader, or waiting to be
  const base = getApiBase();
  const name = streamName(base);
  joinedBase = base;
  const ch = new BroadcastChannel(name);
  channel = ch;
  ch.onmessage = (m: MessageEvent) => {
    const d = m.data as { type?: string; ev?: KernelEvent } | null;
    if (!leader && d?.type === "event" && d.ev) deliver(d.ev);
  };
  const abort = new AbortController();
  lockAbort = abort;
  navigator.locks.request(name, { signal: abort.signal }, () => new Promise<void>(resolve => {
    // Granted. Is this tab still the one that asked, for this backend, with someone listening?
    if (channel !== ch || joinedBase !== base || subs.size === 0) { resolve(); return; }
    leader = true;
    releaseLock = resolve;
    openStream();
  })).catch(() => { /* AbortError: this tab stopped waiting */ });
}

/** Stop taking part: close the stream, hand the lock to the next tab, stop listening. */
function leave() {
  closeStream();
  leader = false;
  const release = releaseLock;
  releaseLock = null;
  release?.();
  lockAbort?.abort();
  lockAbort = null;
  channel?.close();
  channel = null;
  joinedBase = "";
}

function leaveIfIdle() {
  if (subs.size === 0) leave();
}

// Pointing the app at a different backend invalidates BOTH the open connection and the
// resume cursor. An EventSource keeps talking to the host it was OPENED against, so without
// this the stream would keep delivering the previous backend's journal while every fetch
// went to the new one — nothing errors, so nothing looks wrong. The lock and the channel are
// the backend's too (`streamName`), so the tab leaves the old one and joins the new.
//
// `lastSeq` has to be dropped too, and that is the half easy to miss: it is a position in
// the OLD host's append-only journal, and the new host's sequence numbers are unrelated.
// Resuming from it would silently skip events (new host further along) or replay them.
onApiBaseChange(() => {
  lastSeq = 0;
  retryMs = 1000;
  leave();
  join();             // no-op when nobody is subscribed
});

/** This tab's part in the browser's one stream — for tests and for a look from the console. */
export function eventStreamRole(): "leader" | "follower" | "own" | "idle" {
  if (subs.size === 0) return "idle";
  if (!canShare()) return "own";
  return leader ? "leader" : "follower";
}

/** Subscribe to kernel events. Returns an unsubscribe function. */
export function subscribeKernelEvents(
  cb: (ev: KernelEvent) => void,
  opts: { kinds?: string[]; connId?: string; canvasId?: string } = {},
): () => void {
  const sub: Subscription = { cb, ...opts };
  subs.add(sub);
  join();
  return () => {
    subs.delete(sub);
    leaveIfIdle();
  };
}

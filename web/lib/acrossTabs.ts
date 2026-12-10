/**
 * One read for every tab of the browser (R8, 2026-12-08).
 *
 * The rail's counts were read by every open tab — seven reads a minute each, and again on every kernel event, so ten
 * tabs made seventy-plus reads a minute of the same seven answers, the Inbox count among them rebuilding the whole
 * Inbox each time. `readAcrossTabs(name, read, newerThan)` makes the read once for all of them: the tabs take turns
 * under a Web Lock, and the first to need it reads and keeps the answer in `localStorage` with the time it was read;
 * a tab that comes after takes that answer when it was read at or after `newerThan`, and reads afresh otherwise.
 * `onAcrossTabs` tells a tab when another one kept a newer answer, so every tab shows it at once.
 *
 * `newerThan` is the caller's freshness rule: "less than a minute old" for an interval, "read after this event" for an
 * event (`Date.now()` when it was noticed) — never older than the reason for asking. Without Web Locks or storage it
 * is a plain read. (`lib/sharedReads.ts` shares a read in flight within ONE tab; this shares an answer across tabs.)
 */
const PREFIX = "pramanyx.acrossTabs:";

interface Kept<T> { at: number; value: T }

function keptOf<T>(name: string): Kept<T> | null {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(PREFIX + name) : null;
    if (!raw) return null;
    const kept = JSON.parse(raw) as Kept<T>;
    return typeof kept?.at === "number" ? kept : null;
  } catch {
    return null;
  }
}

export async function readAcrossTabs<T>(name: string, read: () => Promise<T>, newerThan: number): Promise<T> {
  const turn = async (): Promise<T> => {
    const kept = keptOf<T>(name);
    if (kept && kept.at >= newerThan) return kept.value;
    const value = await read();
    try { localStorage.setItem(PREFIX + name, JSON.stringify({ at: Date.now(), value })); } catch { /* no storage: this tab alone */ }
    return value;
  };
  const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
  if (typeof locks?.request !== "function") return turn();
  return locks.request(PREFIX + name, turn) as Promise<T>;
}

/** Called with the value another tab kept under `name`. Returns the unsubscribe. */
export function onAcrossTabs<T>(name: string, cb: (value: T) => void): () => void {
  if (typeof window === "undefined") return () => {};
  const on = (e: StorageEvent) => {
    if (e.key !== PREFIX + name || !e.newValue) return;
    try {
      const kept = JSON.parse(e.newValue) as Kept<T>;
      cb(kept.value);
    } catch { /* not ours to read */ }
  };
  window.addEventListener("storage", on);
  return () => window.removeEventListener("storage", on);
}

/**
 * One live event stream per browser, however many tabs (R8, the 2026-12-08 audit): at about six tabs the
 * per-tab streams used up the browser's six connections to the API and every page hung on "Loading…".
 *
 * Each "tab" here is its own copy of `lib/events.ts` (`vi.resetModules`), as two tabs each load their own. They
 * share what two tabs of one browser share: the Web Lock manager and the BroadcastChannel. The EventSource is a
 * fake that counts what is open.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Mod = typeof import("./events");

class FakeEventSource {
  static all: FakeEventSource[] = [];
  url: string;
  closed = false;
  onmessage: ((m: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(url: string) {
    this.url = url;
    FakeEventSource.all.push(this);
  }
  close() { this.closed = true; }
  emit(ev: object) { this.onmessage?.({ data: JSON.stringify(ev) }); }
  static open() { return FakeEventSource.all.filter(e => !e.closed); }
}

/** The browser's lock manager: one holder per name, the rest wait in order. `drop` is a tab closing — the browser
 *  lets go of what it held. */
function fakeLocks() {
  const held = new Map<string, { release: () => void }>();
  const queue = new Map<string, Array<() => void>>();
  const grantNext = (name: string) => {
    const q = queue.get(name) || [];
    const next = q.shift();
    if (next) next();
  };
  return {
    held,
    request(name: string, opts: { signal?: AbortSignal }, cb: () => Promise<void>) {
      return new Promise<void>((resolve, reject) => {
        const grant = () => {
          let done = false;
          const release = () => {
            if (done) return;
            done = true;
            held.delete(name);
            resolve();
            grantNext(name);
          };
          held.set(name, { release });
          cb().then(release, release);
        };
        opts.signal?.addEventListener("abort", () => {
          const q = queue.get(name) || [];
          const i = q.indexOf(grant);
          if (i >= 0) { q.splice(i, 1); reject(new DOMException("aborted", "AbortError")); }
        });
        if (!held.has(name)) grant();
        else queue.set(name, [...(queue.get(name) || []), grant]);
      });
    },
    drop(name: string) { held.get(name)?.release(); },
  };
}

const tick = () => new Promise(r => setTimeout(r, 5));

async function openTab(): Promise<Mod> {
  vi.resetModules();
  return await import("./events");
}

let locks: ReturnType<typeof fakeLocks>;

beforeEach(() => {
  FakeEventSource.all = [];
  locks = fakeLocks();
  vi.stubGlobal("window", globalThis);
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("navigator", { locks });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("one event stream shared by every tab", () => {
  it("ten tabs open ONE stream, and every tab hears each event once", async () => {
    const tabs: Mod[] = [];
    for (let i = 0; i < 10; i++) tabs.push(await openTab());     // one at a time: each its own copy, as a tab is
    expect(new Set(tabs).size).toBe(10);
    const heard: number[][] = tabs.map(() => []);
    const offs = tabs.map((t, i) => t.subscribeKernelEvents(ev => heard[i].push(ev.seq)));
    await tick();
    expect(FakeEventSource.open()).toHaveLength(1);
    expect(tabs.filter(t => t.eventStreamRole() === "leader")).toHaveLength(1);

    const es = FakeEventSource.open()[0];
    es.emit({ kind: "stream.open", seq: 10 });
    es.emit({ seq: 11, at: "", kind: "monitor.alert", conn_id: null, canvas_id: null, job_id: null, payload: null });
    es.emit({ seq: 11, at: "", kind: "monitor.alert", conn_id: null, canvas_id: null, job_id: null, payload: null });
    await tick();
    expect(heard.every(h => h.length === 1 && h[0] === 11)).toBe(true);
    offs.forEach(off => off());
  });

  it("when the leader's tab closes, the next tab opens the stream from where every tab had got to", async () => {
    const a = await openTab();
    const b = await openTab();
    const heardB: number[] = [];
    a.subscribeKernelEvents(() => {});
    b.subscribeKernelEvents(ev => heardB.push(ev.seq));
    await tick();
    expect(a.eventStreamRole()).toBe("leader");
    expect(b.eventStreamRole()).toBe("follower");
    const first = FakeEventSource.open()[0];
    first.emit({ seq: 41, at: "", kind: "monitor.alert", conn_id: null, canvas_id: null, job_id: null, payload: null });
    await tick();
    expect(heardB).toEqual([41]);

    // The tab is closed: its stream goes with it and the browser releases its lock.
    first.close();
    locks.drop(a.streamName("http://localhost:8000"));
    await tick();
    expect(b.eventStreamRole()).toBe("leader");
    const open = FakeEventSource.open();
    expect(open).toHaveLength(1);
    expect(open[0].url).toContain("since_seq=41");
  });

  it("a leader whose last subscriber leaves hands the stream on", async () => {
    const a = await openTab();
    const b = await openTab();
    const offA = a.subscribeKernelEvents(() => {});
    b.subscribeKernelEvents(() => {});
    await tick();
    offA();
    await tick();
    expect(a.eventStreamRole()).toBe("idle");
    expect(b.eventStreamRole()).toBe("leader");
    expect(FakeEventSource.open()).toHaveLength(1);
  });

  it("a browser without Web Locks keeps a stream per tab, as before", async () => {
    vi.stubGlobal("navigator", {});
    const a = await openTab();
    a.subscribeKernelEvents(() => {});
    expect(a.eventStreamRole()).toBe("own");
    expect(FakeEventSource.open()).toHaveLength(1);
  });
});

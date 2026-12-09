/**
 * The rail's counts read once for every tab (R8): ten tabs made seventy reads a minute of the same seven answers.
 * The tabs here share what two tabs of a browser share — `localStorage` and the Web Lock manager.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readAcrossTabs } from "./acrossTabs";

function fakeStorage() {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) };
}

/** One holder at a time, the rest in order — what `navigator.locks.request` promises. */
function fakeLocks() {
  let tail: Promise<unknown> = Promise.resolve();
  return {
    request(_name: string, cb: () => Promise<unknown>) {
      const run = tail.then(() => cb());
      tail = run.catch(() => undefined);
      return run;
    },
  };
}

beforeEach(() => {
  vi.stubGlobal("localStorage", fakeStorage());
  vi.stubGlobal("navigator", { locks: fakeLocks() });
});
afterEach(() => vi.unstubAllGlobals());

describe("readAcrossTabs", () => {
  it("ten tabs asking at once for a minute-fresh reading make ONE read and all get its answer", async () => {
    let reads = 0;
    const read = async () => { reads += 1; return { needsYou: 3 }; };
    const now = Date.now();
    const got = await Promise.all(Array.from({ length: 10 }, () => readAcrossTabs("counts", read, now - 55_000)));
    expect(reads).toBe(1);
    expect(got.every(g => g.needsYou === 3)).toBe(true);
  });

  it("after an event, a reading made before it does not stand — it is read again, once", async () => {
    let reads = 0;
    const read = async () => { reads += 1; return reads; };
    await readAcrossTabs("counts", read, Date.now() - 55_000);
    await new Promise(r => setTimeout(r, 5));
    const event = Date.now();
    const after = await Promise.all([readAcrossTabs("counts", read, event), readAcrossTabs("counts", read, event)]);
    expect(reads).toBe(2);
    expect(after).toEqual([2, 2]);
  });

  it("a failed read keeps nothing, and the next asker reads again", async () => {
    let reads = 0;
    const failing = async () => { reads += 1; throw new Error("down"); };
    await expect(readAcrossTabs("counts", failing, 0)).rejects.toThrow("down");
    await expect(readAcrossTabs("counts", failing, 0)).rejects.toThrow("down");
    expect(reads).toBe(2);
  });

  it("without Web Locks each tab reads for itself", async () => {
    vi.stubGlobal("navigator", {});
    let reads = 0;
    await readAcrossTabs("counts", async () => ++reads, Date.now());
    expect(reads).toBe(1);
  });
});

import { afterEach, describe, expect, it, vi } from "vitest";
import { whenShown } from "./whenShown";

/** A document whose visibility the test sets, with its own visibilitychange listeners. */
function fakeDocument(state: "visible" | "hidden") {
  const listeners = new Set<() => void>();
  const doc = {
    visibilityState: state,
    addEventListener: (_: string, f: () => void) => listeners.add(f),
    removeEventListener: (_: string, f: () => void) => listeners.delete(f),
    show() { doc.visibilityState = "visible"; listeners.forEach(f => f()); },
    hide() { doc.visibilityState = "hidden"; listeners.forEach(f => f()); },
  };
  vi.stubGlobal("document", doc);
  return doc;
}

afterEach(() => vi.unstubAllGlobals());

describe("whenShown", () => {
  it("runs at once in a tab a person can see", () => {
    fakeDocument("visible");
    const fn = vi.fn();
    whenShown(fn).due();
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("reads nothing while hidden, and once — not once per tick — when shown again", () => {
    const doc = fakeDocument("hidden");
    const fn = vi.fn();
    const w = whenShown(fn);
    for (let i = 0; i < 10; i++) w.due();      // ten minutes in the background
    expect(fn).not.toHaveBeenCalled();
    doc.show();
    expect(fn).toHaveBeenCalledTimes(1);
    doc.hide();
    doc.show();                                 // nothing fell due meanwhile
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("is forgotten when stopped", () => {
    const doc = fakeDocument("hidden");
    const fn = vi.fn();
    const w = whenShown(fn);
    w.due();
    w.stop();
    doc.show();
    expect(fn).not.toHaveBeenCalled();
  });
});

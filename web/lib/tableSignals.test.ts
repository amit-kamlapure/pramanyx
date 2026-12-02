import { describe, expect, it } from "vitest";

import { holds, signalOf, withSignals, type TableSignal } from "@/lib/tableSignals";

const DESK: TableSignal = { name: "Signal", rules: [
  { when: [{ column: "gap", op: ">=", value: 2 }], label: "Investigate", tone: "bad" },
  { when: [{ column: "change", op: ">", value: 0 }, { column: "gap", op: "<=", value: 0 }], label: "Promote", tone: "good" },
], otherwise: { label: "Watch", tone: "neutral" } };

describe("a table's signals", () => {
  it("compares numbers as numbers, words as words, and never holds of an empty cell", () => {
    expect(holds("2.5", ">=", 2)).toBe(true);
    expect(holds(10, "<", "9")).toBe(false);
    expect(holds("Jeans", "=", "jeans")).toBe(true);
    expect(holds("Fashion Hoodies", "contains", "hood")).toBe(true);
    expect(holds(null, "!=", 1)).toBe(false);
    expect(holds("", "=", "")).toBe(false);
  });

  it("gives the first rule whose every condition holds, else otherwise", () => {
    expect(signalOf(DESK, { change: 0.9, gap: 2.2 })?.label).toBe("Investigate");
    expect(signalOf(DESK, { change: 0.5, gap: -3.4 })).toEqual({ label: "Promote", tone: "good" });
    expect(signalOf(DESK, { change: 0.5, gap: 0.3 })?.label).toBe("Watch");
    expect(signalOf({ name: "S", rules: DESK.rules }, { change: 0.5, gap: 0.3 })).toBeNull();
  });

  it("adds rule columns to the rows and keeps the tones of each signal column", () => {
    const out = withSignals(["category", "change", "gap"], [["Jeans", 0.75, 0.3], ["Swim", 0.55, -3.4]],
      [DESK, { name: "category", from: "category", tones: { Swim: "info" } }]);
    expect(out.columns).toEqual(["category", "change", "gap", "Signal"]);
    expect(out.rows.map(r => r[3])).toEqual(["Watch", "Promote"]);
    expect(out.tones).toEqual({ category: { Swim: "info" }, Signal: { Investigate: "bad", Promote: "good", Watch: "neutral" } });
    expect(out.said).toEqual([]);
  });

  it("says a signal that reads what the table does not hold, and draws a table with none as it was", () => {
    expect(withSignals(["a"], [[1]], [{ name: "x", from: "b" }]).said[0]).toContain("reads the column b");
    const same = withSignals(["a"], [[1]], null);
    expect(same.columns).toEqual(["a"]);
  });
});

/** A worked column's formula (2026-12-03, Pricing What-if on a canvas): read by these rules, nothing else runs. */
import { describe, expect, it } from "vitest";

import { evalFormula, formulaReads, parseFormula, readFormula } from "@/lib/dashboards/formula";

const row: Record<string, unknown> = { sales: "200", units: 4, cost: 90, period: "2025-12-01 00:00:00+00:00", category: "Jeans" };
const vals: Record<string, unknown> = { price: 10, growth: 2, discount: -5, measure: "Units" };
const run = (src: string, r = row) => evalFormula(parseFormula(src), n => r[n], n => vals[n]);

describe("a formula", () => {
  it("does arithmetic in the usual order, ^ binding to the right", () => {
    expect(run("1 + 2 * 3")).toBe(7);
    expect(run("(1 + 2) * 3")).toBe(9);
    expect(run("2 ^ 3 ^ 2")).toBe(512);
    expect(run("-2 ^ 2")).toBe(-4);
    expect(run("10 - 4 - 3")).toBe(3);
    expect(run("1 = 2 - 1")).toBe(1);
  });

  it("reads the row's columns and the canvas's values — a scenario's sales, grown two months", () => {
    expect(run("sales * (1 + @price / 100) * (1 + @growth / 100) ^ 2")).toBeCloseTo(200 * 1.1 * 1.0404, 9);
    expect(run("max(0, @discount) / 100")).toBe(0);
    expect(run("clip(@discount, 0, 3)")).toBe(0);
  });

  it("chooses with if, comparing words", () => {
    expect(run('if(@measure = "Units", units, sales)')).toBe(4);
    expect(run('if(category != "Jeans", 1, 0)')).toBe(0);
  });

  it("counts months and days between days", () => {
    expect(run('months_between("2025-12-01", period)')).toBe(0);
    expect(run('months_between(period, "2026-05-15")')).toBe(5);
    expect(run('days_between("2025-11-30", period)')).toBe(1);
    expect(run("add_months(period, 12)")).toBe("2026-12-01");
  });

  it("gives nothing, never a made-up zero, for what it cannot work out", () => {
    expect(run("sales / 0")).toBeNull();
    expect(run("margin + 1")).toBeNull();
    expect(run("category * 2")).toBeNull();
  });

  it("says why it cannot be read", () => {
    expect(readFormula("sales *")).toEqual({ problem: "The formula ends too soon." });
    expect(readFormula("eval(1)")).toMatchObject({ problem: expect.stringMatching(/^There is no function "eval"/) });
    expect(readFormula("clip(1, 2)")).toEqual({ problem: "clip takes clip(x, low, high): x held between low and high." });
    expect(readFormula("a ; b")).toEqual({ problem: '";" is not part of a formula.' });
  });

  it("names what it reads", () => {
    expect(formulaReads(parseFormula("if(@m = 'x', sales, units * @price)"))).toEqual({ columns: ["sales", "units"], values: ["m", "price"] });
  });
});

/** A what-if worked out on a view's rows (2026-12-03, Pricing What-if on a canvas): added up by, against a baseline, and
 *  each saved scenario read again with its own values. */
import { describe, expect, it } from "vitest";

import type { QueryShown } from "@/lib/api";
import { addedUp, shapeAnswer, typedColumns } from "@/lib/dashboards/answerShape";
import { scenarioTable } from "@/lib/dashboards/scenarioCompare";

const COLS = ["period", "category", "sales", "cost"];
const ROWS: unknown[][] = [
  ["2025-12-01", "Jeans", 100, 40], ["2025-12-01", "Tops", 50, 20],
  ["2026-01-01", "Jeans", 200, 80], ["2026-01-01", "Tops", 60, 30],
];
const BASE: QueryShown = { as: "table", summed: false, x: "", bucket: "", series: [], split: "", top: 5, segments: "stacked", running: false,
  labels: false, columns: [], sort: "", descending: false, label: "" };
const SCENARIO: QueryShown = { ...BASE,
  worked: [
    { name: "ahead", op: "formula", column: "", expr: 'months_between("2025-12-01", period) + 1' },
    { name: "scn_sales", op: "formula", column: "", expr: "sales * (1 + @price / 100)" },
    { name: "scn_margin", op: "formula", column: "", expr: "scn_sales - cost" },
    { name: "base_margin", op: "formula", column: "", expr: "sales - cost" },
  ],
  where: [{ column: "ahead", op: "<=", value: { value_from: "horizon" } }],
};

describe("rows added up by a column", () => {
  it("is one row a group, its numbers summed and its words kept", () => {
    expect(addedUp(COLS, ROWS, ["category"])).toEqual([["2025-12-01", "Jeans", 300, 120], ["2025-12-01", "Tops", 110, 50]]);
  });

  it("draws a category's months of a scenario as one row", () => {
    const shown = { ...SCENARIO, where: [{ column: "ahead", op: "<=" as const, value: 2 }], totals_by: ["category"], columns: ["category", "scn_sales"],
      worked: SCENARIO.worked!.map(w => ({ ...w, bound: { price: 10 } })) };
    const got = shapeAnswer(typedColumns(COLS, ROWS), ROWS, shown);
    const rows = got.as === "table" ? got.rows.map(r => [r[0], Math.round(Number(r[1]) * 100) / 100]) : [];
    expect(rows).toEqual([["Jeans", 330], ["Tops", 121]]);
  });
});

describe("a figure read against another column", () => {
  it("adds both up and says the second is its baseline", () => {
    const shown: QueryShown = { ...SCENARIO, as: "figure", from: "sum", series: [{ column: "scn_sales", agg: "sum" }], against: "sales",
      where: [], worked: SCENARIO.worked!.map(w => ({ ...w, bound: { price: -10 } })) };
    const got = shapeAnswer(typedColumns(COLS, ROWS), ROWS, shown);
    expect(got).toMatchObject({ as: "figure", prior: { value: 410, period: "baseline" } });
    expect((got as { value: number }).value).toBeCloseTo(369, 9);
  });
});

describe("saved scenarios compared", () => {
  it("works each out with its own values — the rest as they hold now — against its baseline", () => {
    const t = scenarioTable({ columns: COLS, rows: ROWS }, SCENARIO,
      [{ name: "Scenario 1", values: { price: 10 } }, { name: "Scenario 2", values: { price: -10, horizon: 2 } }],
      [{ column: "scn_sales", against: "sales", label: "Net sales", format: "money" }, { column: "scn_margin", against: "base_margin", label: "Margin" }],
      [{ name: "price", label: "Price change", unit: "number" }], n => ({ horizon: 1, price: 0 } as Record<string, unknown>)[n], "USD");
    expect(t.columns).toEqual(["Scenario", "Price change", "Net sales", "Net sales change", "Margin", "Margin change"]);
    expect(t.units).toEqual({ "Price change": "number", "Net sales": "currency:USD", "Net sales change": "currency:USD",
      Margin: "number", "Margin change": "number" });
    // the first: one month ahead (the horizon as it holds now), prices up a tenth
    expect(t.rows[0].map(v => (typeof v === "number" ? Math.round(v * 100) / 100 : v))).toEqual(["Scenario 1", 10, 165, 15, 105, 15]);
    // the second: its own horizon, two months, prices down a tenth
    expect(t.rows[1].map(v => (typeof v === "number" ? Math.round(v * 100) / 100 : v))).toEqual(["Scenario 2", -10, 369, -41, 199, -41]);
  });
});

describe("what reads a value", () => {
  it("counts a view whose formulas read it, and the sliders that move it (2026-12-03: every slider was said “not used yet”)", async () => {
    const { readersOf } = await import("@/lib/dashboards/sets");
    const spec = {
      values: {}, sets: {}, queries: {},
      elements: {
        sales: { type: "QueryView", props: { query: "q", shown: { worked: [{ name: "s", op: "formula", column: "", expr: "sales * (1 + @price / 100)" }] } }, children: [] },
        sliders: { type: "ScenarioInputs", props: { values: ["price", "growth"] }, children: [] },
        map: { type: "QueryView", props: { query: "q", shown: { split: "@value:layer" } }, children: [] },
      },
    };
    // a map coloured by the column a value names reads it (2026-12-03: Layer said "not used yet")
    expect(readersOf(spec as never, "layer").elements).toEqual(["map"]);
    expect(readersOf(spec as never, "price").elements).toEqual(["sales", "sliders"]);
    expect(readersOf(spec as never, "growth").elements).toEqual(["sliders"]);
    expect(readersOf(spec as never, "horizon").elements).toEqual([]);
  });
});

describe("a query written as SQL", () => {
  it("is asked with a value holding nothing as nothing — NULL in the statement — never waiting on it (2026-12-03)", async () => {
    const { askedArgs } = await import("@/components/dashboards/QueryViewPiece");
    const def = { label: "Mine", op: "sql" as const, args: { sql: "SELECT 1 WHERE ({{centre}} IS NULL OR name = {{centre}})" } };
    expect(askedArgs(def, () => "", [], () => "text")).toEqual({ args: { sql: def.args.sql, values: { centre: { kind: "text", value: null } } }, waiting: [] });
    expect(askedArgs(def, () => "Houston TX", [], () => "text").args).toEqual({ sql: def.args.sql, values: { centre: { kind: "text", value: "Houston TX" } } });
  });
});

describe("a figure's own number", () => {
  it("is written to the digits that read: whole from 100, one decimal from 10, two below (2026-12-03: 7,142.243)", async () => {
    const { formatFigureNumber } = await import("@/lib/format");
    expect([7142.243, 42.18, 3.14159, 10089, -0.5].map(formatFigureNumber)).toEqual(["7,142", "42.2", "3.14", "10,089", "-0.5"]);
  });
});

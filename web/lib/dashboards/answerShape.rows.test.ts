/**
 * A view's own rows (2026-12-03, rebuilding Cohort Retention on the canvas by hand): only the rows where each condition
 * holds, and a figure read from them — the month-3 rows' largest share, the month-5 revenue per customer weighted by
 * the customers each cohort holds.
 */
import { describe, expect, it } from "vitest";

import { figureOf, keepRows, shapeAnswer, typedColumns } from "@/lib/dashboards/answerShape";
import type { QueryShown } from "@/lib/api";

const columns = ["cohort", "period_index", "cohort_members", "share", "revenue_per_member_to_date", "young"];
const rows: unknown[][] = [
  ["2026-01-01", 3, 1000, 0.04, 30, false], ["2026-01-01", 5, 1000, 0.05, 50, false],
  ["2026-02-01", 3, 3000, 0.06, 20, false], ["2026-02-01", 5, 3000, 0.03, 40, false],
  ["2026-03-01", 3, 2000, null, null, true],
];
const shown = (patch: Partial<QueryShown>): QueryShown => ({
  as: "figure", summed: false, x: "", bucket: "", series: [{ column: "share", agg: "sum" }], split: "", top: 5,
  segments: "stacked", running: false, labels: false, columns: [], sort: "", descending: false, label: "", ...patch } as QueryShown);
const typed = typedColumns(columns, rows);

describe("a view's own rows", () => {
  it("keeps only those where each condition holds: numbers as numbers, yes and no as written", () => {
    expect(keepRows(columns, rows, [{ column: "period_index", op: "=", value: 3 }])).toHaveLength(3);
    expect(keepRows(columns, rows, [{ column: "period_index", op: "=", value: "3" }, { column: "young", op: "=", value: false }])).toHaveLength(2);
    expect(keepRows(columns, rows, [{ column: "cohort_members", op: ">=", value: 2000 }])).toHaveLength(3);
    // a yes-or-no column, as a person types it in the editor's box
    expect(keepRows(columns, rows, [{ column: "young", op: "=", value: "yes" }])).toHaveLength(1);
    expect(keepRows(columns, rows, [{ column: "young", op: "=", value: "true" }])).toHaveLength(1);
    expect(keepRows(columns, rows, [{ column: "young", op: "=", value: "No" }])).toHaveLength(4);
    // a condition on a column the query does not return keeps nothing — never every row
    expect(keepRows(columns, rows, [{ column: "gone", op: "=", value: 1 }])).toEqual([]);
  });

  it("reads a figure from them: the month-3 rows' largest share; the month-5 value per customer, weighted by cohort", () => {
    const best = shapeAnswer(typed, rows, shown({ where: [{ column: "period_index", op: "=", value: 3 }], from: "max" }));
    expect(best).toMatchObject({ as: "figure", value: 0.06 });
    const ltv = shapeAnswer(typed, rows, shown({ series: [{ column: "revenue_per_member_to_date", agg: "sum" }],
      where: [{ column: "period_index", op: "=", value: 5 }], from: "avg", weight: "cohort_members" }));
    // (50 × 1000 + 40 × 3000) / 4000 — never the plain mean of 45
    expect(ltv).toMatchObject({ as: "figure", value: 42.5 });
    const customers = shapeAnswer(typed, rows, shown({ series: [{ column: "cohort_members", agg: "sum" }],
      where: [{ column: "period_index", op: "=", value: 3 }], from: "sum" }));
    expect(customers).toMatchObject({ value: 6000 });
    // the young cell has no value: left out, never read as nought
    expect(figureOf([null, 2, 4], "avg")).toBe(3);
    expect(figureOf([null, null], "max")).toBeNull();
    expect(figureOf([null, 1], "count")).toBe(1);
  });

  it("draws a table and a chart from the rows kept too, and says when a condition names a column it does not have", () => {
    const table = shapeAnswer(typed, rows, shown({ as: "table", where: [{ column: "cohort", op: "=", value: "2026-02-01" }] }));
    expect(table.as === "table" && table.rows.map(r => r[1])).toEqual([3, 5]);
    const none = shapeAnswer(typed, rows, shown({ where: [{ column: "gone", op: "=", value: 1 }], from: "sum" }));
    expect(none.said.join(" ")).toMatch(/which the query does not return/);
  });
});

describe("a grid chosen for a cohort's rows", () => {
  it("starts with the steps along the bottom, the cohort as colour and the share as the value", async () => {
    const { gridRoles } = await import("@/components/charts/queryEditorModel");
    const cols = typedColumns(["cohort", "period_index", "period", "cohort_members", "members", "share", "revenue"],
      [["2026-01-01", 0, "2026-01-01", 1000, 1000, 1, 50], ["2026-01-01", 1, "2026-02-01", 1000, 40, 0.04, 5]]);
    const roles = gridRoles(shown({ as: "bar", x: "cohort", series: [{ column: "period_index", agg: "sum" }] }), cols);
    expect(roles).toMatchObject({ x: "period_index", split: "cohort", series: [{ column: "share" }] });
    // nothing to read the roles from: left as they were
    const plain = typedColumns(["status", "orders"], [["Complete", 3]]);
    expect(gridRoles(shown({ as: "bar", x: "status" }), plain)).toMatchObject({ x: "status" });
  });
});

describe("a table's sort", () => {
  it("puts a row missing the value last, largest first or smallest (2026-12-03: brands with no revenue led the table)", () => {
    const t = (descending: boolean) => shapeAnswer(typed, rows, shown({ as: "table", columns: ["cohort", "share"], sort: "share", descending }));
    const firstCol = (x: ReturnType<typeof shapeAnswer>) => (x as { rows: unknown[][] }).rows.map(r => r[1]);
    expect(firstCol(t(true))).toEqual([0.06, 0.05, 0.04, 0.03, null]);
    expect(firstCol(t(false))).toEqual([0.03, 0.04, 0.05, 0.06, null]);
  });
});

describe("a figure of a query compared with the period before", () => {
  it("is read against the prior beside it (2026-12-03: orders placed this month, against the month before)", () => {
    const cols = typedColumns(["orders", "orders_prior", "orders_change"], [[30, 24, 0.25]]);
    const f = shapeAnswer(cols, [[30, 24, 0.25]], shown({ as: "figure", series: [{ column: "orders", agg: "sum" }] }));
    expect(f).toMatchObject({ as: "figure", value: 30, prior: { value: 24, period: "period" } });
  });
});

describe("a figure written as its author says", () => {
  it("is a percent of a fraction when the catalogue gives its rate no unit (2026-12-03: dispatch on time read 0.828)", () => {
    const cols = typedColumns(["dispatch_on_time_rate", "dispatch_on_time_rate_prior"], [[0.828, 0.83]]);
    const f = shapeAnswer(cols, [[0.828, 0.83]], shown({ as: "figure", series: [{ column: "dispatch_on_time_rate", agg: "sum" }], format: "percent" }));
    expect(f).toMatchObject({ value: 0.828, format: "percent", prior: { value: 0.83 } });
    const plain = shapeAnswer(cols, [[0.828, 0.83]], shown({ as: "figure", series: [{ column: "dispatch_on_time_rate", agg: "sum" }] }));
    expect((plain as { format?: string }).format).toBeUndefined();
  });
});

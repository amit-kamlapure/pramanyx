/**
 * A view switched to a chart starts from a number that measures — never a step's index or an id (2026-12-03: a funnel
 * drawn by its step index stood widest at purchase).
 */
import { describe, expect, it } from "vitest";

import { setupAs } from "@/components/dashboards/QuerySetup";
import { QUERY_DEFAULT } from "@/lib/dashboards/queryShown";

const columns = [{ name: "step_index", type: "BIGINT" }, { name: "step", type: "VARCHAR" }, { name: "journeys", type: "BIGINT" },
  { name: "of_entered", type: "DOUBLE" }];

describe("a view's first chart", () => {
  it("measures the journeys, along the steps", () => {
    const s = setupAs({ ...QUERY_DEFAULT, as: "table" }, "bar", columns as never);
    expect(s.series[0].column).toBe("journeys");
    expect(s.x).toBe("step");
  });

  it("still measures the only number there is, an index or not", () => {
    const s = setupAs({ ...QUERY_DEFAULT, as: "table" }, "figure", [{ name: "period_index", type: "BIGINT" }] as never);
    expect(s.series[0].column).toBe("period_index");
  });

  it("keeps what the view works out, the rows it keeps and adds up, and its label (2026-12-03)", () => {
    const worked = [{ name: "scn_sales", op: "formula", column: "", expr: "units * 2" }];
    const where = [{ column: "ahead", op: "<=", value: { value_from: "horizon" } }];
    const s = setupAs({ ...QUERY_DEFAULT, as: "table", worked, where, totals_by: ["category"], label: "By category" } as never, "figure", columns as never);
    expect(s.as).toBe("figure");
    expect(s.worked).toEqual(worked);
    expect(s.where).toEqual(where);
    expect(s.totals_by).toEqual(["category"]);
    expect(s.label).toBe("By category");
  });
});

const ORDERS = [{ name: "order_id", type: "INT64" }, { name: "user_id", type: "INT64" }, { name: "status", type: "STRING" },
  { name: "created_at", type: "TIMESTAMP" }, { name: "num_of_item", type: "INT64" }];

describe("a new chart on a table's rows (audit 2026-12-08, A7)", () => {
  it("called \"Orders\", counts the orders — never the sum of the first number the table holds", () => {
    const s = setupAs({ ...QUERY_DEFAULT, as: "table" }, "figure", ORDERS as never, "Orders");
    expect(s.series).toEqual([{ column: "", agg: "count" }]);
  });

  it("measures the number its name names", () => {
    const items = [{ name: "id", type: "INT64" }, { name: "status", type: "STRING" }, { name: "sale_price", type: "FLOAT64" }];
    expect(setupAs({ ...QUERY_DEFAULT, as: "table" }, "figure", items as never, "Sale price").series)
      .toEqual([{ column: "sale_price", agg: "sum" }]);
  });

  it("a statement of the person's own, named by nothing, still starts from its first measure", () => {
    expect(setupAs({ ...QUERY_DEFAULT, as: "table" }, "figure", ORDERS as never).series[0].column).toBe("num_of_item");
  });
});

describe("a figure drawn as a chart keeps what it measures (audit 2026-12-08, A8)", () => {
  it("the count a person chose stays the count when the figure becomes a line", () => {
    const figure = { ...QUERY_DEFAULT, as: "figure" as const, x: "", series: [{ column: "", agg: "count" as const }] };
    const line = setupAs(figure as never, "line", ORDERS as never);
    expect(line.as).toBe("line");
    expect(line.series).toEqual([{ column: "", agg: "count" }]);
    expect(line.x).toBe("created_at");
  });

  it("a scatter's two numbers are its own", () => {
    const figure = { ...QUERY_DEFAULT, as: "figure" as const, x: "", series: [{ column: "", agg: "count" as const }] };
    expect(setupAs(figure as never, "scatter", ORDERS as never).series[0].column).not.toBe("");
  });
});

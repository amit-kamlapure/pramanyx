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

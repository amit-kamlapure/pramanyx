/**
 * A condition's day read from a value and moved some days (2026-12-03, Fulfilment Ops Command's backlog: orders placed
 * before the day after the period's last), and a canvas query of the objects themselves, each a row.
 */
import { describe, expect, it } from "vitest";

import { askedArgs } from "@/components/dashboards/QueryViewPiece";
import { checkDashboardSpec } from "@/lib/dashboards/rules";
import { cardsDashboardSpec } from "@/lib/dashboards/start";

describe("a condition's day, moved", () => {
  it("is the value's day moved its days; one with no days is the value's day", () => {
    const def = { label: "Backlog", op: "rows" as const, args: { entity: "Order", filters: [
      { path: "created_at", op: "<", value_from: "through", offset_days: 1 },
      { path: "shipped_at", op: ">=", value_from: "through" },
      { path: "shipped_at", op: "is_null" }] } };
    const { args, waiting } = askedArgs(def, n => (n === "through" ? "2026-12-01" : undefined), []);
    expect(waiting).toEqual([]);
    expect(args?.filters).toEqual([{ path: "created_at", op: "<", value: "2026-12-02" },
      { path: "shipped_at", op: ">=", value: "2026-12-01" }, { path: "shipped_at", op: "is_null" }]);
  });
});

describe("a query of the objects themselves", () => {
  it("is one a canvas holds, its conditions moved some days", () => {
    const spec = { ...cardsDashboardSpec("Ops", []),
      values: { through: { label: "Through", kind: "date", value: "2026-12-01", from: { by: "reader" } } },
      queries: { backlog: { label: "Backlog", op: "rows", args: { entity: "Order", columns: ["order_id", "created_at"], limit: 50,
        filters: [{ path: "created_at", op: "<", value_from: "through", offset_days: 1 }] } } } };
    const issues = checkDashboardSpec(spec as never).issues.filter(i => /backlog|query|op/i.test(i.message));
    expect(issues).toEqual([]);
  });
});

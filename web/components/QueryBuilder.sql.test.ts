import { describe, expect, it } from "vitest";
import { buildSql } from "./QueryBuilder";

// Audit 2026-12-08, R7a: a dimension-only query in Visual mode had no GROUP BY, so it returned every raw row (one per
// order) instead of the dimension's values.
describe("buildSql", () => {
  const dim = { id: "d1", col: "status", table: "orders" };

  it("groups a dimension with no measure", () => {
    const sql = buildSql("orders", [], [], [dim], [], [], "", 1000);
    expect(sql).toContain("GROUP BY status");
    expect(sql).toContain('FROM "orders"');   // DuckDB's dialect; the connection's door translates it
  });

  it("groups a dimension with a measure, as before", () => {
    const m = { id: "m1", col: "", table: "orders", agg: "COUNT" as const, customExpr: "", alias: "" };
    expect(buildSql("orders", [], [], [dim], [m], [], "", 1000)).toContain("GROUP BY status");
  });

  it("does not group a bare table read", () => {
    expect(buildSql("orders", [], [], [], [], [], "", 10)).not.toContain("GROUP BY");
  });
});

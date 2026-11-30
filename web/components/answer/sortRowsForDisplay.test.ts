/**
 * A result's source table lists its rows in the order its query set (theLook, 2026-11-30: "revenue by category"
 * ORDER BY revenue DESC was listed Accessories, Active, Blazers… in the app and the coworker alike — the ranking hidden).
 */
import { describe, expect, it } from "vitest";

import { sortRowsForDisplay } from "@/components/answer/ResultFigure";

const rows = [["Outerwear & Coats", 48281.45], ["Jeans", 45657.16], ["Accessories", 15555.97]];

describe("a source table's row order", () => {
  it("keeps the order the query set", () => {
    const sql = "SELECT category, SUM(x) AS revenue_usd FROM t GROUP BY 1\nORDER BY revenue_usd DESC";
    expect(sortRowsForDisplay(["category", "revenue_usd"], rows, sql).map(r => r[0])).toEqual(["Outerwear & Coats", "Jeans", "Accessories"]);
  });
  it("reads an unordered result by its labels, and ignores an ORDER BY only in a comment", () => {
    const byLabel = ["Accessories", "Jeans", "Outerwear & Coats"];
    expect(sortRowsForDisplay(["category", "revenue_usd"], rows, "SELECT category, x FROM t").map(r => r[0])).toEqual(byLabel);
    expect(sortRowsForDisplay(["category", "revenue_usd"], rows, "SELECT category, x FROM t -- order by x").map(r => r[0])).toEqual(byLabel);
    expect(sortRowsForDisplay(["category", "revenue_usd"], rows).map(r => r[0])).toEqual(byLabel);
  });
});

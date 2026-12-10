import { describe, expect, it } from "vitest";

import { tablesInSql } from "@/lib/figureSource";

describe("the tables a figure's statement read (the deep-analysis audit, 2026-12-10)", () => {
  it("names the tables, never the statement's own steps or a table function", () => {
    const sql = `WITH base AS (SELECT oi.sale_price, u.age FROM \`thelook.order_items\` oi JOIN users u ON u.id = oi.user_id
      JOIN inventory_items ii ON ii.id = oi.inventory_item_id), segments (dimension, segment) AS (SELECT 'age', age FROM base)
      SELECT * FROM segments CROSS JOIN UNNEST([1, 2]) AS n JOIN base ON TRUE`;
    expect(tablesInSql(sql)).toEqual(["order_items", "users", "inventory_items"]);
  });

  it("reads a plain statement as before", () => {
    expect(tablesInSql("SELECT * FROM orders o JOIN thelook.users u ON u.id = o.user_id")).toEqual(["orders", "users"]);
  });
});

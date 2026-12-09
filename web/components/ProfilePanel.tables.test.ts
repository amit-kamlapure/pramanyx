import { describe, expect, it } from "vitest";
import type { SchemaProfile } from "@/lib/api";
import { profileTables } from "./ProfilePanel";

// Audit 2026-12-08, R7a: Profile ▸ Tables said "No table profile yet" on theLook, whose 7 tables are profiled — the
// profile names them bare, and the schema filter ("thelook.") matched none.
const row = (table: string) => ({ table, row_count: 10, column_count: 2, computed_at: "2026-12-01" }) as unknown as SchemaProfile["tables"][number];
const col = (table: string, null_rate: number) => ({ table, column: "c", null_rate }) as unknown as SchemaProfile["columns"][number];

describe("profileTables", () => {
  it("keeps a one-dataset connection's bare tables under its schema", () => {
    const data = { available: true, tables: [row("orders"), row("users")], columns: [col("orders", 0.2)] } as SchemaProfile;
    const rows = profileTables(data, "thelook");
    expect(rows.map(r => r.name)).toEqual(["orders", "users"]);
    expect(rows[0].avgNull).toBeCloseTo(0.2);
  });

  it("narrows a connection that names tables by schema to the schema's own", () => {
    const data = { available: true, tables: [row("olist.orders"), row("uber.trips")], columns: [] } as SchemaProfile;
    expect(profileTables(data, "olist").map(r => r.name)).toEqual(["orders"]);
  });

  it("is nothing when no profile is available", () => {
    expect(profileTables({ available: false, tables: [row("orders")], columns: [] } as SchemaProfile, "x")).toEqual([]);
  });
});

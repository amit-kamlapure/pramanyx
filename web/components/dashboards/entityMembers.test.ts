/**
 * What an order reaches through its lines (2026-12-03, Fulfilment Ops Command on a canvas: orders shipped from the centre
 * a reader picked): a condition's properties only — an order kept when any of its lines holds it — offered beside its
 * own and its to-one links', never as a group.
 */
import { describe, expect, it, vi } from "vitest";

const prop = (name: string, role: string, data_type: string, is_key = false) =>
  ({ name, display_name: name, role, data_type, unit: "", is_key, null_rate: 0, description: "", source: "column" });
const link = (name: string, to: string, to_name: string, kind: "to-one" | "to-many", cardinality = kind === "to-one" ? "N:1" : "1:N") =>
  ({ name, to, to_name, kind, traversable: true, cardinality });
const TYPES: Record<string, unknown> = {
  Order: { id: "Order", object_type: "order", segments: [], properties: [prop("order_id", "key", "BIGINT", true), prop("status", "dimension", "VARCHAR")],
    links: [link("order_to_order_item", "OrderItem", "Order Line", "to-many")],
    derived: { segments: [], metrics: [], properties: [{ name: "dispatch_lag_days", kind: "property", source: "process", description: "", usable: true },
      { name: "broken_lag", kind: "property", source: "process", description: "", usable: false }] } },
  OrderItem: { id: "OrderItem", object_type: "order_item", segments: [], properties: [prop("id", "key", "BIGINT", true), prop("status", "dimension", "VARCHAR")],
    links: [link("order_item_to_order", "Order", "Order", "to-one"), link("order_item_to_inventory_item", "InventoryItem", "Inventory Unit", "to-one")] },
  InventoryItem: { id: "InventoryItem", object_type: "inventory_item", segments: [], properties: [prop("id", "key", "BIGINT", true), prop("product_brand", "dimension", "VARCHAR")],
    links: [link("stored_at", "DistributionCenter", "Distribution Center", "to-one")] },
  // a line with three objects it is one of, and the inventory unit it is one-to-one with, its link's name the longest
  Line: { id: "Line", object_type: "line", segments: [], properties: [prop("id", "key", "BIGINT", true), prop("sale_price", "measure", "DOUBLE")],
    links: [link("of_a", "Order", "Order", "to-one"), link("of_bb", "OrderItem", "Order Line", "to-one"), link("of_ccc", "DistributionCenter", "Centre", "to-one"),
      link("line_to_inventory_item", "InventoryItem", "Inventory Unit", "to-one", "1:1")] },
  DistributionCenter: { id: "DistributionCenter", object_type: "distribution_center", segments: [], properties: [prop("id", "key", "BIGINT", true), prop("name", "dimension", "VARCHAR")], links: [] },
};
vi.mock("@/lib/objectTypes", async original => ({
  ...(await original<typeof import("@/lib/objectTypes")>()),
  getProcesses: vi.fn(async () => ({ processes: [] })),
  getObjectType: vi.fn(async (name: string) => TYPES[name]),
}));

import { entityFields } from "@/components/dashboards/PieceSetup";

describe("what an object reaches through many", () => {
  it("offers a centre's name through any of an order's lines, as a condition's property", async () => {
    const ef = await entityFields("Order", "c-members");
    const members = ef.members ?? [];
    expect(members.map(m => m.path)).toEqual(expect.arrayContaining([
      "order_to_order_item.status",
      "order_to_order_item.order_item_to_inventory_item.product_brand",
      "order_to_order_item.order_item_to_inventory_item.stored_at.name",
    ]));
    const centre = members.find(m => m.path.endsWith("stored_at.name"))!;
    expect(centre.via).toBe("Distribution Center of its Inventory Unit, through any Order Line");
    // never back to the order itself, and never a group's field
    expect(members.some(m => m.path.includes("order_item_to_order."))).toBe(false);
    expect(ef.fields.some(f => f.path.startsWith("order_to_order_item."))).toBe(false);
  });
});

describe("what a process derives on an object", () => {
  it("is offered as one of its numbers, when it can be read", async () => {
    const ef = await entityFields("Order", "c-derived");
    expect(ef.fields.find(f => f.path === "dispatch_lag_days")).toMatchObject({ role: "measure", type: "DOUBLE" });
    expect(ef.fields.some(f => f.path === "broken_lag")).toBe(false);
  });
});

describe("the objects whose properties are offered", () => {
  it("offers an object it is one-to-one with past the bound — what a sum reads without counting one object a line", async () => {
    const ef = await entityFields("Line", "c-one-to-one");
    expect(ef.fields.map(f => f.path)).toEqual(expect.arrayContaining(["line_to_inventory_item.product_brand", "of_a.status", "of_ccc.name"]));
    expect(ef.fields.find(f => f.path === "line_to_inventory_item.product_brand")?.via).toBe("Inventory Unit");
  });
});

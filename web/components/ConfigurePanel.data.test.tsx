// @vitest-environment jsdom
/**
 * Configure ▸ Data ▸ Clear (audit 2026-12-08, R7a). Stored, an empty table list means EVERY table, so a Clear that saved
 * one widened a 2-table canvas to all of theLook's. Clear now leaves nothing chosen on screen, saves nothing, and says
 * what the canvas still reads; ticking a table saves that table alone. While the tables are read it says so.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const schema = vi.hoisted(() => ({ value: { schema: null as unknown, loading: true, error: null, refresh: () => {} } }));
vi.mock("@/lib/schema-context", () => ({ useRichSchema: () => schema.value }));
const api = vi.hoisted(() => ({ updateCanvas: vi.fn() }));
vi.mock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), ...api }));
vi.mock("@/components/LifecyclePanel", () => ({ LifecyclePanel: () => null }));
vi.mock("@/components/canvas/CanvasParts", () => ({ CanvasArtifacts: () => null, CanvasDocuments: () => null }));

import { ConfigurePanel } from "./ConfigurePanel";
import type { Canvas } from "@/lib/api";

const table = (name: string) => ({ name, row_count: "10", columns: [{ name: "id", type: "INTEGER", is_fk: false }] });
const TABLES = { tables: [table("orders"), table("order_items"), table("users")], joins: [] };
const canvas = { id: "c1", name: "AUDIT R7", description: "", is_legacy: false,
  scopes: [{ connection_id: "8233e4fd", schema_name: null, tables: ["orders", "order_items"] }] } as unknown as Canvas;

const open = () => {
  render(<ConfigurePanel canvas={canvas} connections={[]} onClose={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Data" }));
};

beforeEach(() => { api.updateCanvas.mockReset(); api.updateCanvas.mockResolvedValue(canvas); });

describe("Configure ▸ Data", () => {
  it("says it is reading the tables, never that the connection has none, while they are read", () => {
    schema.value = { schema: null, loading: true, error: null, refresh: () => {} };
    open();
    expect(screen.getByTestId("canvas-scope-note")).toHaveTextContent("Reading the tables…");
    expect(screen.queryByText("No tables available in this connection.")).toBeNull();
  });

  it("Clear chooses nothing and saves nothing — an empty list would mean every table — and says so", () => {
    schema.value = { schema: TABLES, loading: false, error: null, refresh: () => {} };
    open();
    expect(screen.getByTestId("canvas-scope-note")).toHaveTextContent("2 of 3 tables included.");
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(api.updateCanvas).not.toHaveBeenCalled();
    expect(screen.getByTestId("canvas-scope-note")).toHaveTextContent(
      "No tables chosen — not saved. A canvas reads at least one table; it still reads its 2 saved tables.");
    fireEvent.click(screen.getAllByTitle("Add to canvas")[2]);              // users
    expect(api.updateCanvas).toHaveBeenCalledWith("c1", expect.objectContaining({
      scopes: [expect.objectContaining({ tables: ["users"] })] }));
  });
});

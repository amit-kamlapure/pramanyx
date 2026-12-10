// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: ({ count }: { count: number }) => ({
    getVirtualItems: () => Array.from({ length: count }, (_, i) => ({ index: i, start: i * 30, size: 30, key: i })),
    getTotalSize: () => count * 30,
    scrollToIndex: () => {},
    range: { startIndex: 0, endIndex: Math.max(0, count - 1) },
  }),
}));

import { SheetGrid } from "./SheetGrid";
import type { RowBlocks } from "./useRowBlocks";
import { setOrgSettingsCache } from "@/lib/orgSettings";
import type { OrgSettings } from "@/lib/api";
import type { Sheet, SheetColumn } from "@/lib/sheets";

const base = {
  role: "stored", integer: false, description: "", currency: "", choices: [], hidden: false, expression: "",
  link: null, via: "", of: "", sheet: "", key: "", by: "", how: "", made_by: "",
};
const col = (id: string, name: string, kind: string, extra: Partial<SheetColumn> = {}) =>
  ({ ...base, id, name, kind, source: name, ...extra }) as SheetColumn;
const COLS = [col("c0", "order_id", "text"), col("c1", "order_status", "text"), col("c2", "revenue", "number", { format: "currency" })];
const SHEET = { id: "s1", name: "Olist orders", table: "t", columns: COLS, rules: [], views: [], me: "user:ana",
  source: { kind: "file", file: "orders.csv", rows: 4 } } as unknown as Sheet;
const DATA: unknown[][] = [
  [1, "e481f51c", "delivered", 1240.35],
  [2, "53cdb2fc", "shipped", 0.5],
  [3, "47770eb9", "delivered", null],
  [4, "949d5b44", "canceled", 12400],
];
const rows = (): RowBlocks => ({
  total: DATA.length, stale: false, columns: COLS.map(c => c.id), failed: null,
  totals: { c2: { filled: 3, sum: 13640.85, average: 4546.95 } },
  rowAt: i => DATA[i], rowByNumber: n => DATA.find(r => r[0] === n), changedOf: () => undefined, versionOf: () => 0,
  marksOf: () => [], onVisible: () => {}, retry: () => {},
});

beforeAll(() => {
  // jsdom has no PointerEvent: a mouse event stands in, so a press carries its button and Shift (as GridSizes.test does)
  if (!("PointerEvent" in globalThis)) {
    class PointerEventStub extends MouseEvent {
      pointerId: number;
      constructor(type: string, init: PointerEventInit = {}) { super(type, init); this.pointerId = init.pointerId ?? 1; }
    }
    (globalThis as unknown as { PointerEvent: unknown }).PointerEvent = PointerEventStub;
  }
});

beforeEach(() => setOrgSettingsCache({ currency_code: "USD" } as OrgSettings));

// Audit 2026-12-08, R7a: typing in a cell is the Sheets/Excel bar — the first key opens the editor holding it, Enter or
// Tab keeps it and moves on, Escape leaves it. Measured before the fix: a key typed right after Tab or Enter, while the
// kept value was still saving, went nowhere — the editor stayed open and disabled and the grid ignored every key.
const grid = (onEdit: (row: number, c: SheetColumn, v: unknown) => Promise<{ ok: boolean; error?: string }>) =>
  render(<SheetGrid sheet={SHEET} rows={rows()} hidden={new Set()} editable onEdit={onEdit}
    onOpenRow={() => {}} onFilter={() => {}} filter={[]} onColumnAction={() => {}} />);
const cellOf = (row: number, column: string) =>
  document.querySelector<HTMLElement>(`[role="gridcell"][data-row="${row}"][data-column="${column}"]`)!;
const editor = () => document.querySelector<HTMLInputElement>('input[aria-label^="New value for"]');

describe("typing in a cell", () => {
  it("keeps the first key and every key after, and keeps it on Enter", () => {
    const edits: unknown[][] = [];
    grid(async (row, c, v) => { edits.push([row, c.id, v]); return { ok: true }; });
    fireEvent.pointerDown(cellOf(1, "c1"), { button: 0 });
    fireEvent.keyDown(screen.getByRole("grid"), { key: "a" });
    expect(editor()?.value).toBe("a");
    fireEvent.change(editor()!, { target: { value: "ab" } });
    fireEvent.keyDown(editor()!, { key: "Enter" });
    expect(edits).toEqual([[1, "c1", "ab"]]);
  });

  it("takes the next cell's keys while the kept value is still saving, after Tab", () => {
    const edits: unknown[][] = [];
    grid((row, c, v) => { edits.push([row, c.id, v]); return new Promise(() => {}); });   // the server has not answered
    fireEvent.pointerDown(cellOf(1, "c0"), { button: 0 });
    fireEvent.keyDown(screen.getByRole("grid"), { key: "x" });
    fireEvent.keyDown(editor()!, { key: "Tab" });
    expect(editor()).toBeNull();                                     // closed at once, not held while it saves
    expect(cellOf(1, "c0")).toHaveTextContent("x");                  // the value on its way, shown in its cell
    fireEvent.keyDown(screen.getByRole("grid"), { key: "y" });
    expect(editor()?.value).toBe("y");
    expect(cellOf(1, "c1").contains(editor())).toBe(true);          // in the next cell across
    fireEvent.keyDown(editor()!, { key: "Enter" });
    expect(edits).toEqual([[1, "c0", "x"], [1, "c1", "y"]]);
  });

  it("leaves it on Escape, writing nothing", () => {
    const onEdit = vi.fn(async () => ({ ok: true }));
    grid(onEdit);
    fireEvent.pointerDown(cellOf(2, "c1"), { button: 0 });
    fireEvent.keyDown(screen.getByRole("grid"), { key: "z" });
    fireEvent.keyDown(editor()!, { key: "Escape" });
    expect(editor()).toBeNull();
    expect(onEdit).not.toHaveBeenCalled();
    expect(cellOf(2, "c1")).toHaveTextContent("shipped");
  });

  it("says a refused value in the bar, and the cell holds what it held", async () => {
    grid(async () => ({ ok: false, error: "a newer value was set" }));
    fireEvent.pointerDown(cellOf(1, "c1"), { button: 0 });
    fireEvent.keyDown(screen.getByRole("grid"), { key: "q" });
    fireEvent.keyDown(editor()!, { key: "Enter" });
    expect(await screen.findByText(/order_status · row 1: a newer value was set/)).toBeInTheDocument();
    expect(cellOf(1, "c1")).toHaveTextContent("delivered");
  });
});

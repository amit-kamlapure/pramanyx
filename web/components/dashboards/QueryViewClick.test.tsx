/**
 * A view's click in the builder (2026-12-03: choosing the funnel chart to set it up set its Step): a click there chooses
 * the piece and sets nothing — Alt and a click tries what a reader's would, as a card's mark does (the study's R4). Read,
 * the click sets the value.
 */
import { beforeAll, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@/lib/testing";

import { ComposedDashboard } from "@/components/dashboards/ComposedDashboard";
import { cardsDashboardSpec } from "@/lib/dashboards/start";
import type { DashboardHostState } from "@/lib/dashboards/hostState";

const clicks = vi.hoisted(() => ({ next: null as [unknown, Record<string, unknown>] | null, shown: null as unknown, waiting: null as unknown }));
vi.mock("@/components/dashboards/QueryViewPiece", async (original) => ({
  ...(await original<typeof import("@/components/dashboards/QueryViewPiece")>()),
  useQueryAnswer: () => ({ answer: { columns: ["step"], rows: [["cart"]], byColumn: null, unfollowed: [], said: [], units: {} }, error: "", reading: false }),
  QueryViewPiece: ({ onClick, shown, waiting }: { onClick?: (v: unknown, row: Record<string, unknown>) => void; shown: unknown; waiting: string[] }) => {
    clicks.shown = shown;
    clicks.waiting = waiting;
    return <span role="button" data-testid="a-bar" onClick={() => (clicks.next ? onClick?.(...clicks.next) : onClick?.("cart", { step: "cart" }))}>cart</span>;
  },
}));
beforeAll(() => {
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
});

const HOST: DashboardHostState = { range: { status: "standing" }, cards: {} };

function spec() {
  const s = cardsDashboardSpec("Funnel", []) as unknown as { elements: Record<string, { type: string; props: Record<string, unknown>; children: string[] }>; root: string };
  const section = Object.entries(s.elements).find(([, e]) => e.type === "Section")![0];
  s.elements[section].children.push("bars");
  s.elements.bars = { type: "QueryView", props: { query: "funnel", label: "Funnel by step", shown: { as: "bar", summed: false, x: "step", bucket: "",
    series: [{ column: "journeys", agg: "sum" }], split: "", top: 10, segments: "stacked", running: false, labels: false, columns: [], sort: "",
    descending: false, label: "" }, on_click: { do: "value", value: "step" } }, children: [] };
  return { ...s, queries: { funnel: { label: "Funnel", op: "funnel", args: { object_type: "Event", journey: "session_id", step: "event_type", steps: ["home", "cart"], in_last: 30 } } },
    values: { step: { label: "Step", kind: "text", value: "home", from: { by: "reader", options: ["home", "cart"] } } } };
}
const held = () => within(screen.getByRole("radiogroup", { name: "Step" })).getByRole("radio", { checked: true }).textContent;

describe("a view's click", () => {
  it("in the builder chooses the piece and sets nothing; with Alt it sets the value", () => {
    const chosen: string[] = [];
    render(<ComposedDashboard spec={spec()} cards={[]} host={HOST} connectionId="thelook" dashboardId="thelook:funnel-x"
      doors={{ onRefresh: vi.fn(), onSelect: k => chosen.push(k) }} />);
    expect(held()).toMatch(/^Home/);
    const bar = screen.getByTestId("a-bar");
    fireEvent(bar, new MouseEvent("pointerdown", { bubbles: true, altKey: false }));   // jsdom's pointer event carries no keys
    fireEvent.click(bar);
    expect(chosen.at(-1)).toBe("bars");
    expect(held()).toMatch(/^Home/);                                   // chosen, nothing set
    fireEvent(bar, new MouseEvent("pointerdown", { bubbles: true, altKey: true }));
    fireEvent.click(bar, { altKey: true });
    expect(held()).toMatch(/^Cart/);
  });

  it("read, sets the value", () => {
    render(<ComposedDashboard spec={spec()} cards={[]} host={HOST} connectionId="thelook" dashboardId="thelook:funnel-y" doors={{ onRefresh: vi.fn() }} />);
    fireEvent.click(screen.getByTestId("a-bar"));
    expect(held()).toMatch(/^Cart/);
  });

  it("sets a value holding a day to the day a period was clicked on", () => {
    clicks.next = ["2026-11-22 00:00:00+00:00", { period: "2026-11-22 00:00:00+00:00" }];
    const s = spec() as unknown as { values: Record<string, unknown>; elements: Record<string, { props: Record<string, unknown> }> };
    s.values = { ...s.values, week: { label: "Week", kind: "date", value: "2026-11-15", from: { by: "reader" } } };
    s.elements.bars.props.on_click = { do: "value", value: "week" };
    render(<ComposedDashboard spec={s} cards={[]} host={HOST} connectionId="thelook" dashboardId="thelook:funnel-z" doors={{ onRefresh: vi.fn() }} />);
    fireEvent.click(screen.getByTestId("a-bar"));
    expect(screen.getByLabelText("Week")).toHaveValue("2026-11-22");
    clicks.next = null;
  });

  it("reads the column a reader's split names: a table set up by category is drawn by brand when the reader chooses brands", () => {
    const s = spec() as unknown as { queries: Record<string, unknown>; values: Record<string, unknown>; elements: Record<string, { props: Record<string, unknown> }> };
    s.queries = { funnel: { label: "Groups", op: "metric", args: { metric: "revenue", by: { value_from: "group" } } } };
    s.values = { ...s.values, group: { label: "Group by", kind: "text", value: "order_item_to_product.brand",
      from: { by: "reader", options: ["order_item_to_product.category", "order_item_to_product.brand"] } } };
    s.elements.bars.props.shown = { ...(s.elements.bars.props.shown as object), as: "table", columns: ["category", "revenue"], sort: "category",
      where: [{ column: "category", op: "!=", value: "" }] };
    render(<ComposedDashboard spec={s} cards={[]} host={HOST} connectionId="thelook" dashboardId="thelook:groups" doors={{ onRefresh: vi.fn() }} />);
    expect(clicks.shown).toMatchObject({ columns: ["brand", "revenue"], sort: "brand", where: [{ column: "brand", op: "!=", value: "" }] });
  });

  it("lets a selection go on a second click on what it holds; a value of the author's own is always held (2026-12-03)", () => {
    const s = spec() as unknown as { values: Record<string, unknown>; elements: Record<string, { props: Record<string, unknown> }> };
    // a shortlist's click picks a candidate, and the view keeps only its rows — the Weekly Merchandising Review's table
    s.values = { ...s.values, focus: { label: "Focus", kind: "text", value: "", from: { by: "reader" } } };
    s.elements.bars.props.on_click = { do: "value", value: "focus" };
    s.elements.bars.props.shown = { ...(s.elements.bars.props.shown as object), where: [{ column: "step", op: "=", value: { value_from: "focus" } }] };
    clicks.shown = null;
    render(<ComposedDashboard spec={s} cards={[]} host={HOST} connectionId="thelook" dashboardId="thelook:focus" doors={{ onRefresh: vi.fn() }} />);
    const where = () => (clicks.shown as { where: unknown[] }).where;
    expect(where()).toEqual([]);                                     // nothing picked: every row
    expect(clicks.waiting).toEqual([]);                              // …and it says no "not cut until chosen": its box says it
    fireEvent.click(screen.getByTestId("a-bar"));
    expect(where()).toEqual([{ column: "step", op: "=", value: "cart" }]);
    fireEvent.click(screen.getByTestId("a-bar"));
    expect(where()).toEqual([]);                                       // picked again: let go
  });

  it("keeps a value of the author's own on a second click", () => {
    render(<ComposedDashboard spec={spec()} cards={[]} host={HOST} connectionId="thelook" dashboardId="thelook:funnel-w" doors={{ onRefresh: vi.fn() }} />);
    fireEvent.click(screen.getByTestId("a-bar"));
    fireEvent.click(screen.getByTestId("a-bar"));
    expect(held()).toMatch(/^Cart/);
  });
});

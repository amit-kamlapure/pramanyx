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

const clicks = vi.hoisted(() => ({ next: null as [unknown, Record<string, unknown>] | null }));
vi.mock("@/components/dashboards/QueryViewPiece", async (original) => ({
  ...(await original<typeof import("@/components/dashboards/QueryViewPiece")>()),
  useQueryAnswer: () => ({ answer: { columns: ["step"], rows: [["cart"]], byColumn: null, unfollowed: [], said: [], units: {} }, error: "", reading: false }),
  QueryViewPiece: ({ onClick }: { onClick?: (v: unknown, row: Record<string, unknown>) => void }) => (
    <span role="button" data-testid="a-bar" onClick={() => (clicks.next ? onClick?.(...clicks.next) : onClick?.("cart", { step: "cart" }))}>cart</span>
  ),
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
});

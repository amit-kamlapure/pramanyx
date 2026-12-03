/**
 * A what-if on the canvas (2026-12-03, Pricing What-if rebuilt as pieces): a figure works its scenario out by a formula
 * over its query's rows, a slider's value and a slope read from another of the canvas's queries (a fit) — added up
 * against its baseline; a reader saves a scenario, and the comparison works it out again with the values it was saved with.
 */
import { act, fireEvent, render, screen, waitFor } from "@/lib/testing";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const calls = vi.hoisted(() => ({ asked: [] as { op: string; args: Record<string, unknown> }[] }));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  appCall: vi.fn(async (_conn: string, op: string, args: Record<string, unknown>) => {
    calls.asked.push({ op, args });
    if (args.fit) return { ok: true, result: { columns: ["slope", "r2", "groups", "points", "fit"], rows: [[-2, 0.5, 3, 9, "Strong fit"]] } };
    return { ok: true, result: { columns: ["period", "category", "sales", "units"],
      rows: [["2025-12-01", "Jeans", "100", "10"], ["2026-01-01", "Jeans", "200", "20"], ["2026-01-01", "Tops", "50", "5"]] } };
  }),
}));
vi.mock("@/components/charts/vega/VegaChart", () => ({ VegaChart: () => <div data-testid="vega" /> }));

import { ComposedDashboard } from "@/components/dashboards/ComposedDashboard";
import { cardsDashboardSpec } from "@/lib/dashboards/start";
import type { DashboardHostState } from "@/lib/dashboards/hostState";

beforeAll(() => {
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
  window.matchMedia ??= ((q: string) => ({ matches: false, media: q, onchange: null, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false })) as unknown as typeof window.matchMedia;
});
beforeEach(() => { localStorage.clear(); calls.asked = []; });

const HOST: DashboardHostState = { range: { status: "standing" }, cards: {} };
const SHOWN = { summed: false, x: "", bucket: "", split: "", top: 5, segments: "stacked", running: false, labels: false, columns: [],
  sort: "", descending: true, label: "" };
const WORKED = [
  { name: "ahead", op: "formula", column: "", expr: 'months_between("2025-12-01", period) + 1' },
  // a price up by the slider; units respond by the fitted slope
  { name: "scn_sales", op: "formula", column: "", expr: "sales * (1 + @price / 100) * max(0, 1 + @slope * @price / 100)" },
];

function spec() {
  const s = cardsDashboardSpec("What if", []) as unknown as { elements: Record<string, { type: string; props: Record<string, unknown>; children: string[] }> };
  const section = Object.entries(s.elements).find(([, e]) => e.type === "Section")![0];
  s.elements[section].children.push("sliders", "sales", "compare");
  s.elements.sliders = { type: "ScenarioInputs", props: { values: ["price"], saves: 2 }, children: [] };
  s.elements.sales = { type: "QueryView", props: { query: "history", label: "Net sales", shown: { ...SHOWN, as: "figure",
    series: [{ column: "scn_sales", agg: "sum" }], from: "sum", against: "sales", format: "number", worked: WORKED,
    where: [{ column: "ahead", op: "<=", value: { value_from: "horizon" } }] } }, children: [] };
  s.elements.compare = { type: "ScenarioCompare", props: { label: "Saved scenarios", view: "sales", inputs: ["price"],
    compare: [{ column: "scn_sales", against: "sales", label: "Net sales" }] }, children: [] };
  return { ...s,
    queries: {
      history: { label: "History", op: "query", args: { object_type: "OrderItem", measures: [{ agg: "sum", path: "sale_price", name: "sales" }] } },
      fit: { label: "Fit", op: "query", args: { object_type: "OrderItem", by: ["product_id"], grain: "month", measures: [{ agg: "count", name: "units" }], fit: { y: "units", x: "units" } } },
    },
    values: {
      price: { label: "Price", kind: "number", value: 0, from: { by: "reader", slider: { min: -20, max: 20, step: 1, unit: "number" } } },
      horizon: { label: "Months ahead", kind: "number", value: 1, from: { by: "reader", options: [1, 3] } },
      slope: { label: "Slope", kind: "number", from: { by: "query", card: "fit", column: "slope" } },
    } };
}

const figure = () => screen.getByText("Net sales", { selector: "[data-testid=tile-title]" }).closest("[data-testid=dashboard-query-view]")!;

describe("a what-if on the canvas", () => {
  it("works a scenario out from a slider and a fitted slope, against its baseline, and compares a saved one", async () => {
    render(<ComposedDashboard spec={spec()} cards={[]} host={HOST} connectionId="thelook" dashboardId="thelook:whatif" doors={{ onRefresh: vi.fn() }} />);
    // as it is: one month ahead, the scenario its baseline
    await waitFor(() => expect(figure().textContent).toContain("Baseline 100"));
    expect(calls.asked.some(c => c.args.fit)).toBe(true);
    // prices up a tenth: 100 × 1.1 × (1 − 2 × 0.1) = 88
    const slider = screen.getByRole("slider", { name: "Price" });
    fireEvent.change(slider, { target: { value: "10" } });
    fireEvent.pointerUp(slider);
    await waitFor(() => expect(figure().textContent).toMatch(/^Net sales88−12\.0% · Baseline 100/));
    // saved, and compared again with the price it was saved with — whatever the slider says after
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Save scenario" })); });
    fireEvent.change(slider, { target: { value: "0" } });
    fireEvent.pointerUp(slider);
    const compared = await screen.findByTestId("dashboard-scenario-compare");
    await waitFor(() => expect(compared.textContent).toContain("Scenario 1"));
    expect(compared.textContent).toContain("Scenario 11088-12");        // its price 10, net sales 88 and change −12, each a plain number
  });
});

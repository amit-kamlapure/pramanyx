// @vitest-environment jsdom
/**
 * The Metrics ledger as a module on a canvas (2026-12-03, "Add more features to Metrics ledger… All of them"): a target
 * column, sorting, pins, columns left out, rows under their areas, tiles, who owns a metric, what drove its move, a
 * monitor set from its row, and the canvas's filters cutting the figures. The Metrics page passes no options and is
 * unchanged (`MetricsLedger.test.tsx`).
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { BriefingRangeBlock, BriefingRangeMeasure } from "@/lib/api";
import { fireEvent, render, screen, waitFor, within } from "@/lib/testing";

const api = vi.hoisted(() => ({
  readExpectedNext: vi.fn(), readMetricTrend: vi.fn(), readBriefingEdition: vi.fn(), getMetricCoverage: vi.fn(),
  getMetricDimensions: vi.fn(), appCall: vi.fn(), createMonitor: vi.fn(), getMetrics: vi.fn(),
}));
vi.mock("@/lib/api", async original => ({ ...(await original<typeof import("@/lib/api")>()), ...api }));
const nav = vi.hoisted(() => ({ requestTab: vi.fn() }));
vi.mock("@/lib/navigate", async original => ({ ...(await original<typeof import("@/lib/navigate")>()), ...nav }));

const { MetricsLedger } = await import("@/components/dashboards/MetricsLedger");
const { useCut } = await import("@/components/dashboards/LedgerParts");

const SALES = { id: "orders_sales", name: "Orders & sales", order: 0 }, RETURNS = { id: "returns", name: "Returns", order: 1 };
const fig = (over: Partial<BriefingRangeMeasure>): BriefingRangeMeasure => ({
  name: "", metric: "", unit: "USD", time_kind: "flow", confirmed: true, current: 100, previous: 90, last_year: 80, rel: 0.11, rel_last_year: 0.25,
  status: "final", ...over,
});
const BLOCK = {
  period: "month", key: "nov", preset: "previous_month", label: "Last month", start: "2026-11-01", end: "2026-12-01", last_day: "2026-11-30",
  previous_start: "2026-10-01", previous_end: "2026-11-01", last_year_start: "2025-11-01", last_year_end: "2025-12-01", as_of: "2026-12-03",
  lag_days: 1, lag_source: "default", still_moving: [], covers: "November 2026", compared_with: "October 2026", last_year_label: "a year earlier",
  measured: [
    fig({ name: "Revenue", metric: "revenue", current: 576124, previous: 388979, rel: 0.48, better: "up", area: SALES, owner: "Revenue team", approved_by: "amit",
      held_to: { value: 600000, direction: "higher", warning: 10000, critical: 50000, status: "yellow" } }),
    fig({ name: "Average order value", metric: "aov", current: 80, previous: 83, rel: -0.03, better: "up", area: SALES }),
    fig({ name: "Return rate", metric: "return_rate", unit: "ratio 0..1", time_kind: "cohort", current: 0.079, previous: 0.095, rel: -0.17,
      better: "down", area: RETURNS, held_to: { value: 0.08, direction: "lower", warning: 0.01, critical: 0.03, status: "green" } }),
  ],
  unmeasured: [],
} as unknown as BriefingRangeBlock;

const months = (values: number[]) => values.map((value, i) => ({ start: `2026-0${(i % 9) + 1}-01`, last_day: "", label: `month ${i}`, value, value_text: "",
  partial: null, current: false, settling: false }));
const trend = { series: months([1, 1, 1, 2]), usual: { mean: 1, low: 0.9, high: 1.1, n: 6, z: 1, outside: "" }, why: "", tables: [] };
const rows = () => screen.getAllByTestId(/^ledger-row-/).map(r => r.getAttribute("data-testid")!.replace("ledger-row-", ""));

beforeEach(() => {
  vi.clearAllMocks();
  api.readMetricTrend.mockResolvedValue(trend);
  api.readExpectedNext.mockResolvedValue({ why: "", target: null, items: [] });
  api.readBriefingEdition.mockResolvedValue({ built: false });
  api.getMetricCoverage.mockResolvedValue({ areas: [] });
});

describe("the ledger as a module", () => {
  it("stands each metric against its declared target, sorts by how far it is from it, and holds pins at the top", async () => {
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{ pinned: ["aov"] }} />);
    expect(within(screen.getByTestId("ledger-target-revenue")).getByText("At risk")).toBeInTheDocument();
    expect(within(screen.getByTestId("ledger-target-return_rate")).getByText("On target")).toBeInTheDocument();
    expect(within(screen.getByTestId("ledger-row-aov")).getByText("No target")).toBeInTheDocument();
    expect(rows()).toEqual(["aov", "revenue", "return_rate"]);
    fireEvent.change(screen.getByLabelText("Sorted by"), { target: { value: "target" } });
    expect(rows()).toEqual(["aov", "revenue", "return_rate"]);   // the pin first; then revenue, 4% short, before a rate on target
  });

  it("sorts by the biggest move, or by how far outside usual", async () => {
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{}} />);
    expect(rows()).toEqual(["revenue", "aov", "return_rate"]);
    fireEvent.change(screen.getByLabelText("Sorted by"), { target: { value: "previous" } });
    expect(rows()).toEqual(["revenue", "return_rate", "aov"]);
  });

  it("leaves out the columns its setup hides, and says who owns a metric under its name", async () => {
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{ hidden: ["trend", "year", "readout"], trust: true }} />);
    const heads = screen.getAllByRole("columnheader").map(h => h.textContent);
    expect(heads).toEqual(["Metric", "Nov 2026", "vs Oct 2026", "Target"]);
    expect(screen.getByTestId("ledger-trust-revenue")).toHaveTextContent("Owned by Revenue team · approved by amit");
    expect(screen.queryByTestId("ledger-trust-aov")).toBeNull();
    // with no readout the metric's name takes the room left, never a figure column (2026-12-04)
    expect(screen.getByTestId("ledger-col-metric").getAttribute("style") ?? "").not.toMatch(/width/);
  });

  it("gives the readout the room left when it shows, the metric's name a quarter", async () => {
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{}} />);
    expect(screen.getByTestId("ledger-col-metric")).toHaveStyle({ width: "25%" });
  });

  it("puts its rows under their areas, each folding away", async () => {
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{ grouped: true }} />);
    expect(screen.getByTestId("ledger-area-orders_sales")).toHaveTextContent("Orders & sales2 metrics");
    fireEvent.click(within(screen.getByTestId("ledger-area-orders_sales")).getByRole("button"));
    expect(rows()).toEqual(["return_rate"]);
  });

  it("opens as tiles; a tile chosen picks the metric and opens it in its row", async () => {
    const onPick = vi.fn();
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{ view: "tiles", onPick }} />);
    const tile = screen.getByTestId("ledger-tile-revenue");
    expect(tile).toHaveTextContent("Revenue$576,124▲ 48% vs Oct 2026");
    fireEvent.click(tile);
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ metric: "revenue" }));
    expect(screen.getByTestId("ledger-open")).toBeInTheDocument();
  });

  it("says each reading of a trend on hover", async () => {
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{}} />);
    await waitFor(() => expect(screen.getAllByTestId("ledger-spark-point").length).toBeGreaterThan(0));
    expect(screen.getAllByTestId("ledger-spark-point")[0].textContent).toBe("month 0: $1.00");
  });

  it("shows what drove a move: each group this period and the one before, the biggest first, read at the same age", async () => {
    api.getMetricDimensions.mockResolvedValue({ metric: "revenue", groupable: true, why: "", dimensions: [
      { path: "created_at", label: "Created At", type: "TIMESTAMP", via: "" }, { path: "id", label: "Id", type: "INT64", via: "" },
      { path: "user.email", label: "Email", type: "STRING", via: "user" }, { path: "status", label: "Status", type: "STRING", via: "" },
      { path: "product.category", label: "Category", type: "STRING", via: "product" }] });
    api.appCall.mockImplementation(async (_c: string, _op: string, args: { start: string }) => ({ ok: true, result: { columns: ["category", "revenue"],
      rows: args.start === "2026-11-01" ? [["Jeans", 300000], ["Swim", 176124], ["Tops", 100000]] : [["Jeans", 150000], ["Swim", 140000], ["Tops", 98979]] } }));
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{ drivers: true }} />);
    fireEvent.click(within(screen.getByTestId("ledger-row-revenue")).getAllByRole("button")[0]);
    await waitFor(() => expect(screen.getAllByTestId("ledger-driver")).toHaveLength(3));
    // a word a few groups share, a category first — never a day, a number or one thing's own email
    expect([...(screen.getByLabelText("Drove it, by") as HTMLSelectElement).options].map(o => o.value)).toEqual(["product.category", "status"]);
    const said = screen.getAllByTestId("ledger-driver").map(r => r.textContent);
    expect(said[0]).toContain("Jeans");
    expect(said[0]).toContain("+$150,000 · 80% of the move");
    expect(said[2]).toContain("Tops");
    expect(api.appCall).toHaveBeenCalledWith("c", "metric", expect.objectContaining({ by: ["product.category"], start: "2026-10-01", end: "2026-11-01", as_of: "2026-11-03" }));
  });

  it("says a metric that cannot be broken down cannot, and why", async () => {
    api.getMetricDimensions.mockResolvedValue({ metric: "aov", groupable: false, why: "cannot be grouped: it is one whole query", dimensions: [] });
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{ drivers: true }} />);
    fireEvent.click(within(screen.getByTestId("ledger-row-aov")).getAllByRole("button")[0]);
    expect(await screen.findByText("It cannot be broken down: cannot be grouped: it is one whole query.")).toBeInTheDocument();
  });

  it("sets a monitor on a metric from its row", async () => {
    api.createMonitor.mockResolvedValue({ id: "m1" });
    render(<MetricsLedger connectionId="c" block={BLOCK} options={{ watch: true }} />);
    fireEvent.click(within(screen.getByTestId("ledger-row-return_rate")).getAllByRole("button")[0]);
    const watch = within(screen.getByTestId("ledger-watch"));
    expect(watch.getByLabelText("Which side")).toHaveValue("above");   // lower is better: tell me when it rises
    fireEvent.change(watch.getByLabelText("The figure to watch for"), { target: { value: "0.1" } });
    fireEvent.click(watch.getByRole("button", { name: "Watch" }));
    await waitFor(() => expect(api.createMonitor).toHaveBeenCalledWith(expect.objectContaining({
      conn_id: "c", metric_name: "return_rate", alert_on: "threshold_cross", warning_threshold: 0.1, threshold_direction: "above" })));
    expect(await watch.findByText(/Watching: checked every morning/)).toBeInTheDocument();
  });

  it("offers none of this on the Metrics page, which passes no options", async () => {
    render(<MetricsLedger connectionId="c" block={BLOCK} />);
    expect(screen.queryByLabelText("Sorted by")).toBeNull();
    expect(screen.queryByText("Target")).toBeNull();
    expect(screen.queryByText("Tiles")).toBeNull();
  });
});

describe("the canvas's filters cutting the figures", () => {
  function Cut({ focus }: { focus: unknown[] }) {
    const cut = useCut("c", BLOCK, focus);
    return <div data-testid="cut">{cut.reading ? "reading" : JSON.stringify({ m: cut.block?.measured.map(m => [m.metric, m.current, m.previous]), whole: cut.whole })}</div>;
  }

  it("reads every metric the engine can cut, for each period, and keeps a whole statement's figure, named as the whole", async () => {
    api.getMetrics.mockResolvedValue([{ name: "revenue", structured: true }, { name: "return_rate", structured: true }, { name: "aov", structured: false }]);
    api.appCall.mockImplementation(async (_c: string, _op: string, args: { start: string }) => ({ ok: true, result: {
      columns: ["revenue", "return_rate"], rows: [args.start === "2026-11-01" ? [1000, 0.05] : [800, 0.04]] } }));
    render(<Cut focus={[{ table: "dc", column: "name", op: "=", value: "Houston" }]} />);
    await waitFor(() => expect(screen.getByTestId("cut").textContent).not.toBe("reading"));
    expect(JSON.parse(screen.getByTestId("cut").textContent!)).toEqual({
      m: [["revenue", 1000, 800], ["aov", 80, 83], ["return_rate", 0.05, 0.04]], whole: ["Average order value"] });
    expect(api.appCall).toHaveBeenCalledWith("c", "metric", expect.objectContaining({ metrics: ["revenue", "return_rate"], start: "2026-10-01",
      as_of: "2026-11-03", focus: [{ table: "dc", column: "name", op: "=", value: "Houston" }] }));
  });

  it("reads nothing without a filter", () => {
    render(<Cut focus={[]} />);
    expect(api.appCall).not.toHaveBeenCalled();
  });
});

// @vitest-environment jsdom
import { render } from "./renderBriefing";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BriefFront, leadOf, rankedBy } from "./BriefFront";
import { NAVIGATE_EVENT } from "@/lib/navigate";
import type { BriefingRangeMeasure } from "@/lib/api";

const api = vi.hoisted(() => ({ measureRange: vi.fn(), getBriefingDesk: vi.fn() }));
vi.mock("@/lib/api", async (original) => ({ ...(await original<typeof import("@/lib/api")>()), ...api }));

const m = (metric: string, current: number | null, rel: number | null, status: BriefingRangeMeasure["status"] = "final") => ({
  name: metric[0].toUpperCase() + metric.slice(1), metric, unit: "", time_kind: "flow", confirmed: true, current, previous: 100,
  last_year: null, rel, rel_last_year: null, status, current_text: current == null ? undefined : `${current}`, previous_text: "100",
}) as BriefingRangeMeasure;

const PERIOD = {
  covers: "the week of 2–8 Nov", compared_with: "the week before", period: "week",
  start: "2026-11-02", end: "2026-11-09", previous_start: "2026-10-26", previous_end: "2026-11-02", unmeasured: [{ name: "Margin", reason: "it has no formula" }],
  measured: [m("orders", 120, 0.2), m("revenue", 900, -0.05, "provisional"), m("returns", 30, -0.4), m("aov", 70, null)],
};
const DESK = {
  connection_id: "thelook", schema: "thelook", as_of: "2026-11-09T21:33:15Z", unread: { record: "the Record could not be opened" },
  trends: { items: [{ kind: "answer", title: "Revenue fell 6.5% on 1 Nov", status: "Provisional", as_of: "2026-11-09",
                      source: { kind: "claim", ref: "f2b1", label: "Deep analysis" } }], more: 6 },
  gaps: { items: [{ kind: "disagree", title: "What was revenue in 2025?", text: "3 runs gave 3 answers.",
                    action: { verb: "Settle it", kind: "inquiry", ref: "a00a" }, source: { kind: "inquiry", ref: "a00a", label: "Inquiry" } }], more: 2 },
  decide: { items: [], more: 0 },
};

beforeEach(() => {
  api.measureRange.mockResolvedValue({ period: PERIOD, from_briefing: true, measured_at: "2026-11-09T19:40:24Z", scope_key: "k" });
  api.getBriefingDesk.mockResolvedValue(DESK);
});

describe("the Briefing's front: a lead figure, then the evidence ranked", () => {
  it("leads with the guide's first metric, and ranks the rest by the size of their change, the uncompared last", () => {
    const lead = leadOf(PERIOD.measured, "revenue");
    expect(lead?.metric).toBe("revenue");
    expect(leadOf(PERIOD.measured)?.metric).toBe("orders");                         // no guide: the first measured
    expect(rankedBy(PERIOD.measured, lead).map(x => x.metric)).toEqual(["returns", "orders", "aov"]);
  });

  it("draws the lead with its change and its freshness, the ranked table, what was recorded and what waits", async () => {
    render(<BriefFront connectionId="thelook" schema="thelook" range={{ preset: "last_week" }} leadMetric="revenue" />);
    expect(await screen.findByTestId("brief-lead-value")).toHaveTextContent("900");
    const lead = screen.getByTestId("brief-lead");
    expect(lead).toHaveTextContent("-5.0% against 26 Oct – 1 Nov (100)");
    expect(lead).toHaveTextContent("Provisional");
    expect(lead).toHaveTextContent("Cached · as the Briefing measured it, Mon 9 Nov at 19:40 UTC");
    expect(within(screen.getByRole("table", { name: "Metric changes" })).getAllByRole("row").slice(1).map(r => r.firstElementChild?.textContent)).toEqual(["Returns", "Orders", "Aov"]);
    expect(screen.getByTestId("brief-unmeasured-row")).toHaveTextContent("not measured — it has no formula");
    await waitFor(() => expect(screen.getByTestId("brief-trends")).toHaveTextContent("Revenue fell 6.5% on 1 Nov"));
    expect(screen.getByTestId("brief-trends")).toHaveTextContent("6 more on the desk");
    const waiting = screen.getByTestId("brief-waiting");
    expect(within(waiting).getByText("Dispute")).toBeTruthy();
    expect(within(waiting).getByRole("button", { name: "Settle it" })).toBeTruthy();
    expect(screen.getByTestId("brief-unread")).toHaveTextContent("Not read: record — the Record could not be opened");
    // in short: counted, never written — 1 shown + 6 more recorded; 1 shown + 2 more waiting, one a dispute
    expect(screen.getByTestId("brief-short")).toHaveTextContent(
      "Revenue -5.0% vs 26 Oct – 1 Nov · 2 other metrics moved 10% or more · 7 answers and findings in the last 30 days · 3 gaps and proposals on this connection, including 1 dispute");
  });

  it("uses the selected range's own targets and opens the full Scorecard on the same connection", async () => {
    const held = { value: 100, direction: "higher", warning: 5, critical: 10 };
    api.measureRange.mockResolvedValue({ period: { ...PERIOD, measured: [
      { ...m("orders", 120, 0.2), held_to: { ...held, status: "green" } },
      { ...m("revenue", 94, 0.4), held_to: { ...held, status: "yellow" } },
      { ...m("returns", 120, -0.5), held_to: { ...held, direction: "lower", status: "red" } },
      { ...m("old", 1, null), anchored: { data_ends: "2018-05-06" }, held_to: { ...held, status: "red" } },
    ] } });
    const { rerender } = render(<BriefFront connectionId="shop/a" schema="sales" range={{ preset: "last_week" }} />);
    const targets = screen.getByRole("region", { name: "Targets" });
    await waitFor(() => expect(targets).toHaveTextContent("1 off target · 1 warning · 1 on target"));
    expect(targets).toHaveTextContent(/Returns.*Target ≤ 100.*Revenue.*Target ≥ 100/);
    expect(targets).not.toHaveTextContent("Orders");
    fireEvent.click(within(targets).getByRole("button", { name: "All targets (3)" }));
    expect(targets).toHaveTextContent("Orders");
    const link = within(targets).getByRole("link", { name: "Full Scorecard" });
    expect(link).toHaveAttribute("href", "/?tab=health&conn=shop%2Fa");
    const navigate = vi.fn();
    window.addEventListener(NAVIGATE_EVENT, navigate, { once: true });
    fireEvent.click(link);
    expect(navigate.mock.calls[0][0].detail).toEqual({ tab: "health", params: { conn: "shop/a" } });

    api.measureRange.mockResolvedValue({ period: { ...PERIOD, measured: [] } });
    rerender(<BriefFront connectionId="shop/a" schema="sales" range={{ preset: "last_month" }} />);
    expect(screen.getByRole("region", { name: "Targets" })).not.toHaveTextContent("Returns");
    expect(await screen.findByText("No targets measured for this range.")).toBeTruthy();
  });

  it("offers approval for a successful empty measurement and reports a failed desk read separately", async () => {
    api.measureRange.mockResolvedValue({ period: { ...PERIOD, measured: [], unmeasured: [] }, from_briefing: false, measured_at: null, scope_key: "k" });
    api.getBriefingDesk.mockRejectedValue(new Error("the desk is down"));
    render(<BriefFront connectionId="thelook" range={{ preset: "last_week" }} />);
    expect(await screen.findByText(/No approved metrics for the week of 2–8 Nov. Approve a metric in the Semantic Layer/)).toBeTruthy();
    expect(await screen.findByText(/The desk could not be read — the desk is down/)).toBeTruthy();
  });

  const ended = { name: "Order value", metric: "order_value", data_ends: "2018-05-06",
    reason: "its data ends 2018-05-06, before this range" };

  it("keeps the requested week and the metric's last day together without an empty ranking or approval prompt", async () => {
    api.measureRange.mockResolvedValue({ period: { ...PERIOD, covers: "2–8 Nov 2026", measured: [],
      no_data: true, data_through: ended.data_ends, unmeasured: [ended] } });
    render(<BriefFront connectionId="northwind" range={{ preset: "last_week" }} />);
    const lead = screen.getByTestId("brief-lead");
    await waitFor(() => expect(lead).toHaveTextContent("No data for 2–8 Nov 2026. Choose an earlier range."));
    expect(lead).toHaveTextContent("Order value — its data ends 2018-05-06");
    expect(lead.textContent?.match(/2018-05-06/g)).toHaveLength(1);
    expect(screen.queryByTestId("brief-ranked")).toBeNull();
    expect(screen.queryByText(/approve/i)).toBeNull();
  });

  it("uses the metric's own end date when there is no dataset-wide cutoff", async () => {
    api.measureRange.mockResolvedValue({ period: { ...PERIOD, measured: [],
      unmeasured: [{ ...ended, reason: "no rows in this range" }] } });
    render(<BriefFront connectionId="northwind" range={{ preset: "last_week" }} />);
    expect(await screen.findByText(/Metric data ends before the week of 2–8 Nov/)).toBeTruthy();
    expect(screen.getByTestId("brief-unmeasured-row")).toHaveTextContent("2018-05-06");
    expect(screen.queryByText(/approve/i)).toBeNull();
  });

  it("keeps per-metric failures distinct from a date limit and groups repeated reasons", async () => {
    api.measureRange.mockResolvedValue({ period: { ...PERIOD, measured: [], unmeasured: [ended,
      { name: "Sales", metric: "sales", reason: "query failed" },
      { name: "Margin", metric: "margin", reason: "query failed" }] } });
    render(<BriefFront connectionId="northwind" range={{ preset: "last_week" }} />);
    expect(await screen.findByText("Sales, Margin — query failed")).toBeTruthy();
    expect(screen.getByTestId("brief-lead")).toHaveTextContent("2018-05-06");
    expect(screen.queryByText(/approve|choose an earlier range/i)).toBeNull();
  });

  it("prioritises connection failure over empty rows or date metadata", async () => {
    api.measureRange.mockResolvedValue({ period: { ...PERIOD, measured: [], unmeasured: [], no_data: true,
      unreachable: "connection refused" } });
    render(<BriefFront connectionId="northwind" range={{ preset: "last_week" }} />);
    expect(await screen.findByText(/Could not measure the week of 2–8 Nov — connection refused/)).toBeTruthy();
    expect(screen.queryByText(/approve|choose an earlier range/i)).toBeNull();
  });

  it("reports a failed measurement request and gives an empty desk one line", async () => {
    api.measureRange.mockRejectedValue(new Error("timeout"));
    api.getBriefingDesk.mockResolvedValue({ ...DESK, trends: DESK.decide, gaps: DESK.decide, unread: {} });
    render(<BriefFront connectionId="thelook" range={{ preset: "last_week" }} />);
    expect(await screen.findByText(/Could not read figures — timeout/)).toBeTruthy();
    expect(await screen.findByText(/No answers or findings in the last 30 days/)).toBeTruthy();
    expect(screen.queryByTestId("brief-trends")).toBeNull();
    expect(screen.queryByTestId("brief-waiting")).toBeNull();
    expect(screen.queryByText(/approve/i)).toBeNull();
  });
});

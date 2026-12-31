// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Exhibit } from "./AnswerExhibit";
import { periodComparison } from "@/lib/periodComparison";

vi.mock("@/components/charts/ResultChartCard", () => ({
  ResultChartCard: ({ rows }: { rows: unknown[][] }) => <div data-testid="chart">{JSON.stringify(rows)}</div>,
}));

const grid = {
  columns: ["region", "q1_orders", "q2_orders", "signed_change"],
  rows: [["West", "80", "0", "-80"], ["East", "0", "60", "60"], ["Total", "80", "60", "-20"]],
  row_count: 3,
};
const dates = {
  columns: ["q3_start", "q3_end", "q4_start", "q4_end", "calendar_days", "q3_orders", "q4_orders", "signed_change"],
  rows: [["2026-07-01", "2026-09-28", "2026-10-01", "2026-12-29", "90", "3543", "3759", "216"]],
  row_count: 1,
};
const finding = {
  title: "Orders", sql: "SELECT ...", finding_id: "f1", interpretation: "", key_numbers: [],
  chart_type: "auto", is_significant: false,
};

it("separates totals from chart categories, preserves zeros, and opens all original source rows", () => {
  const show = vi.fn();
  render(<Exhibit finding={{ ...finding, ...grid }} answer="" claim="Orders by region" onShowSource={show} />);
  expect(screen.getByText("−25.0%")).toBeVisible();
  expect(screen.getByText("—")).toBeVisible();
  expect(screen.getByText("+60")).toBeVisible();
  expect(JSON.parse(screen.getByTestId("chart").textContent!)).toEqual([["West", -80], ["East", 60]]);
  fireEvent.click(screen.getByTitle(/Data \+ SQL/));
  expect(show).toHaveBeenCalledWith(expect.objectContaining({ rows: grid.rows, columns: grid.columns }));
});

it("renders inclusive equal-length ranges and measures the percentage against the earlier count", () => {
  render(<Exhibit finding={{ ...finding, ...dates }} answer="" claim="Orders to date" />);
  expect(screen.getByText(/90 calendar days each/)).toBeVisible();
  expect(screen.getByText(/Jul 1.*Sep 28/)).toBeVisible();
  expect(screen.getByText("+216 (+6.1%)")).toBeVisible();
});

it("accepts explicit inclusive date names and reconciled sum rows", () => {
  const byGroup = structuredClone(grid);
  byGroup.rows[2][0] = "Sum across regions";
  expect(periodComparison(byGroup)?.kind).toBe("groups");
  const inclusive = dates.columns.map(c => /_(start|end)$/.test(c) ? c + "_inclusive" : c);
  expect(periodComparison({ ...dates, columns: inclusive })?.kind).toBe("ranges");
});

it("keeps a separate sum check out of the chart only when both totals agree", () => {
  const copy = structuredClone(grid);
  copy.rows[2][0] = "All regions (distinct total)";
  copy.rows.unshift(["Sum of region rows", "80", "60", "-20"]);
  copy.row_count++;
  render(<Exhibit finding={{ ...finding, ...copy }} answer="" claim="Changes by region" />);
  expect(JSON.parse(screen.getByTestId("chart").textContent!)).toEqual([["West", -80], ["East", 60]]);
  expect(screen.getByText("All regions (distinct total)")).toBeVisible();
  fireEvent.click(screen.getByText("Source rows"));
  expect(screen.getByText("Sum of region rows")).toBeVisible();
  copy.rows[0] = ["Sum of region rows", "81", "61", "-20"];
  expect(periodComparison(copy)).toBeNull();
});

it("shows both observations when an automatic chart would plot only a single delta", () => {
  const observed = { ...finding, columns: ["week", "visits", "change"], row_count: 2,
    rows: [["Earlier", 100, "NULL"], ["Later", 115, 15]] };
  render(<Exhibit finding={observed} answer="" claim="Visits rose" />);
  expect(screen.queryByTestId("chart")).not.toBeInTheDocument();
  expect(screen.getByText("Earlier")).toBeVisible();
  expect(screen.getByText("115")).toBeVisible();
});

it("keeps monetary comparisons visible next to counts and honors an explicit chart", () => {
  const mixed = { ...finding, columns: ["week", "jobs", "quoted", "paid"], row_count: 2,
    column_units: { quoted: "currency:GBP", paid: "currency:GBP" },
    rows: [["Earlier", 15, 200, 175], ["Later", 19, 250, 240]] };
  const { rerender } = render(<Exhibit finding={mixed} answer="" claim="Payments" />);
  expect(screen.getByRole("button", {name:"Paid · GBP"})).toBeVisible();
  expect(screen.getByText(/175/, {selector:"td * , td"})).toBeVisible();
  rerender(<Exhibit finding={{ ...mixed, chart_type: "bar" }} answer="" claim="Payments" />);
  expect(screen.getByTestId("chart")).toBeVisible();
});

it("declines ambiguous, incomplete, non-additive and mismatched results", () => {
  for (const [r, c, bad] of [[0, 1, ""], [1, 2, "NaN"], [1, 0, "West"], [2, 3, "20"], [2, 0, "South"]] as const) {
    const copy = structuredClone(grid);
    copy.rows[r][c] = bad;
    expect(periodComparison(copy)).toBeNull();
  }
  const overlap = structuredClone(grid);
  overlap.rows[2] = ["Total", "79", "59", "-20"];
  expect(periodComparison(overlap)).toBeNull();
  expect(periodComparison({ ...grid, row_count: 4 })).toBeNull();
  for (const [col, bad] of [[0, "2026-07-02"], [1, "2026-09-29"], [3, "2026-11-59"], [4, "89"], [7, "-216"]] as const) {
    const copy = structuredClone(dates);
    copy.rows[0][col] = bad;
    expect(periodComparison(copy)).toBeNull();
  }
});

it("discovers periods, measures, dimension and total independently of column or row order", () => {
  const inventory = {
    columns: ["Delta", "Repairs 2025", "Depot", "Repairs 2024"],
    rows: [[14, 26, "Grand Total", 12], [19, 21, "North", 2], [-5, 5, "South", 10]],
    row_count: 3,
  };
  const result = periodComparison(inventory);
  expect(result).toMatchObject({ labels: ["2024", "2025"], metric: "repairs", dimension: "Depot", total: { change: 14 } });
  render(<Exhibit finding={{ ...finding, ...inventory }} answer="" claim="Repairs by depot" />);
  expect(JSON.parse(screen.getByTestId("chart").textContent!)).toEqual([["North", 19], ["South", -5]]);
  expect(screen.getByText("+116.7%")).toBeVisible();
});

it("matches arbitrary inclusive windows with a leap day and supports a negative result", () => {
  const requests = {
    columns: ["previous_requests", "current_requests", "difference", "start_previous", "end_previous",
      "start_current", "end_current", "days_each"],
    rows: [[18, 10, -8, "2024-02-28", "2024-02-29", "2024-03-01", "2024-03-02", 2]],
    row_count: 1,
  };
  expect(periodComparison(requests)).toMatchObject({ kind: "ranges", labels: ["Previous", "Current"],
    metric: "requests", days: 2, pair: { change: -8 } });
  expect(periodComparison({ ...requests, rows: [[18, 10, -8, "2024-02-28", "2024-02-29", "2024-02-29", "2024-03-01", 2]] })).toBeNull();
});

it("requires compatible units and the same measure, and does not treat rates as additive", () => {
  expect(periodComparison({ ...grid, column_units: { q1_orders: "currency:GBP" } })).toBeNull();
  for (const columns of [
    ["zone","before_tickets","after_cases","change"],
    ["zone","m4_success_rate","m5_success_rate","delta"],
    ["zone","previous_calls","prior_calls","difference"],
    ["zone","w8_events","q3_events","change"],
  ]) expect(periodComparison({ ...grid, columns })).toBeNull();
  expect(periodComparison({ ...grid, columns: ["queue","events_w9","events_w10","net_change"] }))
    .toMatchObject({ labels: ["W9","W10"], metric: "events", total: { before: 80, after: 60 } });
});

it("derives the matched length from dates even when no duration field is returned", () => {
  const windows = structuredClone(dates);
  windows.columns.splice(4, 1);
  windows.rows[0].splice(4, 1);
  expect(periodComparison(windows)).toMatchObject({ days: 90 });
  windows.rows[0][3] = "2026-12-30";
  expect(periodComparison(windows)).toBeNull();
});

it("keeps packed arrays in the source grid of a multi-result report without silencing warnings", () => {
  const packed = { ...finding, columns: ["batch", "samples"], row_count: 2,
    rows: ["a", "b"].map(id => [id, "100, 110, 105, 121, 112, 121, 140, 120, 150, 144, N/A"]),
    trust_caveat: "Last sample missing" };
  const { rerender } = render(<Exhibit finding={packed} claim="Sensor readings" answer="" multiple />);
  expect(screen.queryByTestId("chart")).toBeNull();
  expect(screen.getByTitle("Last sample missing")).toBeVisible();
  expect(screen.getByText("Source rows")).toBeVisible();
  rerender(<Exhibit finding={packed} claim="Sensor readings" answer="" />);
  expect(screen.getByTestId("chart")).toBeVisible();
});

it("switches only the plotted measure, preserving the original rows and SQL", () => {
  const show = vi.fn();
  const sample = { ...finding, columns:["class","enrolled","pass_rate_pct","delta_pp"],
    row_count:2, rows:[["English",100,87,null],["Math",70,80,-7]] };
  render(<Exhibit finding={sample} answer="" claim="A comparison" onShowSource={show} />);
  expect(screen.getByRole("button",{name:"Pass rate (%)"})).toHaveAttribute("aria-pressed","true");
  fireEvent.click(screen.getByRole("button",{name:"Enrolled"}));
  expect(screen.getByRole("button",{name:"Enrolled"})).toHaveAttribute("aria-pressed","true");
  fireEvent.click(screen.getByText("Source rows"));
  expect(screen.getByText(/87(?:\.0)?%/)).toBeVisible();
  fireEvent.click(screen.getByTitle(/Data \+ SQL/));
  expect(show).toHaveBeenCalledWith(expect.objectContaining({ rows:sample.rows, sql:sample.sql }));
});

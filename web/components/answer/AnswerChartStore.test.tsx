// @vitest-environment jsdom
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { TYPE_TO_HINT } from "@/components/charts/chartTypeInference";
import { RateChangeView } from "@/components/charts/vega/RateChangeView";
import rates from "@/components/charts/vega/rateChange.fixture.json";
import { AnswerChartScope } from "./AnswerChartCard";
import { QUERY_DEFAULT } from "@/lib/dashboards/queryShown";
import * as api from "@/lib/api";
import { Exhibit, planExhibits } from "./AnswerExhibit";
import { ResultFigure } from "./ResultFigure";
import { AnswerView } from "./AnswerView";
import { EMPTY_ENVELOPE } from "@/lib/answerEnvelope";

const card = vi.hoisted(() => vi.fn());
vi.mock("@/components/charts/ResultChartCard", () => ({
  ResultChartCard: (props: unknown) => { card(props); return <div data-testid="store-card" />; },
}));

function current() {
  expect(screen.getByTestId("store-card")).toBeVisible();
  const props = card.mock.lastCall![0];
  expect(props.spec).toBeUndefined();
  expect(props.chartConfig).toBeUndefined();
  expect(props.pencil).not.toBe(false);
  return props;
}

const base = {
  title: "Cost", sql: "SELECT ...", finding_id: "f", interpretation: "", key_numbers: [],
  chart_type: "auto", is_significant: false,
};

it("plots the requested rate through the shared store while leaving the full result in both answer layouts", () => {
  const question = "Compare costs and outcomes. Show the arithmetic, plot completion rates by month and discuss limitations.";
  const grid = {
    columns: ["term_month", "gross_cost_usd", "net_cost_usd", "completion_rate_pct", "enrolled", "graduates"],
    rows: [["2025-04-01", "1100", "950", "75.25", "400", "301"], ["2025-05-01", "980", "810", "70", "100", "70"]],
  };
  const check = () => {
    expect(current()).toMatchObject({ chartType: "bar", columns: ["term_month", "completion_rate_pct"],
      rows: [["2025-04-01", 75.25], ["2025-05-01", 70]], columnUnits: { completion_rate_pct: "percent-points" } });
    expect(screen.getByRole("table")).toHaveTextContent("950");
  };
  const { rerender } = render(<AnswerView answer={{ ...EMPTY_ENVELOPE, question,
    exhibits: [{ claim: "Course results", chart: { chart_type: "auto", chart_config: {} }, grid, caveats: [] }] }} />);
  check();
  rerender(<ResultFigure {...grid} question={question} sql={null} chartType="auto" />);
  check();
});

it("carries the percentage point title through measure switches", () => {
  const finding = { ...base, columns: ["team", "response_gap_pp", "other_gap_pp"],
    rows: [["East", -2, -1], ["West", 0, 0], ["Total", null, null]], row_count: 3 };
  render(<Exhibit finding={finding} claim="Differences across teams" answer="" />);
  expect(current()).toMatchObject({ custom: { yTitle: "Response gap (pp)" }, columnUnits: { response_gap_pp: "pp" } });
  fireEvent.click(screen.getByRole("button", { name: "Other gap · pp" }));
  expect(current().custom.yTitle).toBe("Other gap (pp)");
});

it("sends explicitly unstacked comparison series to the store without the reconciliation row", () => {
  render(<ResultFigure question="Compare gross and net cost" sql={null} chartType="stacked_bar"
    columns={["region", "gross_cost", "net_cost", "checks"]}
    rows={[["East", 12, 9, 2], ["West", 10, 7, 3], ["Total", 22, 16, 5]]}
    chartConfig={{category:"region", series:[{field:"gross_cost"}, {field:"net_cost"}], stacked:false}} />);
  const result = current();
  expect(result.chartType).toBe("grouped_bar");
  expect(result.rows).toHaveLength(4);
  expect(result.rows.flatMap((r: unknown[]) => r[2])).toEqual([12,9,10,7]);
});

it("hands the editor the exact series selected on a wide answer", () => {
  const finding = {...base, columns:["team","people","hours","cost","unit_cost"],
    rows:[["East",5,10,100,10],["West",4,16,32,2]],row_count:2,
    column_units:{cost:"currency:GBP",unit_cost:"currency:GBP"}};
  render(<Exhibit finding={finding} claim="Team cost" answer="" />);
  expect(current()).toMatchObject({chartType:TYPE_TO_HINT.bar,columns:["team","cost"],
    rows:[["East",100],["West",32]],columnUnits:{cost:"currency:GBP"}});
  fireEvent.click(screen.getByRole("button",{name:"People"}));
  expect(current()).toMatchObject({columns:["team","people"],rows:[["East",5],["West",4]]});
});

it("uses the store waterfall and shows the checked net outside its running sum", () => {
  const finding = {...base,columns:["mix_pp","within_rate_pp","gap_pp"],rows:[[4,-1,3]],row_count:1};
  render(<Exhibit finding={finding} claim="What changed" answer="" />);
  expect(current()).toMatchObject({chartType:TYPE_TO_HINT.waterfall,rows:[["Mix",4],["Within rate",-1]]});
  expect(screen.getByText("+3 pp")).toBeVisible();
});

it("keeps coverage counts alongside a shared grouped chart", () => {
  const finding = {...base,columns:["week","converted","not_converted","converted_with_tag","not_converted_with_tag"],
    rows:[["Q1",10,0,3,0],["Q2",20,20,10,0]],row_count:2};
  render(<Exhibit finding={finding} claim="Tag coverage of converted and non-converted sessions" answer="" />);
  expect(current()).toMatchObject({chartType:TYPE_TO_HINT["grouped-bar"],
    rows:[["Q1","Converted",30],["Q2","Converted",50],["Q2","Not converted",0]]});
  expect(screen.getByText("No sessions")).toBeVisible();
  expect(screen.getByText("0 of 20")).toBeVisible();
});

it("uses the store for contributions and for the two-period rate comparison", () => {
  render(<RateChangeView change={rates.initial} />);
  expect(current().chartType).toBe(TYPE_TO_HINT.bar);
  fireEvent.click(screen.getByRole("button",{name:"Compare rates"}));
  expect(current().chartType).toBe(TYPE_TO_HINT["grouped-bar"]);
  expect(current().rows.slice(0,2)).toEqual([["Lifecycle","Earlier",8],["Lifecycle","Later",1]]);
});

it("persists an edit for just its reply, finding and fields and never saves a default", async () => {
  const get = vi.spyOn(api, "getVizConfigs").mockResolvedValue({});
  const put = vi.spyOn(api, "saveVizConfig").mockResolvedValue(undefined);
  const finding = {...base, columns:["team","people","cost"],rows:[["East",5,100],["West",4,32]],
    row_count:2, column_units:{cost:"currency:GBP"}};
  // ResultChartCard commits labels with the editor's complete field selection.
  const edit = {shown:{...QUERY_DEFAULT, as:"bar", x:"team", series:[{column:"cost",agg:"sum"}], labels:false}};
  const answer = (scope: string) => <AnswerChartScope scope={scope}>
    <Exhibit finding={finding} claim="Cost by team" answer="" />
  </AnswerChartScope>;
  try {
    const { rerender } = render(answer("first"));
    await screen.findByTestId("store-card");
    expect(put).not.toHaveBeenCalled();
    act(() => current().onConfigChange(edit));
    fireEvent.click(screen.getByRole("button",{name:"People"}));
    expect(current().config).toBeUndefined();
    await waitFor(() => expect(put).toHaveBeenCalledWith("first",JSON.stringify(["f",["team","cost"]]),edit));
    expect(get).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button",{name:"Cost · GBP"}));
    expect(current().config).toEqual(edit);
    rerender(answer("second"));
    await screen.findByTestId("store-card");
    expect(current().config).toBeUndefined();
    expect(put).toHaveBeenCalledTimes(1);
  } finally {
    get.mockRestore();
    put.mockRestore();
  }
});

it("shares the Viz plot while keeping distinct checks beside the same comparison", () => {
  const detail = { ...base, row_count: 2, columns: ["region", "gross_cost", "net_cost", "events"],
    rows: [["East", 12, 9, 3], ["West", 10, 7, 2]] };
  const audited = { ...detail, finding_id: "audit", row_count: 3,
    columns: ["region", "gross_cost", "net_cost", "residual"],
    rows: [["East", 12, 9, 0], ["West", 10, 7, 0], ["Total", 22, 16, 0]] };
  const items = [{ grid: detail, claim: "Cost by region" }, { grid: audited, claim: "Reconciliation" }];
  const plans = planExhibits(items);
  expect(plans.map(p => p.repeated)).toEqual([false, true]);
  render(<>{items.map(({grid, claim}, i) =>
    <Exhibit key={grid.finding_id} finding={grid} plan={plans[i]} claim={claim} answer="" multiple />)}</>);
  expect(screen.getAllByTestId("store-card")).toHaveLength(1);
  expect(screen.getAllByRole("table")).toHaveLength(2);
  audited.rows[1][2] = 6;
  expect(planExhibits(items)[1].repeated).toBe(false);
});

it("shows the reconciliation residual in the table without adding a category to the chart", () => {
  const finding = { ...base, row_count: 3, columns: ["region", "cost_change", "units_change"],
    rows: [["East", 1200, 3], ["West", 1000, 2], ["Total (group sum minus full population)", 0, 0]] };
  render(<Exhibit finding={finding} claim="Regional counts reconcile" answer="" />);
  expect(screen.queryByTestId("store-card")).toBeNull();
  expect(screen.getByRole("table")).toHaveTextContent("Total (group sum minus full population)");
});

it("keeps an independent control alongside totals without plotting either as a peer", () => {
  const finding = { ...base, row_count: 4, columns: ["team", "gross_cost", "net_cost", "tax"],
    rows: [["East", 12, 9, 3], ["West", 10, 7, 3], ["Total", 22, 16, 6], ["Control delta: sums minus overall", 0, 0, 0]] };
  render(<Exhibit finding={finding} claim="Compare gross and net costs" answer="" />);
  expect(current().rows.map((row: unknown[]) => row[0])).toEqual(["East", "East", "West", "West"]);
  expect(screen.getByRole("table")).toHaveTextContent("Control delta: sums minus overall");
});

it("keeps summary-only audit dates and residuals out of a measured rate comparison", () => {
  const finding = { ...base, row_count: 3, columns: ["team", "attempts", "accepted", "success_pct",
    "success_gap_pp_vs_control", "observed_through", "count_reconciliation_delta"],
    rows: [["First", "150", "120", "80.00", "-10", "NULL", "NULL"],
      ["Control", "200", "180", "90.00", "NULL", "NULL", "NULL"],
      ["Total", "350", "300", "85.71", "NULL", "2024-02-29", "0"]] };
  const { rerender } = render(<Exhibit finding={finding} claim="Compare success" answer="" />);
  expect(current()).toMatchObject({ columns: ["team", "success_pct"], rows: [["First", 80], ["Control", 90]],
    columnUnits: { success_pct: "percent-points" } });
  expect(screen.getByRole("table")).toHaveTextContent("2024-02-29");
  const inconsistent = { ...finding, rows: finding.rows.map(row => [...row]) };
  inconsistent.rows[1][2] = "80";
  rerender(<Exhibit finding={inconsistent} claim="Compare success" answer="" />);
  expect(screen.queryByTestId("store-card")).toBeNull();
  expect(screen.getByRole("table")).toHaveTextContent("Total");
});

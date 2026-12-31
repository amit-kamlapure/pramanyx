// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { supportingFigures } from "@/lib/supportingFigures";
import { Exhibit } from "./AnswerExhibit";

vi.mock("@/components/charts/ResultChartCard", () => ({
  ResultChartCard: () => <div data-testid="chart" />,
}));

const base = {
  title: "Expenses", sql: "SELECT ...", finding_id: "f", interpretation: "", key_numbers: [],
  chart_type: "auto", is_significant: false,
};
const teams = {
  ...base, columns: ["team", "members", "hours", "expenses_gbp", "cost_per_hour_gbp"],
  rows: [["East", 12, 24, 300, 12.5], ["West", 5, 11, 0, 0]], row_count: 2,
  column_units: { expenses_gbp: "currency:GBP", cost_per_hour_gbp: "currency:GBP" },
};

it("shows all inputs with the chart and keeps the exact source available", () => {
  const show = vi.fn();
  render(<Exhibit finding={teams} claim="Team comparison" answer="" onShowSource={show} />);
  const table = within(screen.getByTestId("supporting-figures"));
  expect(table.getAllByRole("columnheader").map(h => h.textContent)).toEqual(["Team","East","West"]);
  expect(table.getAllByRole("rowheader")).toHaveLength(4);
  expect(table.getByText("£12.50")).toBeVisible();
  expect(table.getAllByText("£0.00")).toHaveLength(2);
  expect(screen.getByTestId("chart")).toBeVisible();
  fireEvent.click(screen.getByTitle(/Data \+ SQL/));
  expect(show).toHaveBeenCalledWith(expect.objectContaining({rows:teams.rows,columns:teams.columns,sql:teams.sql}));
  fireEvent.click(screen.getByText("Source rows"));
  expect(screen.getByText("Source rows")).toHaveAttribute("aria-expanded","true");
});

it("pairs reordered fields by name and keeps independent inputs without calculating a new delta", () => {
  const finding = {...base,row_count:1,columns:["after_fees_eur","hours_before","before_fees_eur","hours_after","threshold_eur","fee_delta_eur","count"],
    rows:[["5.55",5,6,7,"10.005","-0.45",21]]};
  render(<Exhibit finding={finding} claim="Fee scenario" answer="" />);
  const [pairs, context] = within(screen.getByTestId("supporting-figures")).getAllByRole("table");
  expect(within(pairs).getByText("Fees").closest("tr")).toHaveTextContent("Fees€6.00€5.55");
  expect(within(pairs).getByText("Hours").closest("tr")).toHaveTextContent("Hours57");
  expect(context).toHaveTextContent("€10.005");
  expect(context).toHaveTextContent("-€0.45");
  expect(context).toHaveTextContent("21");
});

it("shows a full decomposition with the signed values even when quoted in prose", () => {
  const finding = {...base,row_count:1,columns:["volume_effect_usd_per_unit","price_effect_usd_per_unit","observed_gap_usd_per_unit","residual_usd_per_unit"],
    rows:[["-2.41",5.15,2.74,"-0.00"]]};
  render(<Exhibit finding={finding} claim="Unit prices" answer="Prices rose by $2.74." />);
  const table = within(screen.getByTestId("supporting-figures"));
  for (const value of ["-$2.41","$5.15","$2.74","$0.00"]) expect(table.getByText(value)).toBeVisible();
});

it("does not reinterpret incomplete, ambiguous or mixed-unit comparisons", () => {
  const cases: Parameters<typeof supportingFigures>[0][] = [
    {...teams,row_count:3}, {...teams,rows:[teams.rows[0],teams.rows[0]]},
    {...teams,rows:[teams.rows[0],["Other",5,"",13,0]]},
    {...teams,rows:[teams.rows[0],["Other",5,null,13,0]]},
    {...teams,rows:[teams.rows[0],["Other",5,NaN,13,0]]},
    {...teams,column_units:{ expenses_gbp:"currency:EUR" }},
    {columns:["cost_before_eur","cost_after_usd","net"],rows:[[4,7,3]],row_count:1},
    {columns:["before_rate","after_rate","net"],column_units:{before_rate:"ratio",after_rate:"percent-points"},rows:[[0.4,70,3]],row_count:1},
  ];
  for (const bad of cases) expect(supportingFigures(bad)).toBeNull();
});

it("preserves explicit charts, errors and warnings", () => {
  const {rerender}=render(<Exhibit finding={{...teams, chart_type:"line"}} claim="Teams" answer="" />);
  expect(screen.queryByTestId("supporting-figures")).toBeNull();
  for (const extra of [{error:"Incomplete"},{trust_caveat:"Check source"},{chart_config:{x:"hours"}}]) {
    rerender(<Exhibit finding={{...teams,...extra}} claim="Teams" answer="" />);
    expect(screen.queryByTestId("supporting-figures")).toBeNull();
  }
});

it("keeps component steps in order, with missing levels distinct from zero", () => {
  const result = {...base,columns:["net_change_gbp","component","running_cost_gbp"],
    rows:[[14,"Volume",350],[-7,"Price","NULL"],[7,"Total",null],[0,"Residual",null]], row_count:4};
  render(<Exhibit finding={result} claim="Unit costs" answer="" />);
  const table = within(screen.getByTestId("supporting-figures"));
  expect(table.getAllByRole("rowheader").map(el => el.textContent)).toEqual(["Volume","Price","Total","Residual"]);
  expect(table.getByText("Price").closest("tr")).toHaveTextContent("Price-£7.00—");
  expect(table.getByText("Residual").closest("tr")).toHaveTextContent("Residual£0.00—");
});

it("keeps a measured total beside its groups instead of plotting it as a competitor", () => {
  const result = {...teams,row_count:3,rows:[...teams.rows,["Total eligible",17,35,300,8.57]]};
  render(<Exhibit finding={result} claim="Team expenses" answer="" />);
  const support = within(screen.getByTestId("supporting-figures"));
  expect(support.getByText("Total eligible")).toBeVisible();
  expect(support.getByText("Members").closest("tr")).toHaveTextContent("Members12517");
  expect(screen.queryByTestId("chart")).toBeNull();
  expect(screen.getByText("Source rows")).toBeVisible();
});

it("keeps reference and difference rows below the groups, including nonzero mismatches", () => {
  const rows = [...teams.rows, ["Total",17,35,300,8.57], ["Reference",17,36,308,8.56],
    ["Difference (sum minus reference)",0,-1,-8,"NULL"]];
  const result = {...teams, rows, row_count:rows.length};
  render(<Exhibit finding={result} claim="Expenses by team" answer="" />);
  const [groups, checks] = within(screen.getByTestId("supporting-figures")).getAllByRole("table");
  expect(within(groups).getAllByRole("columnheader").map(h => h.textContent)).toEqual(["Team","East","West","Total"]);
  expect(within(checks).getByText("Expenses").closest("tr")).toHaveTextContent("Expenses£308.00-£8.00");
  expect(within(checks).getByText("Members").closest("tr")).toHaveTextContent("Members170");
  expect(within(checks).getByText("—")).toBeVisible();
  expect(screen.queryByTestId("chart")).toBeNull();
  expect(supportingFigures({...result,rows:[...rows.slice(0,-1),["South",0,-1,-8,null]]})).toBeNull();
  expect(supportingFigures({...result,rows:[["East",12,null,300,12.5],...rows.slice(1)]})).toBeNull();
});

it("keeps independent checks and percentage-point gaps distinct from the monetary measure", () => {
  const units = { fees: "currency:GBP", net_reconciliation_delta: "currency:GBP" };
  const result = {
    columns: ["team", "fees", "active_reconciliation_delta", "gap_pp", "net_reconciliation_delta", "fee_delta_gbp"],
    column_units: units, row_count: 2, rows: [["A", 250, 0, -0.12, 0, 2], ["B", 80, 1, 0, 0.02, -3]],
  };
  expect(supportingFigures(result)?.[0].rows).toEqual([
    ["Fees", "£250.00", "£80.00"],
    ["Active Reconciliation Delta", "0", "1"],
    ["Gap (pp)", "-0.12", "0"],
    ["Net Reconciliation Delta", "£0.00", "£0.02"],
    ["Fee Delta", "£2.00", "-£3.00"],
  ]);
});

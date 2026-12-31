import { expect, it } from "vitest";
import { chartFreeProse, comparisonChart, pairedHint, visibleResults, withoutTextCharts } from "./answerCharts";

const finding = {
  chart_type:"auto", row_count:2, columns:["zone","cost_eur"],
  rows:[["S",5],["N",9]],
};

it("selects a single requested measure ahead of automatic pairs only when unambiguous and complete", () => {
  const data = { columns: ["area", "before_cost", "after_cost", "wait_time", "sales_usd", "sales_eur"],
    rows: [["E", 9, 7, 24, 10, 9], ["W", 8, 5, 15, 20, 18], ["Overall", 17, 12, null, 30, 27]] };
  const question = "Graph the wait time by area.";
  expect(comparisonChart(data, question)).toMatchObject({ columns: ["area", "wait_time"], rows: [["E", 24], ["W", 15]] });
  for (const other of ["Compare wait time by area", "Do not plot wait time", "Plot wait time and sales", "Plot wait time, sales by area",
    "Plot sales by area", "Plot wait time by week", "Plot wait time. Chart before cost."]) {
    expect(comparisonChart(data, other)).toEqual(comparisonChart(data));
  }
  data.rows[1][3] = null;
  expect(comparisonChart(data, question)).toEqual(comparisonChart(data));
});

it("keeps a point gap distinct from a percentage with unknown scale", () => {
  const data = { columns: ["area", "response_gap_pp", "share_pct"], rows: [["E", -0.5, 0.4], ["W", 0, 0.8]] };
  expect(comparisonChart(data, "Plot response gaps by area")).toMatchObject({
    custom: { yTitle: "Response Gap (pp)" }, columnUnits: { response_gap_pp: "pp" },
  });
  const share = comparisonChart(data, "Plot share");
  expect(share?.columns).toEqual(["area", "share_pct"]);
  expect(share?.columnUnits).toEqual({});
});

it("keeps explicit units and the evidence for Viz's small-sample warning", () => {
  const data = { columns: ["area", "response_rate", "surveys", "responses", "wait_time"],
    rows: [["E", 0.5, 2, 1, 24], ["W", 0.25, 100, 25, 15]] };
  expect(comparisonChart(data, "Plot response rates")).toMatchObject({
    columns: ["area", "response_rate", "responses", "surveys"], columnUnits: { response_rate: "ratio" },
  });
  expect(comparisonChart({ ...data, column_units: { response_rate: "number" } }, "Plot response rates")
    ?.columnUnits).toEqual({ response_rate: "number" });
});

it("plots signed changes with a redundant total marker but keeps real dimensions separate", () => {
  const data = {
    columns:["row_type","team","original_usd","new_usd","net_change_usd"],
    rows:[["Team","West",20,17,-3],["Team","East",10,13,3],["Total","Total",30,30,0]],
  };
  expect(comparisonChart(data)).toMatchObject({
    chartType:"bar", columns:["team","net_change_usd"], rows:[["West",-3],["East",3]],
  });
  expect(data.rows).toHaveLength(3);
  expect(comparisonChart({...data,columns:["tier", ...data.columns.slice(1)]})).toBeNull();
  expect(comparisonChart({...data,rows:[data.rows[0],["Group","East",10,13,3],data.rows[2]]})).toBeNull();
  expect(comparisonChart({...data,rows:[...data.rows.slice(0,2),["Total","North",30,30,0]]})).toBeNull();
});

it("pairs two cutoffs of the same measure in time order without ranks or totals", () => {
  const data = {
    columns:["region","day_12_net_usd","day_3_net_usd","day_12_rank","day_3_rank"],
    rows:[["E",60,90,2,1],["W",65,70,1,2],["Total",125,160,null,null]],
  };
  const chart = comparisonChart(data);
  expect(chart?.chartType).toBe("grouped_bar");
  expect(chart?.rows.map(row => row[2])).toEqual([90,60,70,65]);
  expect(comparisonChart({...data,column_units:{day_3_net_usd:"currency:EUR"}})).toBeNull();
  expect(comparisonChart({...data,columns:data.columns.map(c=>c.replace("3_net","3_fee"))})).toBeNull();
});

it("prefers a richer comparison regardless of order, keeping different values or units", () => {
  const richer = {...finding, columns:[...finding.columns,"sales"], rows:[["N",9,20],["S",5,6]]};
  const changed = {...finding,rows:[["S",6],["N",9]]};
  const differentUnit = {...finding,column_units:{cost_eur:"currency:USD"}};
  const items = [finding,richer,changed,differentUnit,{...finding,trust_caveat:"provisional"}];
  expect(visibleResults(items).map(x => x.index)).toEqual([1,2,3,4]);
  expect(visibleResults([richer,finding]).map(x => x.index)).toEqual([0]);
});

it("never converts the length of decorative text into an amount", () => {
  const mixed = {...finding,columns:["zone","bar","cost_eur"],rows:[["S","██ 5",5],["N","███ 9",9]]};
  const bars = {...finding,columns:["zone","bar"],rows:[["N","####"],["S","###"]]};
  expect(visibleResults([bars,mixed,finding]).map(x => x.grid)).toEqual([finding]);
  expect(mixed.columns).toHaveLength(3);
  expect(withoutTextCharts({...finding, rows:[["Group #1",1],["Group #2",2]]}).columns).toEqual(finding.columns);
});

it("projects same-unit measures without a total or unrelated measures", () => {
  const grid = {columns:["zone","orders","gross_value_eur","net_value_eur","share_pct"],
    rows:[["N",2,"8.90",6,20],["S",3,7,3,10],["Overall",5,15.9,9,30]]};
  expect(comparisonChart(grid)).toMatchObject({chartType:"grouped_bar",columns:["zone","Measure","Amount (EUR)"], rows:[["N","Gross Value",8.9],["N","Net Value",6],["S","Gross Value",7],["S","Net Value",3]]});
  expect(comparisonChart({...grid,column_units:{net_value_eur:"currency:USD"}})).toBeNull();
  expect(comparisonChart({...grid,rows:[grid.rows[0],grid.rows[0]]})).toBeNull();
  expect(comparisonChart({...grid,rows:[grid.rows[0],["S",4,null,3,1]]})).toBeNull();
});

it("draws a signed change once without a total on the category axis", () => {
  const grid={columns:["team","start","end","shift"],rows:[["X",7,5,-2],["Y",3,5,2],["Total",10,10,0]]};
  expect(comparisonChart(grid)).toMatchObject({chartType:"bar", rows:[["X",-2],["Y",2]]});
});

it("matches the same signed series with or without its verified total", () => {
  const total = {...finding, row_count:3, rows:[...finding.rows,["Total",14]]};
  expect(visibleResults([finding,total]).map(x => x.index)).toEqual([1]);
  expect(visibleResults([total,{...total,rows:[...finding.rows,["Total",12]]}])).toHaveLength(2);
});

it("respects saved filter membership and a stated scatter request", () => {
  const result = { columns:["office","gross_cost","net_cost","total_gross_cost","total_net_cost","cost_change"],
    rows:[["X",9,4,19,10,-5],["Y",10,6,19,10,-4],["Other",0,0,19,10,0],["Total",19,10,19,10,-9]] };
  const config = {x:"gross_cost",y:"net_cost",color:"office",filter:{field:"office",oneOf:["X","Y"]}};
  expect(pairedHint(result, config, "Compare both amounts")?.rows).toHaveLength(4);
  expect(pairedHint(result, config, "Scatter plot")).toBeNull();
  expect(pairedHint(result, {...config,filter:{gt:0}}, "Compare")).toBeNull();
  const filtered = {...config, filter:{field:"net_cost", operator:">", value:0}, exclude_categories:["Total"]};
  expect(pairedHint(result, filtered, "Compare")?.rows.map(r => r[0])).toEqual(["X","X","Y","Y"]);
  expect(pairedHint(result, {...filtered, exclude_categories:["X"]}, "Compare")).toBeNull();
  expect(pairedHint(result, {...filtered, filter:{...filtered.filter, field:"missing"}}, "Compare")).toBeNull();
  expect(comparisonChart(result)?.chartType).toBe("grouped_bar");
});

it("uses named grouped measures even with auxiliary verification fields", () => {
  const rows = [["A", 10, 7, "True"], ["B", 3, 2, "False"], ["Other", 0, 0, "False"], ["Total", 13, 9, null]];
  const grid = { columns: ["region", "gross_cost", "net_cost", "leader"], rows };
  const config = { layout: "grouped", category: "region", series: [{field:"gross_cost"}, {field:"net_cost"}], exclude_categories:["Other"] };
  expect(pairedHint(grid, config, "Compare")?.rows.map(r => [r[0], r[2]])).toEqual([["A",10],["A",7],["B",3],["B",2]]);
  expect(pairedHint(grid, {...config, series:["gross_cost","missing"]}, "Compare")).toBeNull();
  const unstacked = { ...config, layout: undefined, stacked: false };
  expect(pairedHint(grid, unstacked, "Compare")?.rows).toEqual(pairedHint(grid, config, "Compare")?.rows);
  expect(pairedHint(grid, unstacked, "Use stacked bars")).toBeNull();
  expect(grid.rows).toHaveLength(4);
});

it("cleans decorative series from older Markdown sections without losing nearby evidence", () => {
  const series = "Each block represents three units.\n\n```text\nA ███\nB █████\n```";
  expect(chartFreeProse(series)).toBe("");
  expect(chartFreeProse("B leads.\n"+series)).toBe("B leads.");
  const sql = "```sql\nselect 4 * 5\n```";
  expect(chartFreeProse(sql)).toBe(sql);
});

it("keeps total-only checks out of a signed series, even when the total comes first", () => {
  const grid = {columns:["team","change_eur","total_count","residual"],
    rows:[["Total",-7,30,0],["A",-5,"NULL",null],["B",-2,null,null]]};
  expect(comparisonChart(grid)).toMatchObject({chartType:"bar", rows:[["A",-5],["B",-2]]});
  expect(comparisonChart({...grid, rows:[...grid.rows,["C",0,4,null]]})).toBeNull();
});

it("projects equivalent signed measures once while preserving divergent measures", () => {
  const grid = {columns:["team","net_change_eur","signed_change_eur"],
    rows:[["A",-12,-12],["B",8,8],["Total",-4,-4]]};
  expect(comparisonChart(grid)?.rows).toEqual([["A",-12],["B",8]]);
  grid.rows[0][2] = -11;
  expect(comparisonChart(grid)).toBeNull();
});

it("distinguishes a labeled control calculation from a real control group", () => {
  const grid = {columns:["arm","gross_cost","net_cost"],
    rows:[["Control",20,19],["A",10,8],["Total",30,27],["Control: sum minus overall",0,0]]};
  expect(comparisonChart(grid)?.rows.map(r => r[0])).toEqual(["Control","Control","A","A"]);
});

it("prefers the measured pair over gaps to a leader and retains structured checks in the source", () => {
  const grid = {columns:["area","gross_cost","net_cost","gross_gap","net_gap","change","audit_controls"],
    rows:[["A",40,36,0,0,-4,"{checks: 0}"],["B",20,19,20,17,-1,null]]};
  expect(comparisonChart(grid)?.rows.map(r => r[2])).toEqual([40,36,20,19]);
  expect(grid.rows[0][6]).toBe("{checks: 0}");
});

it("pairs like-for-like rates without projecting membership counts", () => {
  const grid = {columns:["group","same_site_users","any_site_users","same_site_pct","any_site_pct"],
    rows:[["A",1,3,10,30],["B",2,4,20,40],["Total (visits)",3,7,null,null]]};
  expect(comparisonChart(grid)?.rows.map(r => r[2])).toEqual([10,30,20,40]);
  expect(comparisonChart(grid)?.rows.slice(0,2).map(r => r[1])).toEqual(["Same Site","Any Site"]);
});

it("plots a swing separately from directional components and reconciliation checks", () => {
  const grid = {columns:["unit","incoming_change_usd","outgoing_change_usd","net_swing_usd","reconciliation_delta_usd"],
    rows:[["A",3,5,-2,0],["B",5,3,2,0],["Total",8,8,0,0]]};
  expect(comparisonChart(grid)).toMatchObject({
    chartType:"bar",columns:["unit","net_swing_usd"],rows:[["A",-2],["B",2]],
  });
  expect(comparisonChart({...grid,columns:grid.columns.map(c=>c.replace("incoming_change","cost_swing"))})).toBeNull();
});

it("plots a signed adjustment with ranks but never an audit delta by itself", () => {
  const grid = {columns:["area","units","signed_adjustment_gbp","rank"],
    rows:[["X",20,-1.5,2],["Y",10,3,1]]};
  expect(comparisonChart(grid)).toMatchObject({
    chartType:"bar",columns:["area","signed_adjustment_gbp"],rows:[["X",-1.5],["Y",3]],
  });
  expect(comparisonChart({...grid,columns:["area","units","reconciliation_delta_gbp","rank"]})).toBeNull();
});

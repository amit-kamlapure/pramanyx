import { expect, it } from "vitest";
import { HINT_TO_TYPE } from "../chartTypeInference";
import { resolveChart } from "../drawn";
import { percentScales } from "@/lib/columnUnits";
import { compile, type TopLevelSpec } from "vega-lite";
import { parse, View } from "vega";
import { buildVegaConfig, printVegaTokens } from "./config";
import { comparisonStory, comparisonData } from "./comparisonStory";

const drivers = {
  columns: ["usage_effect_gbp", "price_effect_gbp", "net_change_gbp"],
  rows: [[-128.31, 26.01, -102.30]], row_count: 1,
  column_units: { price_effect_gbp: "currency:GBP" },
};
const cohorts = {
  columns: ["month", "patients", "success_rate_pct", "delta_pp"],
  column_units: {success_rate_pct: "percent-points"},
  rows: [["April", 240, 0.55, null], ["May", 210, 4.9, 4.35]], row_count: 2,
};
it("reconciles before showing the offset and net", () => {
  const chart = comparisonStory(drivers)!;
  expect(chart.bridge).toBe(true);
  expect(chart.measures[0].points.map(p => [p.start,p.end])).toEqual([[0,-128.31],[-128.31,-102.30],[0,-102.30]]);
  for (const row of [[-120,30,-91], [0,0,0], [null,44,44], [1.001,2,3.001]]) {
    expect(comparisonStory({ ...drivers, rows:[row] })).toBeNull();
  }
  expect(comparisonStory({ ...drivers, column_units: { ...drivers.column_units, usage_effect_gbp: "currency:CAD" } })).toBeNull();
});

it("keeps the basis visible without inferring a percent scale from a small number", () => {
  const story = comparisonStory(cohorts)!;
  expect(story.measures[0].points.map(p => p.display)).toEqual(["0.55%", "4.9%"]);
  expect(story.measures[1].points.map(p => p.display)).toEqual(["240","210"]);
  expect(comparisonStory({ ...cohorts, row_count: 3 })).toBeNull();
  for (const wrong of [["April",210,4.9,4.35],["Total",210,3,2],["May",210,null,3],["May",210,"NaN",3]]) {
    expect(comparisonStory({ ...cohorts, rows:[cohorts.rows[0],wrong] })).toBeNull();
  }
});

it.each([420,920])("renders real Vega-Lite bars with labelled values at %i px", async width => {
  for (const input of [drivers, cohorts]) {
    const story = comparisonStory(input)!;
    for (const measure of story.measures) {
      const data = comparisonData(story, measure);
      const resolved = resolveChart({ ...data, showLabels: true })!;
      const spec = { ...resolved.spec, width, height: 220 };
      const { spec: compiled } = compile(spec as unknown as TopLevelSpec, { config: buildVegaConfig(printVegaTokens()) });
      const view = new View(parse(compiled), {renderer:"none"});
      try {
        const svg = await view.toSVG();
        for (const p of measure.points.filter(p => p.kind !== "Net")) {
          expect(svg).toContain(">" + p.label + "<");
        }
        expect(svg.match(/aria-roledescription="bar"/g)).toHaveLength(data.rows.length);
        expect(svg).not.toContain("NaN");
      } finally { view.finalize(); }
    }
  }
});

it("validates signed currency totals, preserving real zeros and declining mismatches", () => {
  const data = {columns: ["branch", "sales_change"], column_units: {sales_change:"currency:USD"},
    rows: [["North", -15], ["South", 4], ["West", 0], ["Overall", -11]], row_count:4};
  const series = comparisonStory(data)!.measures[0];
  expect(series.points.map(p => p.end)).toEqual([-15,4,0]);
  expect(series.points[2].kind).toBe("Unchanged");
  expect(comparisonStory({...data, rows:[...data.rows.slice(0,-1),["Overall", -12]]})).toBeNull();
});

it("rejects an unexplained residual and percent / point confusion", () => {
  const columns = ["mix_pp","within_rate_pp","gap_pp","residual_pp"];
  const data = {columns, rows:[[2.3512,-0.3512,2,0]], row_count:1};
  expect(comparisonStory(data)!.measures[0].points.map(p=>p.display)).toEqual(["+2.3512 pp","−0.3512 pp","+2 pp"]);
  expect(percentScales(columns,data.rows,null,/rate/).within_rate_pp).toBe("pp");
  expect(comparisonStory({...data,rows:[[3,-1,2,1]]})).toBeNull();
  expect(comparisonStory({...data,rows:[[3,-1,3,0]]})).toBeNull();
  expect(comparisonStory({...data,column_units:{mix_pp:"ratio"}})).toBeNull();
  expect(comparisonStory({...data,columns:["a_pp","b_pp","gap_pp","residual_pp"]})).toBeNull();
});

it("never draws a missing rate as a zero", () => {
  const data = {columns:["team","change_pp","rate_flag"],row_count:3,
    rows:[["Red",1,"defined"],["Blue",-3,"defined"],["Yellow",null,"no basis"]]};
  const series = comparisonStory(data)!.measures[0];
  expect(series.omitted).toEqual(["Yellow"]);
  expect(series.points.map(p=>p.label)).toEqual(["Red","Blue"]);
});

it("uses explicit ratio units, declining ambiguous sub-one shorthand", () => {
  const data = { ...cohorts, rows:[["A",25,0.4,null],["B",20,0.5,10]] };
  expect(comparisonStory({...data,column_units:{}})).toBeNull();
  expect(comparisonStory({...data,column_units:{success_rate_pct:"ratio"}})!.measures[0].points[0].display).toBe("40%");
});

it("travels through the shared result chart resolver as serializable Vega-Lite", () => {
  for (const input of [drivers, cohorts]) {
    const story = comparisonStory(input)!;
    for (const m of story.measures) {
      const chartType = story.bridge ? "waterfall" : "bar";
      const data = comparisonData(story, m);
      const resolved = resolveChart({ ...data, showLabels:true })!;
      expect(resolved.tier).toBe(1);
      expect(HINT_TO_TYPE[resolved.resolved]).toBe(chartType);
      expect(data.columns).toHaveLength(2);
      if (story.bridge) {
        expect(data.rows).toEqual([["Usage",-128.31],["Price",26.01]]);
        expect(data.columnUnits).toEqual({effects:"currency:GBP"});
      } else if (m.id === "success_rate_pct") {
        expect(data.columnUnits).toEqual({success_rate_pct:"ratio"});
        expect(Number(data.rows[0][1])).toBeCloseTo(0.0055);
      }
      expect(resolveChart({...data, showLabels:true, chartConfig:{ comparisonMeasure:m.id }})?.spec)
        .toEqual(resolved.spec);
    }
  }
});

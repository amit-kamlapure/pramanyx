// @vitest-environment node
import { expect, it } from "vitest";
import { compile, type TopLevelSpec } from "vega-lite";
import { parse, View } from "vega";
import { resolveChart } from "../drawn";
import { coverageData, evidenceForClaim } from "./coverage";
import { buildVegaConfig, printVegaTokens } from "./config";

const claim = "Order-level campaign IDs cover converting and non-converting sessions.";
const columns = ["week", "sessions", "converted", "not_converted", "converted_with_order_campaign", "not_converted_with_order_campaign"];
const rows = [["14–20 Dec",579,22,557,22,0],["21–27 Dec",501,26,475,26,0]];

it.each([330,650])("renders the two populations with their own denominators at %i pixels", async width => {
  const result = evidenceForClaim(claim, {columns, rows});
  if (result?.kind !== "coverage") throw Error("expected a coverage chart");
  const data = coverageData(result);
  const resolved = resolveChart({...data.chart, showLabels:true})!;
  expect(resolved.resolved).toBe("grouped-bar");
  const spec = {...resolved.spec, width, height:240};
  const {spec: compiled} = compile(spec as unknown as TopLevelSpec, {config: buildVegaConfig(printVegaTokens())});
  const view = new View(parse(compiled), {renderer:"none"});
  try {
    const svg = await view.toSVG();
    for (const label of ["14–20 Dec","21–27 Dec","Converted","Not converted"])
      expect(svg).toContain(label);
    expect(data.values.map(c => c.counts)).toEqual(["22 of 22","0 of 557","26 of 26","0 of 475"]);
    expect(data.values.map(c => c.percent)).toEqual(["100%","0%","100%","0%"]);
    expect(svg.match(/aria-roledescription="bar"/g)).toHaveLength(4);
    expect(svg).not.toMatch(/NaN|>579<|>501</);
  } finally { view.finalize(); }
});

it("distinguishes an empty denominator from zero matches and respects changed data", () => {
  const result = evidenceForClaim(claim,{columns,rows:[["Q3",10,10,0,4,0],["Q4",20,8,12,0,3]]});
  if (result?.kind !== "coverage") throw Error("expected a coverage chart");
  expect(coverageData(result).chart.rows).toEqual([["Q3","Converted",40],["Q4","Converted",0],["Q4","Not converted",25]]);
  expect(coverageData(result).values.map(v => v.percent)).toEqual(["40%","—","0%","25%"]);
});

it("does not guess missing, duplicated or inconsistent coverage inputs", () => {
  for (const invalid of [
    {columns:columns.slice(0,-1), rows}, {columns,rows:[...rows,rows[0]]},
    {columns,rows:[["Q1",10,5,5,null,0]]}, {columns,rows:[["Q1",10,5,5,6,0]]},
  ]) expect(evidenceForClaim(claim,invalid)).toEqual({kind:"table"});
  expect(evidenceForClaim("Total sessions fell between weeks.",{columns,rows})).toBeNull();
});

it("shows the checked channel and ID matches without ranking unrelated campaigns", () => {
  const result = evidenceForClaim("Email campaign IDs were tested for newsletter or UTM tags.", {
    columns:["channel","campaigns","newsletter_or_utm_like_ids"],rows:[["social",99,10],["email",70,3]],
  });
  expect(result).toMatchObject({kind:"counts",rows:[["email",70,3]]});
});

// @vitest-environment node
import { expect, it } from "vitest";
import { compile, type TopLevelSpec } from "vega-lite";
import { parse, View } from "vega";
import { resolveChart } from "../drawn";
import { rateChangeData } from "./rateChange";
import sample from "./rateChange.fixture.json";

it.each([false, true])("renders both scopes through Vega-Lite, comparison = %s", async rates => {
  for (const change of [sample.initial, sample.revised, sample.mix]) {
    const data = rateChangeData(change, rates);
    const chart = resolveChart({...data, showLabels:true})!;
    expect(chart.resolved).toBe(rates ? "grouped-bar" : "bar_horizontal");
    const spec = { ...chart.spec, width: 520, height: 300 };
    const view = new View(parse(compile(spec as unknown as TopLevelSpec).spec), { renderer: "none" });
    try {
      const svg = await view.toSVG();
      expect(svg).toContain(change.drivers[0].segment);
      expect(svg.includes("Lifecycle")).toBe(change === sample.initial);
      expect(svg.match(/aria-roledescription="bar"/g)).toHaveLength(change.drivers.length * (rates ? 2 : 1));
      expect(svg).toContain(rates ? "Earlier" : "Change (percentage points)");
    } finally {
      view.finalize();
    }
  }
});

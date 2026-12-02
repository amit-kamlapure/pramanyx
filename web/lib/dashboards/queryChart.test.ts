/**
 * A query card's chart (Arc AP-7): what the person set up is what is drawn — bars stacked, side by side or as shares, a
 * line never stacked, a scatter placed by two numbers — in the theme's colours in a fixed order, Other in its grey, and
 * labels only where they say something.
 */
import { describe, expect, it } from "vitest";

import type { QueryShaped } from "@/lib/api";
import { queryChartSpec, queryLookOf, seriesColours, xText } from "@/lib/dashboards/queryChart";

type Chart = Extract<QueryShaped, { as: "bar" | "line" | "area" | "scatter" }>;
const COLOURS = { palette: ["#c1", "#c2", "#c3"], other: "#grey" };
const DAYS = ["2026-10-08", "2026-10-09", "2026-10-10"];

function chart(as: Chart["as"], split = true, kind: Chart["x"]["kind"] = "date"): Chart {
  const series = split ? ["China", "United States", "Other"] : [""];
  return {
    as, x: { name: "day", kind, bucket: kind === "date" ? "day" : "" }, series, other: split, said: [],
    points: DAYS.flatMap((d, i) => series.map((s, j) => ({ x: kind === "text" ? ["Shipped", "Processing", "Returned"][i] : d, s, v: 10 * (i + 1) + j }))),
  };
}
const setup = (segments: "stacked" | "side_by_side" | "shares" = "stacked", labels = false) => ({ segments, labels, running: false });
type Layer = { mark: Record<string, unknown>; encoding: Record<string, Record<string, unknown>>; transform?: Record<string, unknown>[] };
const layers = (spec: Record<string, unknown>) => spec.layer as Layer[];

describe("a line's width (2026-11-19: \"increase the thickness of lines\")", () => {
  it("is 2 unless the chart says otherwise", () => {
    expect(layers(queryChartSpec(chart("line"), setup(), COLOURS))[0].mark.strokeWidth).toBe(2);
    expect(layers(queryChartSpec(chart("line"), setup(), COLOURS, undefined, undefined, { lineWidth: 4 }))[0].mark.strokeWidth).toBe(4);
  });
});

describe("a query card's chart", () => {
  it("stacks its bars, colours each series in order and Other in the theme's grey, and says each date by its bucket", () => {
    const spec = queryChartSpec(chart("bar"), setup(), COLOURS);
    const [bars] = layers(spec);
    expect(bars.mark.type).toBe("bar");
    expect(bars.encoding.y.stack).toBe("zero");
    expect(bars.encoding.color.scale).toEqual({ domain: ["China", "United States", "Other"], range: ["#c1", "#c2", "#grey"] });
    expect(bars.encoding.xOffset).toBeUndefined();
    expect((spec.data as { values: { x: string }[] }).values[0].x).toMatch(/Oct 8/);
  });

  it("stands its bars side by side, or shows shares on an axis of per cents", () => {
    const side = layers(queryChartSpec(chart("bar"), setup("side_by_side"), COLOURS))[0];
    expect(side.encoding.y.stack).toBeNull();
    expect(side.encoding.xOffset).toEqual({ field: "s", sort: ["China", "United States", "Other"] });
    const shares = layers(queryChartSpec(chart("bar"), setup("shares"), COLOURS))[0];
    expect(shares.encoding.y.stack).toBe("normalize");
    expect((shares.encoding.y.axis as { format: string }).format).toBe(".0%");
  });

  it("never stacks a line, lays areas over each other when asked, and places a scatter by two numbers", () => {
    expect(layers(queryChartSpec(chart("line"), setup(), COLOURS))[0].encoding.y.stack).toBeNull();
    const over = layers(queryChartSpec(chart("area"), setup("side_by_side"), COLOURS))[0];
    expect(over.encoding.y.stack).toBeNull();
    expect(over.mark.opacity).toBe(0.45);
    const dots = layers(queryChartSpec(chart("scatter", true, "number"), setup(), COLOURS))[0];
    expect(dots.mark.type).toBe("point");
    expect(dots.encoding.x.type).toBe("quantitative");
  });

  it("draws one series in the theme's own colour, with no legend to read", () => {
    const [bars] = layers(queryChartSpec(chart("bar", false), setup(), COLOURS));
    expect(bars.encoding.color).toBeUndefined();
    expect(bars.encoding.y.stack).toBeNull();
  });

  it("labels a stack by its total at the last date only, and each bar along categories", () => {
    const dated = layers(queryChartSpec(chart("bar"), setup("stacked", true), COLOURS));
    expect(dated).toHaveLength(2);
    expect(dated[1].transform?.[0]).toEqual({ filter: { field: "x", equal: xText(DAYS[2], "date", "day") } });
    expect(dated[1].transform?.[1]).toEqual({ aggregate: [{ op: "sum", field: "v", as: "total" }], groupby: ["x"] });
    const kinds = layers(queryChartSpec(chart("bar", true, "text"), setup("stacked", true), COLOURS));
    expect(kinds[1].transform).toEqual([{ aggregate: [{ op: "sum", field: "v", as: "total" }], groupby: ["x"] }]);
    // largest total first, written out as the places in order: a sort by "sum" is dropped where the bars and their labels
    // share the axis, and the bars fell back to the alphabet (2026-11-23)
    expect(kinds[0].encoding.x.sort).toEqual(["Returned", "Processing", "Shipped"]);
    expect(kinds[1].encoding.x.sort).toEqual(kinds[0].encoding.x.sort);
    expect(layers(queryChartSpec(chart("bar"), setup("shares", true), COLOURS))).toHaveLength(1);   // a share needs no number
  });

  it("labels side by side bars by the highest at the last date alone — never a number over its neighbours", () => {
    const side = layers(queryChartSpec(chart("bar"), setup("side_by_side", true), COLOURS));
    expect(side[1].transform).toEqual([{ filter: { field: "x", equal: xText(DAYS[2], "date", "day") } },
      { window: [{ op: "rank", as: "at" }], sort: [{ field: "v", order: "descending" }], groupby: ["x"] }, { filter: "datum.at === 1" }]);
    expect(side[1].encoding.xOffset).toEqual({ field: "s", sort: ["China", "United States", "Other"] });
    // a line ends each series' run with its own number
    expect(layers(queryChartSpec(chart("line"), setup("stacked", true), COLOURS))[1].transform).toEqual([
      { filter: { field: "x", equal: xText(DAYS[2], "date", "day") } }]);
  });

  it("says a day by its month and day — the year only where the chart spans two — lays its legend flat, and keeps numbers short", () => {
    const one = queryChartSpec(chart("bar"), setup("stacked", true), COLOURS);
    expect((one.data as { values: { x: string }[] }).values.map(v => v.x).slice(0, 1)).toEqual(["Oct 8"]);
    const span = chart("bar");
    span.points = [{ x: "2025-12-31", s: "China", v: 1 }, { x: "2026-01-01", s: "China", v: 2 }];
    expect((queryChartSpec(span, setup(), COLOURS).data as { values: { x: string }[] }).values[0].x).toMatch(/2025/);
    const [bars, label] = layers(one);
    expect((bars.encoding.color.legend as { direction: string }).direction).toBe("horizontal");
    expect((bars.encoding.y.axis as { format: string }).format).toBe(".2~f");
    expect(label.encoding.text.format).toBe(".2~f");
  });

  it("gives Other the grey wherever it sits, and the series their colours in order", () => {
    expect(seriesColours(["a", "Other", "b"], COLOURS)).toEqual(["#c1", "#grey", "#c2"]);
  });
});

describe("a chart drafted from a file", () => {
  it("says a statement's own whole months as months, and a real day as a day", () => {
    const dated = (xs: string[]) => ({ as: "bar", x: { name: "x", kind: "date", bucket: "" }, series: [""], other: false, said: [], points: xs.map((x, i) => ({ x, s: "", v: i })) }) as unknown as Chart;
    const stay = { segments: "stacked" as const, labels: false, running: false };
    const shown = (xs: string[]) => JSON.stringify(queryChartSpec(dated(xs), stay, COLOURS));
    expect(shown(["2016-09-01", "2016-10-01", "2017-01-01"])).toContain("Sep 2016");
    expect(shown(["2016-09-01", "2016-10-01", "2017-01-01"])).not.toMatch(/"1 Sept? 2016"/);
    expect(shown(["2016-09-01", "2016-09-02"])).not.toContain('"Sep 2016"');
  });

  it("keeps months a statement wrote as text in their own order, and still ranks real categories", () => {
    const along = (xs: string[]) => ({ as: "bar" as const, x: { name: "x", kind: "text" as const, bucket: null }, series: [""], other: false, said: [], tones: {}, format: "",
      points: xs.map((x, i) => ({ x, s: "", v: 10 - i })) });
    const sorted = (spec: Record<string, unknown>) =>
      Array.isArray((((spec.layer as Record<string, unknown>[])[0].encoding as Record<string, Record<string, unknown>>).x).sort);
    const stay = { segments: "stacked" as const, labels: false, running: false };
    expect(sorted(queryChartSpec(along(["2017-01", "2017-02", "2017-03"]) as unknown as Chart, stay, COLOURS))).toBe(false);
    expect(sorted(queryChartSpec(along(["2017-01-05", "2017-01-06"]) as unknown as Chart, stay, COLOURS))).toBe(false);
    expect(sorted(queryChartSpec(along(["2017", "2018"]) as unknown as Chart, stay, COLOURS))).toBe(false);
    expect(sorted(queryChartSpec(along(["SP", "RJ", "MG"]) as unknown as Chart, stay, COLOURS))).toBe(true);
    expect(sorted(queryChartSpec(along(["2017-01", "SP"]) as unknown as Chart, stay, COLOURS))).toBe(true);
  });

  const colours = { palette: ["#a1", "#a2", "#a3", "#a4", "#a5", "#a6"], other: "#grey" };
  const chart = (over: Record<string, unknown> = {}) => ({
    as: "bar" as const, x: { name: "channel", kind: "text" as const, bucket: "" }, series: ["Kept", "Came back", "Still open"],
    points: [{ x: "Search", s: "Kept", v: 10 }, { x: "Search", s: "Came back", v: 2 }, { x: "Search", s: "Still open", v: 5 }],
    other: false, said: [], tones: { "Came back": "adverse", "Still open": "open" }, ...over,
  }) as Extract<QueryShaped, { as: "bar" }>;
  const setup = { segments: "stacked" as const, labels: false, running: false };
  const first = (spec: Record<string, unknown>) => (spec.layer as { encoding: Record<string, { scale?: { range: string[] }; field?: string; axis?: { format?: string } }> }[])[0].encoding;

  it("wears what went wrong in the palette's red and what is not known yet in its grey, and skips no colour for the rest", () => {
    expect(first(queryChartSpec(chart(), setup, colours)).color.scale?.range).toEqual(["#a1", "#a6", "#grey"]);
    expect(seriesColours(["A", "B"], colours)).toEqual(["#a1", "#a2"]);
  });

  it("wears a lone series' tone on the mark, since it has no scale to carry it", () => {
    const lone = chart({ series: [""], tones: { Returned: "adverse" }, points: [{ x: "Jeans", s: "", v: 5 }] });
    const mark = (queryChartSpec(lone, setup, colours).layer as { mark: { color?: string } }[])[0].mark;
    expect(mark.color).toBe("#a6");
  });

  it("runs sideways when asked, the category down the side", () => {
    const on = first(queryChartSpec(chart(), { ...setup, across: true }, colours));
    expect(on.y.field).toBe("x");
    expect(on.x.field).toBe("v");
    expect(first(queryChartSpec(chart(), setup, colours)).x.field).toBe("x");
  });

  it("says a share as a percent and money with its symbol, and never 50m for 0.05", () => {
    const small = chart({ series: [""], tones: {}, points: [{ x: "Jeans", s: "", v: 0.05 }] });
    expect(first(queryChartSpec(chart({ series: [""], tones: {}, points: [{ x: "Jeans", s: "", v: 0.05 }], format: "percent" }), setup, colours)).y.axis?.format).toBe(".0%");
    expect(first(queryChartSpec(chart({ format: "money" }), setup, colours)).y.axis?.format).toBe("$.3~s");
    expect(first(queryChartSpec(small, setup, colours)).y.axis?.format).toBe(".2~f");
    const days = chart({ series: [""], tones: {}, points: [{ x: "Jan", s: "", v: 2.1 }] });
    expect(first(queryChartSpec(days, setup, colours)).y.axis?.format).toBe(".2~f");       // a tick of 0.5 is never "500m"
    expect(first(queryChartSpec(chart(), setup, colours)).y.axis?.format).toBe(".2~f");
    const large = chart({ series: [""], tones: {}, points: [{ x: "Jeans", s: "", v: 48000 }] });
    expect(first(queryChartSpec(large, setup, colours)).y.axis?.format).toBe(".3~s");
  });
});


describe("a query card's line: the hover rule (study R25)", () => {
  it("draws a ring and a dashed rule at the nearest place, the series pivoted into one row there", async () => {
    const { View, parse } = await import("vega");
    const vl = await import("vega-lite");
    const { clickedDatum } = await import("@/components/charts/selection");
    const { HOVER_MARK, hoverMetaOf } = await import("@/components/charts/vega/hoverTooltip");
    const spec = queryChartSpec(chart("line"), setup(), { palette: ["#3b82f6", "#22c55e", "#f59e0b"], other: "#888888" });
    expect(hoverMetaOf(spec)).toMatchObject({ x: "x", series: ["China", "United States", "Other"], label: null });
    const rule = layers(spec).find((l) => l.mark.type === "rule")!;
    expect(rule.mark.strokeDash).toEqual([3, 3]);
    const view = new View(parse(vl.compile({ ...spec, width: 300, height: 200 } as never).spec), { renderer: "none" });
    await view.runAsync();
    type Item = { datum?: Record<string, unknown>; items?: Item[]; isVoronoi?: boolean };
    const cells: Item[] = [];
    const walk = (n: Item) => { for (const it of n.items ?? []) { if (it.isVoronoi) cells.push(it); walk(it); } };
    walk((view.scenegraph() as unknown as { root: Item }).root);
    view.finalize();
    expect(cells).toHaveLength(3);
    const row = clickedDatum(cells[0]) as Record<string, unknown>;
    // the place as the query returned it, which is what a click reports to the dashboard
    expect(row.xr).toBe("2026-10-08");
    expect(row[HOVER_MARK]).toBe(true);
    expect([row.China, row["United States"], row.Other]).toEqual([10, 11, 12]);
  });

  it("leaves bars, areas and scatters as they were", () => {
    for (const kind of ["bar", "area", "scatter"] as const) {
      expect(queryChartSpec(chart(kind), setup(), COLOURS).usermeta).toBeUndefined();
    }
  });
});

describe("a query card's chart options (the study's R12)", () => {
  const six = (): Chart => ({ as: "bar", x: { name: "channel", kind: "text", bucket: "" }, series: [""], other: false, said: [],
    points: [["Search", 40], ["Email", 90], ["Display", 10], ["Affiliate", 55], ["Social", 25], ["Direct", 70]].map(([x, v]) => ({ x: x as string, s: "", v: v as number })) });
  const xs = (spec: Record<string, unknown>) => (spec.data as { values: { x: string }[] }).values.map(v => v.x);

  it("draws a line's shape and its markers, and leaves it as it was with none set", () => {
    const smooth = layers(queryChartSpec(chart("line"), setup(), COLOURS, null, undefined, { lineShape: "smooth", markers: true }))[0];
    expect(smooth.mark).toMatchObject({ type: "line", interpolate: "monotone", point: true });
    expect(layers(queryChartSpec(chart("area"), setup(), COLOURS, null, undefined, { lineShape: "step" }))[0].mark.interpolate).toBe("step-after");
    const plain = layers(queryChartSpec(chart("line"), setup(), COLOURS))[0].mark;
    expect(plain.interpolate).toBeUndefined();
    expect(plain.point).toBeUndefined();
  });

  it("holds the value axis to a range, and draws a log scale only where every value is above zero", () => {
    const y = (o: object, c = chart("line")) => layers(queryChartSpec(c, setup(), COLOURS, null, undefined, o))[0].encoding.y.scale;
    expect(y({ yMin: 5, yMax: 50, yLog: true })).toEqual({ domainMin: 5, domainMax: 50, type: "log", zero: false, clamp: true });
    const zero = chart("line");
    zero.points[0] = { ...zero.points[0], v: 0 };
    expect(y({ yLog: true }, zero)).toBeUndefined();
  });

  it("orders a bar's categories by name, shows only the largest, and says how many of how many", () => {
    const named = queryChartSpec(six(), setup(), COLOURS, null, undefined, { sort: "label" });
    expect(layers(named)[0].encoding.x.sort).toBe("ascending");
    const top = queryChartSpec(six(), setup(), COLOURS, null, undefined, { top: 3 });
    expect(xs(top).sort()).toEqual(["Affiliate", "Direct", "Email"]);
    expect((top.title as { text: string }).text).toBe("The 3 largest of 6");
    expect(queryChartSpec(six(), setup(), COLOURS, null, undefined, { top: 10 }).title).toBeUndefined();
  });

  it("keeps dates in their own order, whatever is asked", () => {
    const dated = chart("bar");
    const spec = queryChartSpec(dated, setup(), COLOURS, null, undefined, { top: 1, sort: "label" });
    expect(new Set(xs(spec)).size).toBe(3);
    expect(spec.title).toBeUndefined();
  });
});

describe("a query card's chart, dressed in the one editor (the user, 2026-11-19)", () => {
  it("reads its look off the card's chart settings, and none from settings that hold none", () => {
    expect(queryLookOf({ numberFormat: "$,.0f", xTitle: "Day", tooltipOff: true, legend: "none", refLines: [{ value: 5, label: "Goal", kind: "target" }] }))
      .toEqual({ format: "$,.0f", xTitle: "Day", tooltip: false, legend: "none", refLines: [{ value: 5, label: "Goal" }] });
    expect(queryLookOf({ yLog: true })).toBeNull();
    expect(queryLookOf(null)).toBeNull();
  });

  it("writes its values in the chosen format and titles its axes", () => {
    const [bars] = layers(queryChartSpec(chart("bar"), setup("stacked", true), COLOURS, null, undefined, null,
      { format: "$,.0f", xTitle: "Day", yTitle: "Sales" }));
    expect((bars.encoding.y.axis as Record<string, unknown>).format).toBe("$,.0f");
    expect((bars.encoding.y.axis as Record<string, unknown>).title).toBe("Sales");
    expect((bars.encoding.x.axis as Record<string, unknown>).title).toBe("Day");
    const labels = layers(queryChartSpec(chart("bar"), setup("stacked", true), COLOURS, null, undefined, null, { format: "$,.0f" }))[1];
    expect(labels.encoding.text.format).toBe("$,.0f");
  });

  it("draws no tooltip and no hover rule when the tooltip is off, and leaves the legend out when it is hidden", () => {
    const off = queryChartSpec(chart("line"), setup(), COLOURS, null, undefined, null, { tooltip: false, legend: "none" });
    const [line] = layers(off);
    expect(line.encoding.tooltip).toBeUndefined();
    expect(off.usermeta).toBeUndefined();
    expect(line.encoding.color.legend).toBeNull();
    const [bars] = layers(queryChartSpec(chart("bar"), setup(), COLOURS, null, undefined, null, { tooltip: false, legend: "bottom" }));
    expect(bars.mark.tooltip).toBe(false);
    expect((bars.encoding.color.legend as Record<string, unknown>).orient).toBe("bottom");
  });

  it("writes its dates the way the person chose, months a statement wrote as text included, and leaves categories alone", () => {
    const xs = (spec: Record<string, unknown>) => (spec.data as { values: { x: string }[] }).values.map(v => v.x);
    expect(queryLookOf({ dateFormat: "YYYY-MM" })).toEqual({ dateFormat: "YYYY-MM" });
    const dated = queryChartSpec(chart("line", false), setup(), COLOURS, null, undefined, null, { dateFormat: "YYYY-MM" });
    expect(new Set(xs(dated))).toEqual(new Set(["2026-10"]));
    const text = { as: "bar", x: { name: "m", kind: "text", bucket: null }, series: [""], other: false, said: [],
      points: ["2026-09-01", "2026-10-01"].map((x, i) => ({ x, s: "", v: i })) } as unknown as Chart;
    expect(xs(queryChartSpec(text, setup(), COLOURS, null, undefined, null, { dateFormat: "MMM YYYY" }))).toEqual(["Sep 2026", "Oct 2026"]);
    const words = queryChartSpec(chart("bar", false, "text"), setup(), COLOURS, null, undefined, null, { dateFormat: "YYYY-MM" });
    expect(xs(words)).toEqual(["Shipped", "Processing", "Returned"]);
  });

  it("draws a reference line across the value axis with its label", () => {
    const spec = queryChartSpec(chart("bar", false), setup(), COLOURS, null, undefined, null, { refLines: [{ value: 25, label: "Goal" }] });
    const rule = layers(spec).find(l => l.mark.type === "rule");
    const text = layers(spec).find(l => l.mark.type === "text" && (l as unknown as { data?: { values: { label?: string }[] } }).data?.values[0]?.label === "Goal");
    expect(rule?.encoding.y).toEqual({ field: "v", type: "quantitative" });
    expect(text).toBeDefined();
  });
});

describe("a query card's grid, drawn by an answer's chart (2026-12-02: a cohort heatmap coloured by its steps)", () => {
  it("names the grid's own measure, keeping one the person chose that the grid holds", async () => {
    const { gridConfig } = await import("@/lib/dashboards/queryChart");
    const grid = { columns: ["cohort", "period_index", "share"] };
    expect(gridConfig(grid, { type: "heatmap" }).metric).toBe("share");
    expect(gridConfig(grid, { type: "heatmap", metric: "period_index" }).metric).toBe("period_index");
    expect(gridConfig(grid, { type: "heatmap", metric: "gone" }).metric).toBe("share");
    expect(gridConfig(grid, null)).toEqual({ metric: "share" });
  });
});

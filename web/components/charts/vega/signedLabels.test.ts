import { expect, it } from "vitest";
import { compile, type TopLevelSpec } from "vega-lite";
import { View, parse } from "vega";
import { resolveVegaSpec, type ResolveSpecArgs } from "./resolveSpec";
import { buildVegaConfig, printVegaTokens } from "./config";

type Item = {
  items?: Item[];
  mark?: { marktype: string; role: string };
  datum?: Record<string, unknown>;
  text?: string;
  description?: string;
  tooltip?: Record<string, string>;
  bounds: { x1: number; x2: number; y1: number; y2: number };
  align?: string;
  dx?: number;
  dy?: number;
};

async function painted(args: ResolveSpecArgs, width = 480) {
  const result = resolveVegaSpec({ chartType: "bar", showLabels: true, ...args })!;
  const { spec } = compile({ ...result.spec, width, height: 300 } as TopLevelSpec,
    { config: buildVegaConfig(printVegaTokens()) });
  const view = new View(parse(spec), { renderer: "none" });
  try {
    await view.runAsync();
    const labels: Item[] = [];
    const bars: Item[] = [];
    function walk(item: Item) {
      if (item.mark?.role === "mark") {
        if (item.mark.marktype === "text") labels.push(item);
        if (item.mark.marktype === "rect") bars.push(item);
      }
      item.items?.forEach(walk);
    }
    walk((view.scenegraph() as unknown as { root: Item }).root);
    return { labels, bars, width: view.signal("width"), height: view.signal("height") };
  } finally {
    view.finalize();
  }
}

it.each(["horizontal", "vertical"] as const)("places signed labels outside %s bars", async (orient) => {
  const { labels } = await painted({
    columns: ["team", "delta"], rows: [["Blue", -43], ["Gold", 36], ["Silver", 0]], orient,
  });
  expect(labels).toHaveLength(3);
  for (const label of labels) {
    const negative = Number(label.datum!.delta) < 0;
    if (orient === "horizontal") {
      expect(label.align).toBe(negative ? "right" : "left");
      expect(label.dx).toBe(negative ? -5 : 5);
    } else {
      expect(label.dy).toBe(negative ? 8 : -8);
    }
  }
});

it.each([true, false])("reserves room for axis descenders with labels %s", (showLabels) => {
  const { spec } = resolveVegaSpec({ chartType: "bar", showLabels,
    columns: ["category", "earnings"], rows: [["A", 10], ["B", 20]] })!;
  const compiled = compile({ ...spec, width: 380, height: 180 } as TopLevelSpec,
    { config: buildVegaConfig(printVegaTokens()) }).spec;
  expect(compiled.padding).toMatchObject({ bottom: 4, left: 3 });
});

const money = { columns: ["team", "delta"], columnUnits: { delta: "currency:GBP" } };
it.each(["horizontal", "vertical"] as const)("keeps both ends inside a lopsided %s plot", async (orient) => {
  for (const sign of [1, -1]) {
    const { labels, width, height } = await painted({
      ...money, orient, rows: [["Eastern", sign * 876513.21], ["Central", -sign * 972.13]],
    }, 380);
    expect(labels).toHaveLength(2);
    for (const { bounds } of labels) {
      expect(bounds.x1).toBeGreaterThanOrEqual(0);
      expect(bounds.x2).toBeLessThanOrEqual(width);
      expect(bounds.y1).toBeGreaterThanOrEqual(0);
      expect(bounds.y2).toBeLessThanOrEqual(height);
    }
  }
});

it("uses the table's money precision and sign, with full amounts on hover", async () => {
  const { labels, bars } = await painted({
    ...money, rows: [["East", -2.675], ["West", 38.5], ["South", 15230.06]],
  });
  expect(labels.map(l => l.text)).toEqual(["£15.2K", "£38.50", "-£2.68"]);
  expect(bars.map(b => b.datum!.delta)).toEqual([15230.06, 38.5, -2.675]);
  expect(bars.map(b => b.tooltip)).toEqual([
    { Team: "South", Delta: "£15,230.06" }, { Team: "West", Delta: "£38.50" }, { Team: "East", Delta: "-£2.68" },
  ]);
  expect(bars[2].description).toBe("Team: East; Delta: -£2.68");
});

it("keeps source fields intact when their names coincide with a label field", async () => {
  const { labels, bars } = await painted({
    columns: ["__money", "__valueLabel"], rows: [["Net", "-12000.3"], ["Gross", "75"]],
    columnUnits: { __valueLabel: "currency:CAD" }, xTitle: "Kind", yTitle: "Balance",
  });
  expect(labels.map(l => l.text)).toEqual(["C$75.00", "-C$12.0K"]);
  expect(bars[1].tooltip).toEqual({ Kind: "Net", Balance: "-C$12,000.30" });
  expect(labels[1].datum).toMatchObject({ __money: "Net", __valueLabel: "-12000.3" });
});

it("shows full amounts with labels off and identical axis titles", async () => {
  const { bars, labels } = await painted({ ...money, rows: [["A", 1.01], ["B", -0.005]],
    xTitle: "Pay", yTitle: "Pay", showLabels: false });
  expect(labels).toHaveLength(0);
  expect(bars[1].tooltip).toEqual({ Pay: "B", "Pay (£)": "-£0.01" });
});

it("respects a reader's format and numeric bounds", async () => {
  const options = { yMin: -100, yMax: 100 };
  const args = { ...money, rows: [["West", -46.2], ["East", 52.5]], options, format: ".3f" };
  const { labels } = await painted(args);
  expect(labels[0].text).toBe("£52.500");
  const { spec } = resolveVegaSpec({ ...args, chartType: "bar", showLabels: true })!;
  expect(spec.encoding).toMatchObject({ x: { scale: { domainMin: -100, domainMax: 100 } } });
  expect(spec.encoding).not.toHaveProperty("x.scale.padding");
});

it("keeps nonzero amounts below half a cent while rounding half cents as the table does", async () => {
  const { labels, bars } = await painted({ ...money,
    rows: [["A", -0.0027], ["B", 0.0035], ["C", 0.005], ["D", -0.005], ["E", 1.2e-10]] });
  const display = ["£0.01", "£0.0035", "£1.2e-10", "-£0.0027", "-£0.01"];
  expect(labels.map(l => l.text)).toEqual(display);
  expect(bars.map(b => b.tooltip!.Delta)).toEqual(display);
  bars.forEach((bar, i) => expect(bar.description).toContain(display[i]));
});

const months = ["2025-02-01", "2025-03-01", "2025-04-01"];
const times = { columns: ["month", "net_cost"], columnUnits: { net_cost: "currency:EUR" },
  rows: months.map((m, i) => [m, 100 + i]) };
it("keeps monetary hover and accessible month labels on the UTC axis, including a date override", async () => {
  const { bars } = await painted(times);
  expect(bars.map(b => b.tooltip!.Month)).toEqual(["Feb 2025", "Mar 2025", "Apr 2025"]);
  expect(bars[0].description).toContain("Feb 2025");
  const edited = await painted({ ...times, dateFormat: "YYYY-MM" });
  expect(edited.bars.map(b => b.tooltip!.Month)).toEqual(["2025-02", "2025-03", "2025-04"]);
});

const rates = { columns: ["month", "pass_rate_pct"], columnUnits: { pass_rate_pct: "percent" },
  rows: months.map((m, i) => [m, ["82.46", "82.58", "80"][i]]) };
it("uses the reported hundredths on percentage bars, hovers and accessible labels", async () => {
  const { bars, labels } = await painted(rates);
  expect(labels.map(l => l.text)).toEqual(["82.46%", "82.58%", "80%"]);
  expect(Object.values(bars[0].tooltip!)).toEqual(["Feb 2025", "82.46%"]);
  expect(bars[0].description).toContain("Pass Rate (%): 82.46%");
  const edited = await painted({ ...rates, format: ".0%", yTitle: "Performance" });
  expect(edited.labels.map(l => l.text)).toEqual(["82%", "83%", "80%"]);
  expect(edited.bars[0].description).toContain("Performance: 82%");
});

it.each([-1, 1])("keeps one-sided labels inside narrow horizontal plots (%i)", async (sign) => {
  const rows = [["Rail", 999.99], ["Shipping", 280.82], ["Other", 2.7], ["Consolidated", 734],
    ["Last mile", 90], ["Distribution", 50], ["Outbound", 65]].map(([key, n]) => [key, sign * Number(n)]);
  const { labels, width } = await painted({ ...money, rows }, 320);
  expect(labels).toHaveLength(rows.length);
  for (const { bounds } of labels) {
    expect(bounds.x1).toBeGreaterThanOrEqual(0);
    expect(bounds.x2).toBeLessThanOrEqual(width);
  }
});

it("keeps zero inside an otherwise negative plot", async () => {
  const { labels, width } = await painted({ ...money, rows: [["North", -23], ["South", 0]] });
  expect(labels[0].text).toBe("£0.00");
  expect(labels[0].bounds.x2).toBeLessThanOrEqual(width);
});

it("respects small percentages in points and matches export precision on whole rates", async () => {
  const { labels } = await painted({ columns: ["team", "share"], columnUnits: { share: "percent-points" },
    rows: [["A", 0.123], ["B", 0.127], ["C", 0]] });
  expect(labels.map(l => l.text)).toEqual(["0.127%", "0.123%", "0%"]);
  const whole = await painted({ columns: ["team", "share"], columnUnits: { share: "ratio" },
    rows: [["A", 0.83], ["B", 0.48]] });
  expect(whole.labels.map(l => l.text)).toEqual(["83.0%", "48.0%"]);
});

it("preserves close rates when the source provides more than two decimal places", async () => {
  const { bars, labels } = await painted({
    columns: ["start_month", "success_rate_pct"], columnUnits: { success_rate_pct: "percent" },
    rows: months.map((m, i) => [m, [68.4372, 68.5609, 51.3851][i]]),
  });
  expect(labels.map(l => l.text)).toEqual(["68.44%", "68.56%", "51.39%"]);
  expect(bars[0].tooltip!["Start Month"]).toEqual("Feb 2025");
});

it("adds precision to inferred rates only when tenths hide a difference", async () => {
  const grid = { columns: ["team", "attempts", "passes", "pass_rate"] };
  const { labels } = await painted({ ...grid, rows: [["A", 10000, 1223, 0.1223], ["B", 10000, 1221, 0.1221], ["C", 5000, 450, 0.09]] });
  expect(labels.map(l => l.text)).toEqual(["12.23%", "12.21%", "9%"]);
});

it("identifies point differences on hover without rescaling them", async () => {
  const { bars } = await painted({ columns: ["test_group", "success_gap_pp"],
    columnUnits: { success_gap_pp: "pp" }, rows: [["North", -0.23], ["West", 0]] });
  const loss = bars.find(b => b.tooltip?.["Test Group"] === "North");
  expect(String(loss?.tooltip?.["Success Gap (pp)"]).replace("−", "-")).toBe("-0.23");
});

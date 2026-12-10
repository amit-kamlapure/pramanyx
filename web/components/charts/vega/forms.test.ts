/**
 * forms.test.ts — every form beyond the everyday six compiles, parses, runs and PAINTS.
 *
 * The assertions are the ones this branch learned the hard way: parsing is not drawing,
 * counting marks is not painting, and "a fill that looks like a colour" is not a token.
 */

import { afterAll, beforeAll, describe, expect, it } from "vitest";
import * as vl from "vega-lite";
import { View, parse } from "vega";
import { resolveVegaSpec } from "@/components/charts/vega/resolveSpec";
import { buildVegaConfig, printVegaTokens } from "@/components/charts/vega/config";

const TOKENS = printVegaTokens();
const config = buildVegaConfig(TOKENS);
/** Every colour the theme defines. A boxplot's whiskers are data marks that legitimately
 *  wear the muted text token, so "from the token set" has to mean the whole set. */
const ALLOWED = [
  ...TOKENS.palette, TOKENS.sign.pos, TOKENS.sign.neg, TOKENS.deemph,
  TOKENS.grid, TOKENS.surface, TOKENS.axis, TOKENS.tick, TOKENS.t1, TOKENS.t3,
].map((c) => c.toLowerCase());

const months = (n: number) => Array.from({ length: n }, (_, i) => `2024-${String((i % 12) + 1).padStart(2, "0")}-01`);

const CASES: Record<string, { columns: string[]; rows: unknown[][] }> = {
  scatter: { columns: ["revenue", "profit"], rows: [[9e5, 1.8e5], [1.1e6, 2.2e5], [1.3e6, 2.6e5], [7e5, 1.1e5]] },
  heatmap: { columns: ["day", "hour", "orders"],
             rows: [["Mon", "09", 12], ["Mon", "10", 18], ["Tue", "09", 7], ["Tue", "10", 22]] },
  histogram: { columns: ["order_value"], rows: [[12], [18], [25], [31], [44], [52], [63], [21], [29]].map((r) => r) },
  boxplot: { columns: ["region", "revenue"],
             rows: [["North", 10], ["North", 14], ["North", 22], ["South", 8], ["South", 19], ["South", 31]] },
  "stacked-bar": { columns: ["month", "region", "revenue"],
                   rows: months(4).flatMap((m) => ["North", "South"].map((r, i) => [m, r, 100 + i * 40])) },
  "grouped-bar": { columns: ["month", "region", "revenue"],
                   rows: months(4).flatMap((m) => ["North", "South"].map((r, i) => [m, r, 100 + i * 40])) },
  "small-multiples": { columns: ["region", "month", "revenue"],
                       rows: ["North", "South", "East"].flatMap((r) => months(5).map((m, i) => [r, m, 100 + i * 20])) },
  "delta-bar": { columns: ["region", "delta"], rows: [["North", 120], ["South", -90], ["East", 45], ["West", -12]] },
  waterfall: { columns: ["step", "amount"], rows: [["Open", 100], ["Won", 40], ["Lost", -25], ["Close", 15]] },
  pareto: { columns: ["category", "gmv"], rows: [["A", 500], ["B", 300], ["C", 120], ["D", 80]] },
  "line-forecast": { columns: ["month", "revenue", "lower", "upper"],
                     rows: months(6).map((m, i) => [m, 100 + i * 10, 90 + i * 10, 115 + i * 10]) },
  // Six cities, not two. The resolver refuses a grid too small to carry an honest chart
  // (`isUngraphableGrid`, and `rows.length < 2` in inference) — a rule that has nothing to
  // do with maps: `scatter` nulls on this same two-row grid too. This case was the only
  // one seeded under that floor, so all three point-map assertions failed against a chart
  // engine that was working correctly.
  "point-map": { columns: ["city", "lat", "lon", "orders"],
                 rows: [["Zurich", 47.37, 8.54, 120], ["Berlin", 52.52, 13.40, 300],
                        ["Madrid", 40.42, -3.70, 210], ["Oslo", 59.91, 10.75, 90],
                        ["Dublin", 53.35, -6.26, 140], ["Athens", 37.98, 23.73, 60]] },
  // ── the storytelling kinds (the board study, 2026-11-16) ──
  lollipop: { columns: ["channel", "revenue"], rows: [["Search", 1.4e6], ["Organic", 3e5], ["Email", 1.1e5], ["Display", 7e4]] },
  leaderboard: { columns: ["channel", "revenue", "previous_revenue"],
                 rows: [["Search", 1.4e6, 1.2e6], ["Organic", 3e5, 3.3e5], ["Email", 1.1e5, 9e4], ["Display", 7e4, 7e4]] },
  dumbbell: { columns: ["category", "revenue_2024", "revenue_2025"],
              rows: [["Jeans", 110, 154], ["Outerwear", 120, 162], ["Sweaters", 95, 111], ["Socks", 40, 35]] },
  slope: { columns: ["category", "year", "revenue"],
           rows: ["Jeans", "Outerwear", "Socks"].flatMap((c, i) => [[c, "2024", 100 + i * 10], [c, "2025", 140 - i * 20]]) },
  bullet: { columns: ["team", "bookings", "target"], rows: [["North", 82, 100], ["South", 104, 95], ["East", 61, 80]] },
  cohort: { columns: ["cohort_month", "month_number", "retention"],
            rows: months(4).flatMap((m, ci) => [0, 1, 2, 3].filter((k) => k < 4 - ci).map((k) => [m, k, 1 - k * 0.22])) },
  interval: { columns: ["region", "estimate", "lower", "upper"],
              rows: [["North", 120, 100, 140], ["South", 90, 70, 115], ["East", 60, 52, 66], ["West", 75, 60, 92]] },
};

async function render(type: string) {
  const c = CASES[type];
  const out = resolveVegaSpec({ columns: c.columns, rows: c.rows, chartType: type });
  expect(out, `${type} produced no spec`).not.toBeNull();
  const compiled = vl.compile({ ...out!.spec, width: 500, height: out!.defaultH } as Parameters<typeof vl.compile>[0], { config }).spec;
  const view = new View(parse(compiled), { renderer: "none" });
  await view.runAsync();
  return { out: out!, view };
}

/**
 * DATA marks only. The first version walked the whole scenegraph and picked up axis labels,
 * whose fill is the tick token — so a scatter "failed" for painting #5F7281, which is the
 * axis colour doing its job. Chrome wears chrome tokens; only the marks carrying data are
 * held to the palette.
 */
type SceneNode = { marktype?: string; role?: string; fill?: unknown; items?: SceneNode[] };
const DATA_MARKS = new Set(["rect", "symbol", "arc", "path", "area", "line", "rule"]);

function paintedMarks(view: View): SceneNode[] {
  const scene = view.scenegraph() as unknown as { root?: { items?: SceneNode[] } };
  const out: SceneNode[] = [];
  const walk = (nodes: SceneNode[] | undefined, insideChrome: boolean) => {
    for (const n of nodes ?? []) {
      const chrome = insideChrome || n.role === "axis" || n.role === "legend" || n.role === "title";
      if (!chrome && n.marktype && DATA_MARKS.has(n.marktype)) out.push(...(n.items ?? []));
      walk(n.items, chrome);
    }
  };
  walk(scene.root?.items, false);
  return out;
}

const TYPES = Object.keys(CASES);

describe("forms beyond the everyday six", () => {
  it.each(TYPES)("%s compiles, parses and runs", async (type) => {
    const { out } = await render(type);
    expect(out.tier).toBe(1);
  });

  it.each(TYPES)("%s emits pure JSON with no colour baked in", (type) => {
    const c = CASES[type];
    const out = resolveVegaSpec({ columns: c.columns, rows: c.rows, chartType: type })!;
    expect(JSON.stringify(out.spec)).not.toMatch(/#[0-9a-f]{3,8}\b/i);
    expect(JSON.parse(JSON.stringify(out.spec))).toEqual(out.spec);
  });

  /**
   * A ramp does not paint tokens: it INTERPOLATES between the two ends of the config's
   * `heatmap` range, so every cell is a colour that appears nowhere in the palette and Vega
   * emits it as rgb() rather than hex. Those forms are held to "a real colour from a scale",
   * and the categorical ones to palette membership, which is the stricter claim and the one
   * that catches a library default.
   */
  // a cohort grid is the heatmap's own ramp, read along an order (the board study, 2026-11-16)
  // a point map coloured by a rate beside its size is ramped as a choropleth is (2026-12-03)
  const RAMPED = new Set(["heatmap", "choropleth", "cohort", "point-map"]);

  it.each(TYPES)("%s paints only from the token set", async (type) => {
    const { view } = await render(type);
    // A line carries STROKE, not fill — reading only `fill` reported "painted nothing" for
    // the forms drawn with lines, which were painting perfectly well.
    const colours = paintedMarks(view)
      .flatMap((m) => [m.fill, (m as { stroke?: unknown }).stroke])
      .filter((f): f is string => typeof f === "string" && /^(#|rgb)/i.test(f));
    expect(colours.length, `${type} painted nothing`).toBeGreaterThan(0);
    if (RAMPED.has(type)) return;
    for (const f of colours) {
      expect(ALLOWED, `${type} painted ${f}, which is not a token`).toContain(f.toLowerCase());
    }
    view.finalize();
  });

  it("refuses a form the data cannot carry, rather than approximating", () => {
    // A scatter needs two measures; a point map needs coordinates.
    expect(resolveVegaSpec({ columns: ["region", "revenue"], rows: [["N", 1]], chartType: "scatter" })).toBeNull();
    expect(resolveVegaSpec({ columns: ["city", "orders"], rows: [["Z", 1]], chartType: "point-map" })).toBeNull();
  });

  it("gives the Pareto ONE axis, both measures as a share", () => {
    const c = CASES.pareto;
    const out = resolveVegaSpec({ columns: c.columns, rows: c.rows, chartType: "pareto" })!;
    const spec = out.spec as { layer: { encoding: { y: { field: string } } }[] };
    // Bars and the cumulative line are both shares, so there is no second scale to resolve
    // — the dual axis §6 bans cannot creep back in through this form.
    expect(spec.layer.map((l) => l.encoding.y.field)).toEqual(["__share", "__cum"]);
    expect(JSON.stringify(out.spec)).not.toContain("independent");
  });
});

describe("the exhibit grammar reaches the Vega path", () => {
  const ranking = { columns: ["region", "revenue"], rows: [["North", 120], ["South", 90], ["East", 45]] };

  it("colours by SIGN through the diverging range, naming no colour", () => {
    const out = resolveVegaSpec({ ...ranking, chartType: "bar",
      exhibit: { color: { mode: "sign" } } })!;
    const enc = (out.spec as { encoding: { color?: { scale?: { type?: string; range?: string } } } }).encoding;
    expect(enc.color?.scale?.type).toBe("threshold");
    expect(enc.color?.scale?.range).toBe("diverging");
    expect(JSON.stringify(out.spec)).not.toMatch(/#[0-9a-f]{3,8}\b/i);
  });

  it("ramps SEVERITY through the single-hue range", () => {
    const out = resolveVegaSpec({ ...ranking, chartType: "bar",
      exhibit: { color: { mode: "severity" } } })!;
    const enc = (out.spec as { encoding: { color?: { scale?: { range?: string } } } }).encoding;
    expect(enc.color?.scale?.range).toBe("heatmap");
  });

  it("labels a rate's SEVERITY legend as the axis is labelled, in percent (2026-12-10: '0.09 0.10 0.11')", () => {
    const rates = { columns: ["category", "return_rate"], rows: [["Clothing Sets", 0.116], ["Jeans", 0.094], ["Skirts", 0.091]] };
    const legendOf = (columnUnits?: Record<string, string>) => {
      const out = resolveVegaSpec({ ...rates, chartType: "bar", columnUnits, exhibit: { color: { mode: "severity" } } })!;
      return (out.spec as { encoding: { color?: { legend?: Record<string, unknown> } } }).encoding.color?.legend;
    };
    expect(legendOf({ return_rate: "ratio" })?.format).toBe(".1%");
    const scaled = resolveVegaSpec({ columns: ["category", "return_pct"], rows: [["A", 11.6], ["B", 9.4]], chartType: "bar",
      columnUnits: { return_pct: "percent" }, exhibit: { color: { mode: "severity" } } })!;
    expect(JSON.stringify((scaled.spec as { encoding: { color?: unknown } }).encoding.color)).toContain("datum.value / 100");
    expect(legendOf()?.format).toBeUndefined();                                  // no unit said: a plain legend, as before
  });

  it("draws reference lines as their own layer", () => {
    const out = resolveVegaSpec({ ...ranking, chartType: "bar",
      exhibit: { ref_lines: [{ value: 100, label: "peer median" }] } })!;
    const spec = out.spec as { layer?: unknown[] };
    expect(Array.isArray(spec.layer), "a ref line forces the layered form").toBe(true);
    expect(JSON.stringify(spec)).toContain("peer median");
  });

  it("emphasises the question's subjects and washes the rest", () => {
    const out = resolveVegaSpec({ ...ranking, chartType: "bar",
      exhibit: { emphasis: ["North"] } })!;
    const enc = (out.spec as { encoding: { opacity?: { condition?: { test?: string }; value?: number } } }).encoding;
    expect(enc.opacity?.condition?.test).toContain("North");
    expect(enc.opacity?.value).toBeLessThan(1);
  });

  it("survives a malformed exhibit rather than losing the chart", () => {
    const out = resolveVegaSpec({ ...ranking, chartType: "bar",
      exhibit: { color: { mode: "nonsense" }, ref_lines: [{ value: "NaN" }] } as never });
    expect(out, "a bad exhibit must cost its semantics, never the chart").not.toBeNull();
  });
});

describe("a number under a thousand is rounded on the chart", () => {
  // Q3's monthly change, April 2026: +787.42 drew its bar labelled "€787.420043826" (theLook, 2026-10-02).
  it("as the app writes it, labels and axis alike", async () => {
    const columns = ["month", "monthly_revenue", "revenue_change"];
    const rows = [["2026-03-01", "78272.25", "9624.249968409538"], ["2026-04-01", "79059.67", "787.4200438261032"],
                  ["2026-05-01", "86425.50", "7365.830116987228"], ["2026-06-01", "92802.42", "0.0019"]];
    const out = resolveVegaSpec({ columns, rows, chartType: "auto", showLabels: true })!;
    const compiled = vl.compile({ ...out.spec, width: 500, height: out.defaultH } as Parameters<typeof vl.compile>[0],
                                { config }).spec;
    const view = new View(parse(compiled), { renderer: "none" });
    await view.runAsync();
    const texts: string[] = [];
    const walk = (nodes: { marktype?: string; items?: unknown[]; text?: unknown }[] | undefined) => {
      for (const n of nodes ?? []) {
        if (typeof n.text === "string") texts.push(n.text);
        walk(n.items as typeof nodes);
      }
    };
    walk((view.scenegraph() as unknown as { root?: { items?: [] } }).root?.items);
    expect(texts).toEqual(expect.arrayContaining(["787.4", "9.6K", "7.4K", "0.0019"]));
    expect(texts.filter((t) => /\d\.\d{5,}/.test(t))).toEqual([]);      // no raw float anywhere on the chart
  });
});

/** The text a chart SHOWS: labels Vega hid for overlapping (opacity 0) are not read. */
async function shownText(columns: string[], rows: unknown[][], width = 500): Promise<string[]> {
  const out = resolveVegaSpec({ columns, rows, chartType: "auto", showLabels: true })!;
  const compiled = vl.compile({ ...out.spec, width, height: out.defaultH } as Parameters<typeof vl.compile>[0],
                              { config }).spec;
  const view = new View(parse(compiled), { renderer: "none" });
  await view.runAsync();
  const texts: string[] = [];
  const walk = (nodes: { items?: unknown[]; text?: unknown; opacity?: number }[] | undefined) => {
    for (const n of nodes ?? []) {
      // a label of two lines (a month over its year) is one label, read as one
      if (n.opacity !== 0 && (typeof n.text === "string" || Array.isArray(n.text))) {
        texts.push(Array.isArray(n.text) ? n.text.join(" ") : n.text);
      }
      walk(n.items as typeof nodes);
    }
  };
  walk((view.scenegraph() as unknown as { root?: { items?: [] } }).root?.items);
  return texts;
}

const MONTHS = ["2025-08-01", "2025-09-01", "2025-10-01", "2025-11-01", "2025-12-01", "2026-01-01", "2026-02-01",
                "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01", "2026-07-01", "2026-08-01"];
const REVENUE = [55965.77, 50543.93, 58007.77, 64251.7, 59989.8, 67298.94, 68648, 78272.25, 79059.67, 86425.5,
                 92802.42, 109975.57, 117163.37];
const SHORT = ["Aug 2025", "Sep", "Oct", "Nov", "Dec", "Jan 2026", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug"];

describe("a month axis labels every month", () => {
  // theLook Q3 (2026-10-03): thirteen "%b %Y" labels ran together and three were dropped. The viewer
  // was in Zurich, where a local axis put August's tick before August's first point — pinned here, so
  // the test means the same on a runner that keeps UTC.
  let tz: string | undefined;
  beforeAll(() => { tz = process.env.TZ; process.env.TZ = "Europe/Zurich"; });
  afterAll(() => { if (tz === undefined) delete process.env.TZ; else process.env.TZ = tz; });

  it("on a trend: the year on the first month and on January", async () => {
    const texts = await shownText(["month", "monthly_revenue"], MONTHS.map((m, i) => [m, String(REVENUE[i])]));
    expect(texts).toEqual(expect.arrayContaining(SHORT));
  });

  it("on a change chart too, spelled as the trend spells it", async () => {
    const rows = MONTHS.map((m, i) => [m, String(REVENUE[i]), i ? String(REVENUE[i - 1]) : "NULL",
                                       i ? String(REVENUE[i] - REVENUE[i - 1]) : "NULL"]);
    const texts = await shownText(["month", "monthly_revenue", "prev_month_revenue", "revenue_change"], rows);
    expect(texts).toEqual(expect.arrayContaining(["Sep 2025", ...SHORT.slice(2)]));
    expect(texts.filter((t) => /Sept/.test(t))).toEqual([]);
  });
});

/** Q2's ranking (2026-10-03): its last value tick, "250.0K", centred ~14px short of the end, ran past the chart's
 *  edge and was cut. Every value label stays inside the plot, at any width. */
describe("a value axis keeps its end labels inside the chart", () => {
  const Q2 = [["Outerwear & Coats", "229793.89", "150.78"], ["Jeans", "213177.98", "102.64"], ["Sweaters", "139504.09", "76.90"],
    ["Swim", "117253.80", "60.28"], ["Fashion Hoodies & Sweatshirts", "115836.57", "56.40"], ["Suits & Sport Coats", "104985.21", "123.22"],
    ["Sleep & Lounge", "98155.39", "50.91"], ["Tops & Tees", "88963.76", "43.93"], ["Shorts", "83797.55", "46.74"], ["Dresses", "80372.45", "88.03"]];

  it.each([500, 725])("on a ranking %ipx wide", async (width) => {
    const out = resolveVegaSpec({ columns: ["category", "total_revenue", "average_order_value"], rows: Q2,
                                  chartType: "auto", showLabels: true })!;
    const compiled = vl.compile({ ...out.spec, width, height: out.defaultH } as Parameters<typeof vl.compile>[0],
                                { config }).spec;
    const view = new View(parse(compiled), { renderer: "none" });
    await view.runAsync();
    const ends: number[] = [];
    const walk = (nodes: { items?: unknown[]; text?: unknown; role?: string; bounds?: { x2: number } }[] | undefined,
                  role = "") => {
      for (const n of nodes ?? []) {
        const r = n.role || role;
        if (r === "axis-label" && typeof n.text === "string" && /K$/.test(n.text)) ends.push(n.bounds!.x2);
        walk(n.items as typeof nodes, r);
      }
    };
    walk((view.scenegraph() as unknown as { root?: { items?: [] } }).root?.items);
    expect(ends.length).toBeGreaterThan(3);
    expect(Math.max(...ends)).toBeLessThanOrEqual(view.width());
  });
});

// 2026-11-17 — a shaded map fills the shapes the install ships, read by `geo/places.ts`, the coworker's matcher too.
describe("the choropleth fills the shapes its places name", () => {
  type Geo = { data: { url: string }; projection: { type: string };
               transform: { from: { key: string; data: { values: Record<string, unknown>[] } } }[] };

  it("reads theLook's spellings into the world's countries", () => {
    const out = resolveVegaSpec({ columns: ["country", "revenue"], chartType: "choropleth",
      rows: [["Brasil", 10], ["España", 7], ["United States", 30], ["China", 22]] })!;
    const spec = out.spec as unknown as Geo;
    expect(spec.data.url).toBe("/geo/world.json");
    expect(spec.projection.type).toBe("equalEarth");
    expect(spec.transform[0].from.key).toBe("__shape");
    expect(spec.transform[0].from.data.values.map((v) => v.__shape)).toEqual(["Brazil", "Spain", "United States", "China"]);
  });

  it("fills US states, on the projection made for them, when the places are states", () => {
    const out = resolveVegaSpec({ columns: ["state", "orders"], chartType: "choropleth",
      rows: [["CA", 10], ["TX", 7], ["New York", 30], ["Florida", 22]] })!;
    const spec = out.spec as unknown as Geo;
    expect(spec.data.url).toBe("/geo/us-states.json");
    expect(spec.projection.type).toBe("albersUsa");
    expect(spec.transform[0].from.data.values.map((v) => v.__shape)).toEqual(["California", "Texas", "New York", "Florida"]);
  });

  it("places US points on the states, sized by their measure and coloured by a rate beside it (2026-12-03)", () => {
    const out = resolveVegaSpec({ columns: ["name", "latitude", "longitude", "dispatch_on_time_rate", "orders_shipped"],
      chartType: "point-map", measure: "orders_shipped",
      rows: [["Memphis TN", 35.1, -89.9, 0.82, 1022], ["Chicago IL", 41.8, -87.6, 0.84, 970], ["Houston TX", 29.8, -95.4, 0.83, 889],
        ["Los Angeles CA", 34.1, -118.3, 0.82, 698], ["Savannah GA", 32.0, -81.1, 0.85, 505]] })!;
    const spec = out.spec as unknown as { projection: { type: string }; layer: { data: { url?: string }; encoding?: Record<string, { field: string; legend?: { format?: string } }> }[] };
    expect(spec.projection.type).toBe("albersUsa");
    expect(spec.layer[0].data.url).toBe("/geo/us-states.json");
    const enc = spec.layer[1].encoding!;
    expect(enc.size.field).toBe("orders_shipped");
    expect(enc.color.field).toBe("dispatch_on_time_rate");
    expect(enc.color.legend?.format).toBe(".0%");
  });

  it("places points anywhere else on the world", () => {
    const out = resolveVegaSpec({ columns: ["name", "lat", "lon", "orders"], chartType: "point-map",
      rows: [["Lisbon", 38.7, -9.1, 3], ["Tokyo", 35.7, 139.7, 5], ["Lima", -12.0, -77.0, 4], ["Oslo", 59.9, 10.8, 2]] })!;
    expect((out.spec as unknown as { projection: { type: string } }).projection.type).toBe("equalEarth");
  });

  it("draws no map for places no shape ships for", () => {
    expect(resolveVegaSpec({ columns: ["region", "revenue"], chartType: "choropleth",
      rows: [["North", 1], ["South", 2], ["East", 3]] })).toBeNull();
  });
});

// 2026-12-03 — "fix the heatmap colour scale": a cohort's first month is 100% by construction, every later month a few
// percent; on one scale the first column took the colour and every other cell was the same dark shade.
describe("a heatmap's colour is not taken by a few cells far above the rest", () => {
  const cohorts = ["2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01"];
  const rows = cohorts.flatMap((c, ci) => [0, 1, 2, 3, 4].map((k) => [c, k, k === 0 ? 1 : 0.02 + 0.025 * ((ci + k) % 6)]));
  const cells = async (chartType: string) => {
    const out = resolveVegaSpec({ columns: ["cohort", "period_index", "share"], rows, chartType, measure: "share" })!;
    const compiled = vl.compile({ ...out.spec, width: 500, height: out.defaultH } as Parameters<typeof vl.compile>[0], { config }).spec;
    const view = new View(parse(compiled), { renderer: "none" });
    await view.runAsync();
    return { spec: JSON.stringify(out.spec), fills: paintedMarks(view).filter((m) => (m as { marktype?: string }).marktype !== "text")
      .map((m) => ({ fill: String(m.fill), d: (m as { datum?: Record<string, number> }).datum ?? {} })) };
  };

  it.each(["heatmap", "cohort"])("%s: the later months span the ramp; the first month takes its top, and the legend says ≥", async (kind) => {
    const { spec, fills } = await cells(kind);
    const later = fills.filter((f) => f.d.period_index > 0);
    const low = later.find((f) => f.d.share === 0.02)!.fill;
    const high = later.find((f) => f.d.share === 0.145)!.fill;
    expect(low).not.toBe(high);
    expect(fills.find((f) => f.d.period_index === 0)!.fill).toBe(high);
    expect(spec).toContain('"clamp":true');
    expect(spec).toContain("≥ ");
  });

  it("keeps one scale when no few cells stand far above the rest", async () => {
    const { heatScale } = await import("@/components/charts/vega/forms");
    expect(heatScale([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]).scale).toEqual({ range: "heatmap" });
    expect(heatScale([0.02, 0.03, 0.05, 0.08, 0.1, 0.12, 0.14, 0.145, 1, 1]).scale).toEqual({ range: "heatmap", domain: [0, 0.145], clamp: true });
    expect(heatScale([-3, 1, 2, 3, 4, 5, 6, 7, 40, 50]).scale).toEqual({ range: "heatmap" });
  });
});

// 2026-12-03, the user: "Labels do not appear as expected even when turned on. The X axis is not visible for the cohort"
describe("a grid's labels and its axes", () => {
  const rows: unknown[][] = [];
  for (let c = 0; c < 13; c++) for (let k = 0; k <= 12; k++) rows.push([k, `2026-${String((c % 12) + 1).padStart(2, "0")}-${c < 12 ? "01" : "15"}`, k ? 0.04 : 1]);
  const spec = (chartType: string, showLabels: boolean) =>
    resolveVegaSpec({ columns: ["period_index", "cohort", "share"], rows, chartType, measure: "share", showLabels })!.spec as { layer?: { mark: { type: string } }[]; padding?: unknown };
  it.each(["heatmap", "cohort"])("%s writes its values on its cells when Labels is on, however many there are", (kind) => {
    expect(rows.length).toBeGreaterThan(150);
    const text = spec(kind, true).layer!.find(l => l.mark.type === "text") as { transform?: unknown[] } | undefined;
    expect(text).toBeTruthy();
    // an empty cell says nothing, never "null"
    expect(JSON.stringify(text!.transform)).toContain('"valid":true');
    expect(spec(kind, false).layer!.some(l => l.mark.type === "text")).toBe(false);
  });
  it.each(["heatmap", "cohort"])("%s keeps room inside its box for axes a real font draws larger than estimated", (kind) => {
    expect(spec(kind, false).padding).toMatchObject({ bottom: 10 });
  });
});

describe("one quantity per axis (the deep-analysis audit, 2026-12-10)", () => {
  const spec = (columns: string[], rows: unknown[][], chartType: string) =>
    resolveVegaSpec({ columns, rows, chartType }) as { resolved: string; spec: Record<string, unknown> } | null;

  it("stands a rate side by side across categories, never stacked into one bar past 100%", () => {
    const rows = ["Jeans", "Sweaters", "Dresses"].flatMap((c) => [["2025", c, 0.101], ["2026", c, 0.094]]);
    const out = spec(["year", "category", "return_rate"], rows, "stacked-bar")!;
    expect(out.resolved).toBe("grouped-bar");
    expect(JSON.stringify(out.spec)).not.toContain('"stack":"zero"');
  });

  it("still stacks an amount that adds up", () => {
    const rows = ["Jeans", "Sweaters"].flatMap((c) => [["2025", c, 100], ["2026", c, 140]]);
    expect(spec(["year", "category", "revenue"], rows, "stacked-bar")!.resolved).toBe("stacked-bar");
  });

  it("folds only measures of one kind onto one axis: orders and items, not dollars beside them", () => {
    const rows = [["Search", 8656, 12396, 621020.4], ["Organic", 2101, 3002, 143400.1], ["Email", 600, 870, 41000.2]];
    const out = spec(["traffic_source", "total_orders", "total_items", "total_revenue"], rows, "grouped-bar")!;
    const fold = JSON.stringify(out.spec.transform);
    expect(fold).toContain("total_orders");
    expect(fold).toContain("total_items");
    expect(fold).not.toContain("total_revenue");
  });
});

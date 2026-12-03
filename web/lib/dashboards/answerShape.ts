/**
 * An answer's own rows, shaped as a dashboard card's run is (`pramanyx/dashboards/queries.py` `shape`, the path a card
 * "drawn as the query returns it" takes) — so an answer's chart, edited in the one chart editor, is drawn by the same
 * drawing a dashboard's is (`queryChart.ts`), and a choice looks the same in both places.
 *
 * Rows only (the owner, 2026-11-20): nothing is asked again. What the rows already say is drawn — a point per row and
 * measure, a split's top few values, a running total — and what only a new query could say (another date bucket, a
 * calculation over the rows, the rows summed) is not pretended: the editor says it needs the question asked again.
 */
import type { FigureFrom, QueryChartPoint, QueryShaped, QueryShown, RowCondition, TypedColumn } from "@/lib/api";
import type { VizConfig } from "@/components/charts/vizConfig";
import type { ChartType } from "@/components/charts/chartTypeInference";
import { classifyColumns } from "@/components/charts/columnRoles";
import { cleanLabel, detectGranularity } from "@/lib/format";
import { unitKind } from "@/lib/home";
import { isNumberPeriod } from "@/components/charts/columnRoles";
import { QUERY_DEFAULT, kindOf } from "@/lib/dashboards/queryShown";
import type { DrawnFields } from "@/components/charts/drawn";
import { withWorked, workedColumns, type WorkedColumn } from "@/lib/dashboards/worked";

/** The most points drawn from an answer's rows — the server's own limit for a chart drawn as it returns. */

/** How a column's unit is written: the table's own ("currency:USD", "percent" — a fraction) or a metric's as its answer
 *  says it ("$", "ratio"), read by the platform's one reader of a unit's words. */
function formatOfUnit(unit: string | null | undefined): "money" | "percent" | undefined {
  const u = String(unit ?? "").trim().toLowerCase();
  if (u.startsWith("currency")) return "money";
  const kind = unitKind(u);
  return kind === "money" ? "money" : kind === "percent" || kind === "ratio" ? "percent" : undefined;
}

export const MAX_POINTS = 2000;

/** What a re-query alone could honour, said where the control would be. */
export const NEEDS_ASKING = "needs the question asked again";

/** An answer's columns with the types a chart reads them by: a measure, a date, or words. */
export function typedColumns(columns: string[], rows: unknown[][]): TypedColumn[] {
  const { numericIdxs, dateIdxs } = classifyColumns(columns, rows);
  return columns.map((name, i) => ({
    name,
    // a period written as a number (FY2026) is a place along the bottom, in its own order — never a day of 1970
    type: dateIdxs.includes(i) ? (isNumberPeriod(rows, i) ? "BIGINT" : "DATE") : numericIdxs.includes(i) ? "DOUBLE" : "VARCHAR",
  }));
}

/** A setup as rows only draw it: as the answer returns its rows, never summed, never put in other buckets. */
export function rowsOnly(s: QueryShown): QueryShown {
  return { ...s, summed: false, bucket: "" };
}

const num = (v: unknown): number | null => {
  if (v === null || v === undefined || typeof v === "boolean" || v === "") return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
};

/** Numbers along the bottom in their own order — 2 before 10 — everything else as it reads. */
function order(a: unknown, b: unknown): number {
  const an = typeof a === "number", bn = typeof b === "number";
  if (an && bn) return (a as number) - (b as number);
  if (an !== bn) return an ? -1 : 1;
  const as = a === null || a === undefined ? "" : String(a), bs = b === null || b === undefined ? "" : String(b);
  return as < bs ? -1 : as > bs ? 1 : 0;
}

type Transform = VizConfig["transform"];

/** Whether a row's value holds a condition: numbers compared as numbers, a day as its day, yes/no and words as written. */
function holds(v: unknown, c: RowCondition): boolean {
  // a value read from the canvas is put in by the view before its rows are shaped; one still unread cuts nothing
  if (c.value !== null && typeof c.value === "object") return true;
  const a = num(v), b = num(c.value);
  if (a !== null && b !== null) {
    return c.op === "=" ? a === b : c.op === "!=" ? a !== b : c.op === ">" ? a > b : c.op === ">=" ? a >= b : c.op === "<" ? a < b : a <= b;
  }
  const as = v === null || v === undefined ? "" : String(v).toLowerCase();
  // a yes-or-no column is compared with yes or no as a person types it, or true or false
  const typed = String(c.value).toLowerCase();
  const bs = typeof v === "boolean" ? (typed === "yes" ? "true" : typed === "no" ? "false" : typed) : typed;
  return c.op === "=" ? as === bs : c.op === "!=" ? as !== bs : c.op === ">" ? as > bs : c.op === ">=" ? as >= bs : c.op === "<" ? as < bs : as <= bs;
}

/** The rows a view keeps: each condition on one of its query's columns holds (one naming a column the query does not
 *  return keeps nothing — never every row as if it held). */
export function keepRows(names: string[], rows: unknown[][], where: RowCondition[] | undefined): unknown[][] {
  if (!where?.length) return rows;
  const at = where.map(c => names.indexOf(c.column));
  if (at.some(i => i < 0)) return [];
  return rows.filter(r => where.every((c, k) => holds(r[at[k]], c)));
}

/** A view's rows as everything it draws reads them: its worked columns after the answer's own, only the rows its
 *  conditions keep, added up as it says — one home, so a chart drawn from its rows and one drawn from its points agree. */
export function viewRows(names: string[], rows: unknown[][], s: Pick<QueryShown, "worked" | "where" | "totals_by">):
  { names: string[]; rows: unknown[][] } {
  const w = s.worked?.length ? withWorked(names, rows, s.worked as WorkedColumn[]) : { names, rows };
  const kept = keepRows(w.names, w.rows, s.where);
  return { names: w.names, rows: s.totals_by?.length ? addedUp(w.names, kept, s.totals_by) : kept };
}

/** The rows added up by some of their columns: one row a group, in the order each group first comes, each other column
 *  summed where it holds numbers and its first value kept where it does not (a word, a day). A column missing is said
 *  by the view's checks, and the rows are kept as they are. */
export function addedUp(names: string[], rows: unknown[][], by: string[]): unknown[][] {
  const keys = by.map(c => names.indexOf(c));
  if (keys.some(k => k < 0)) return rows;
  const groups = new Map<string, unknown[]>();
  const numeric = names.map((_, i) => rows.some(r => num(r[i]) !== null && typeof r[i] !== "boolean")
    && rows.every(r => r[i] === null || r[i] === undefined || r[i] === "" || num(r[i]) !== null));
  for (const r of rows) {
    const key = JSON.stringify(keys.map(k => r[k]));
    const held = groups.get(key);
    if (!held) { groups.set(key, names.map((_, i) => (keys.includes(i) || !numeric[i] ? r[i] : num(r[i])))); continue; }
    names.forEach((_, i) => {
      if (keys.includes(i) || !numeric[i]) return;
      const v = num(r[i]);
      if (v !== null) held[i] = ((held[i] as number | null) ?? 0) + v;
    });
  }
  return [...groups.values()];
}

/** A figure's value from its rows' values (nulls left out): summed, averaged — by a weight when one is given — the
 *  smallest, the largest, or how many rows. */
export function figureOf(values: (number | null)[], from: Exclude<FigureFrom, "first">, weights?: (number | null)[]): number | null {
  const kept = values.map((v, i) => ({ v, w: weights ? weights[i] : 1 })).filter((x): x is { v: number; w: number } => x.v !== null && x.w !== null);
  if (from === "count") return kept.length;
  if (!kept.length) return null;
  if (from === "sum") return kept.reduce((a, x) => a + x.v, 0);
  if (from === "min") return Math.min(...kept.map(x => x.v));
  if (from === "max") return Math.max(...kept.map(x => x.v));
  const w = kept.reduce((a, x) => a + x.w, 0);
  return w === 0 ? null : kept.reduce((a, x) => a + x.v * x.w, 0) / w;
}

/** A transform an answer's chart offered (`resolveSpec.ts` `transformBlocks`), over each series' points in order, with
 *  the same edges: a change is null where the place before is missing or zero, a share null on a zero total, a rolling
 *  mean null until its three are there, a cumulative total carries on over a gap. */
function transformed(points: QueryChartPoint[], op: Transform): QueryChartPoint[] {
  if (!op || op === "none") return points;
  const bySeries = new Map<string, QueryChartPoint[]>();
  for (const p of points) bySeries.set(p.s, [...(bySeries.get(p.s) ?? []), p]);
  const out = new Map<QueryChartPoint, number | null>();
  for (const ps of bySeries.values()) {
    if (op === "contribution") {
      const total = ps.reduce((a, p) => a + (p.v ?? 0), 0);
      for (const p of ps) out.set(p, total === 0 || p.v === null ? null : p.v / total);
    } else if (op === "pop") {
      ps.forEach((p, i) => {
        const prev = i > 0 ? ps[i - 1].v : null;
        out.set(p, prev === null || prev === 0 || p.v === null ? null : (p.v - prev) / prev);
      });
    } else if (op === "rolling") {
      ps.forEach((p, i) => {
        const w = ps.slice(Math.max(0, i - 2), i + 1).map(x => x.v);
        out.set(p, w.length < 3 || w.some(v => v === null) ? null : (w as number[]).reduce((a, b) => a + b, 0) / 3);
      });
    } else {
      let acc = 0;
      for (const p of ps) { acc += p.v ?? 0; out.set(p, acc); }
    }
  }
  return points.map(p => ({ ...p, v: out.get(p) ?? null }));
}

/**
 * An answer's rows shaped as a card's run is: a table's columns and order, a figure's first value, or a chart's points
 * — `{x, s, v}`, a series per value of what splits it (its top few; the others said, never added up) or per measure.
 */
export function shapeAnswer(columns: TypedColumn[], rows: unknown[][], s: QueryShown,
  opts: { transform?: Transform; units?: Record<string, string> | null } = {}): QueryShaped {
  // its worked-out columns first: every condition, sort, signal and figure below reads them as any column
  if (s.worked?.length) {
    rows = withWorked(columns.map(c => c.name), rows, s.worked as WorkedColumn[]).rows;
    columns = workedColumns(columns, s.worked as WorkedColumn[]);
  }
  const names = columns.map(c => c.name);
  const at = (n: string) => names.indexOf(n);
  const said: string[] = [];
  const missing = (s.where ?? []).filter(c => at(c.column) < 0).map(c => c.column);
  if (missing.length) said.push(`It keeps only rows where ${missing.join(", ")} holds, which the query does not return: nothing is kept.`);
  rows = keepRows(names, rows, s.where);
  if (s.totals_by?.length) rows = addedUp(names, rows, s.totals_by);
  if (s.as === "table") {
    const picked = s.columns.filter(c => at(c) >= 0);
    const shown = picked.length ? picked : names;
    const si = s.sort ? at(s.sort) : -1;
    // a row missing the value sorts last either way: largest first never leads with a brand that sold nothing (2026-12-03)
    const missing = (v: unknown) => v === null || v === undefined || v === "";
    const sorted = si >= 0
      ? [...rows].sort((a, b) => (Number(missing(a[si])) - Number(missing(b[si])))
        || (s.descending ? -1 : 1) * order(num(a[si]) ?? a[si], num(b[si]) ?? b[si])) : rows;
    return { as: "table", columns: shown.map(n => columns[at(n)]), more: false, said,
      rows: sorted.map(r => shown.map(n => r[at(n)] as string | number | boolean | null)) };
  }
  const first = s.series[0];
  if (s.as === "figure") {
    const ci = first?.column ? at(first.column) : -1;
    const label = s.label || (first?.column ? cleanLabel(first.column) : "");
    // written as its author said (a rate the catalogue gives no unit: a percent), else as its answer says
    const fmt = s.format === "percent" || s.format === "money" ? s.format : s.format === "number" ? undefined
      : formatOfUnit(opts.units?.[first?.column ?? ""]);
    // A series over time is read at its latest period, beside the one before it (2026-12-02, the user, of a figure that
    // read a weekly series' FIRST week: "Two different Figure modules on the same app?") — the period said by its grain.
    const di = columns.findIndex(c => kindOf(c.type) === "date" || kindOf(c.type) === "time" || /^period$/i.test(c.name));
    // Periods that repeat (the answer is split by something else as well) are not one series: the first row, said.
    // its rows added up, as the person chose (2026-12-03)
    if (s.from && s.from !== "first" && (ci >= 0 || s.from === "count")) {
      const wi = s.weight ? at(s.weight) : -1;
      const weights = s.from === "avg" && wi >= 0 ? rows.map(r => num(r[wi])) : undefined;
      const value = figureOf(rows.map(r => (ci >= 0 ? num(r[ci]) : 0)), s.from, weights);
      // read against another column added up the same way: a scenario against its baseline
      const ai = s.against ? at(s.against) : -1;
      const prior = ai >= 0 && s.from !== "count" ? { value: figureOf(rows.map(r => num(r[ai])), s.from, weights), period: "baseline" } : null;
      return { as: "figure", value, label, said, ...(fmt && s.from !== "count" ? { format: fmt } : {}), ...(prior ? { prior } : {}) };
    }
    // a query compared with the period before answers one row with the column's prior beside it (`<m>_prior`): the
    // figure is read against it (2026-12-03, Fulfilment Ops Command: orders placed in a month, against the month before)
    const pi = first?.column ? columns.findIndex(c => c.name === `${first.column}_prior` || c.name === `${first.column}_last_year`) : -1;
    if (ci >= 0 && pi >= 0 && rows.length === 1) {
      return { as: "figure", value: num(rows[0][ci]), label, said, ...(fmt ? { format: fmt } : {}),
        prior: { value: num(rows[0][pi]), period: columns[pi].name.endsWith("_last_year") ? "year" : "period" } };
    }
    const periods = di >= 0 ? rows.map(r => String(r[di])) : [];
    if (s.from !== "first" && ci >= 0 && di >= 0 && rows.length > 1 && new Set(periods).size === periods.length) {
      const dated = rows.filter(r => r[di] !== null && r[di] !== undefined && num(r[ci]) !== null)
        .sort((a, b) => order(a[di], b[di]));
      const last = dated[dated.length - 1];
      const prev = dated[dated.length - 2];
      const period = detectGranularity(columns[di].name, dated.map(r => r[di]));
      return { as: "figure", value: last ? num(last[ci]) : null, label, said, ...(fmt ? { format: fmt } : {}),
        prior: prev ? { value: num(prev[ci]), period } : null };
    }
    if (rows.length > 1) said.push("The answer returns more than one row; the figure is its first.");
    return { as: "figure", value: ci >= 0 && rows.length ? num(rows[0][ci]) : null, label, said, ...(fmt ? { format: fmt } : {}) };
  }
  const xi = at(s.x);
  const si = s.split ? at(s.split) : -1;
  const kept = rows.length > MAX_POINTS ? rows.slice(0, MAX_POINTS) : rows;
  if (kept.length < rows.length) said.push(`Only the first ${MAX_POINTS.toLocaleString()} points are drawn; the answer returns more.`);
  const several = s.series.length > 1;
  let points: QueryChartPoint[] = [];
  for (const r of kept) {
    for (const m of s.series) {
      const yi = at(m.column);
      if (xi < 0 || yi < 0) continue;
      const x = r[xi];
      points.push({ x: x === null || x === undefined ? null : typeof x === "number" ? x : String(x),
        s: si >= 0 ? String(r[si]) : several ? m.label || cleanLabel(m.column) : "", v: num(r[yi]) });
    }
  }
  let series: string[];
  if (si >= 0) {
    const totals = new Map<string, number>();
    for (const p of points) totals.set(p.s, (totals.get(p.s) ?? 0) + (p.v ?? 0));
    const ranked = [...totals.keys()].sort((a, b) => (totals.get(b)! - totals.get(a)!) || (a < b ? -1 : a > b ? 1 : 0));
    series = ranked.slice(0, s.top);
    const rest = new Set(ranked.slice(s.top));
    if (rest.size) {
      // the answer's own numbers are never added up into an Other: an average or a rate is not a sum
      points = points.filter(p => !rest.has(p.s));
      said.push(`The ${rest.size} other values of ${s.split} are not drawn: the answer's own numbers are not added up into Other.`);
    }
  } else {
    // a measure is named as its pill is, "Order Count", never its column "order_count" (2026-11-20)
    series = several ? s.series.map(m => m.label || cleanLabel(m.column)) : [""];
  }
  points.sort((a, b) => order(a.x, b.x) || (a.s < b.s ? -1 : a.s > b.s ? 1 : 0));
  if (s.running) {
    const acc = new Map<string, number>();
    for (const p of points) { acc.set(p.s, (acc.get(p.s) ?? 0) + (p.v ?? 0)); p.v = acc.get(p.s)!; }
  }
  // Several rows at one place and nothing to tell them apart (2026-11-23: orders by month and status, Color taken off,
  // drew twelve bars on top of each other per status): they are drawn apart — stacked, or as points — and said.
  if (si < 0 && !several && s.as !== "scatter") {
    const per = new Map<unknown, number>();
    for (const p of points) per.set(p.x, (per.get(p.x) ?? 0) + 1);
    const most = Math.max(0, ...per.values());
    if (most > 1) said.push(`Up to ${most} rows share each ${cleanLabel(s.x).toLowerCase()} and nothing here tells them apart: `
      + "choose a Color to split them, or sum them in the query.");
  }
  points = transformed(points, opts.transform);
  const share = opts.transform === "pop" || opts.transform === "contribution";
  const format = share ? "percent" : formatOfUnit(opts.units?.[first?.column ?? ""]);
  const xType = columns[xi]?.type ?? "";
  return { as: s.as, x: { name: s.x, kind: kindOf(xType), bucket: "" }, series, points, other: false, said, tones: {},
    ...(format ? { format } : {}),
    ...(!several && first ? { valueName: first.label || cleanLabel(first.column) } : {}),
    ...(si >= 0 ? { seriesName: cleanLabel(s.split) } : {}),
    ...(share ? { reshaped: "share" as const } : {}) } as QueryShaped;
}

const OWN = new Set(["bar", "line", "area", "scatter"]);
/** What of an answer's chart settings is how it is dressed — kept whatever is drawn. */
const DRESS: (keyof VizConfig)[] = ["numberFormat", "legend", "xTitle", "yTitle", "tooltipOff", "refLines", "transform",
  "lineShape", "lineWidth", "dateFormat", "markers", "yMin", "yMax", "yLog", "sortBy", "top"];

/**
 * The editor's opening values for an answer nobody has set up in it: what the chart actually draws — its type (a bar,
 * a multi-line, a pie, a map) and its fields — never a placeholder (the owner, 2026-11-20: "No to 'As answered',
 * always a specific field.. always"). Kept as the answer's setup only once a person changes something.
 */
export function openingDraft({ columns, view, type, across, fields, seed, labels }: {
  columns: TypedColumn[]; view: "chart" | "table" | "pivot"; type: ChartType | null; across: boolean;
  fields: DrawnFields; seed: VizConfig; labels: boolean;
}): { shown: QueryShown; viz: VizConfig } {
  const dress: VizConfig = {};
  for (const k of DRESS) if (seed[k] !== undefined) (dress as Record<string, unknown>)[k] = seed[k];
  const firstOf = (kind: string) => columns.find(c => kindOf(c.type) === kind)?.name ?? "";
  const x = fields.x ?? (firstOf("date") || firstOf("text") || columns[0]?.name || "");
  const measures = fields.measures.length ? fields.measures : [columns.find(c => kindOf(c.type) === "number" && c.name !== x)?.name ?? ""];
  const kind = type ?? "bar";
  const own = OWN.has(kind);
  const shown: QueryShown = rowsOnly({
    ...QUERY_DEFAULT, as: view === "table" ? "table" : own ? (kind as QueryShown["as"]) : "bar",
    x, series: measures.map(column => ({ column, agg: "sum" })), split: measures.length > 1 ? "" : fields.color ?? "",
    labels: own && labels, across: across || seed.orient === "horizontal" || undefined,
  });
  if (!shown.across) delete shown.across;
  const viz: VizConfig = own ? dress : {
    ...dress, type: kind,
    ...(seed.orient ? { orient: seed.orient } : {}),
    ...(labels ? { showLabels: true } : {}),
    ...(seed.colorScale ? { colorScale: seed.colorScale } : {}),
    ...(seed.colorName ? { colorName: seed.colorName } : {}),
  };
  // an answer's line shows its points unless it was told not to; the shared drawing hides them unless told to
  if (own && (kind === "line") && seed.markers !== false) viz.markers = true;
  if (own && seed.markers === false) delete viz.markers;
  if (view === "pivot") viz.view = "pivot";
  return { shown, viz };
}

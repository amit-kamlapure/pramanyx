import { TYPE_TO_HINT } from "../chartTypeInference";
import { percentScales } from "@/lib/columnUnits";
import { formatPreciseNumber, formatTableNumber } from "@/lib/format";

type Grid = {
  columns: string[];
  rows: unknown[][];
  row_count: number;
  column_units?: Record<string, string> | null;
};
type Point = { value: number; label: string; start: number; end: number; display: string; kind: string };
type Measure = { unit: string; id: string; title: string; points: Point[]; omitted?: string[] };
export type ComparisonStory = { dimension: string; title: string; bridge: boolean; measures: Measure[] };

function direction(v: number) {
  return v < 0 ? "Decrease" : v > 0 ? "Increase" : "Unchanged";
}

const key = (s: string) => s.trim().toLowerCase().replace(/\s+/g, "_");
function words(s: string) {
  return s.split("_").map((w, i) => /^(gmv|aov|sku|id|roi|ctr|yoy|q[1-4])$/.test(w)
    ? w.toUpperCase() : i === 0 ? w.charAt(0).toUpperCase() + w.slice(1) : w).join(" ");
}

function numeric(v: unknown) {
  if (typeof v === "string" && /^[-+]?\d+(?:\.\d+)?$/.test(v.trim())) v = Number(v);
  return typeof v === "number" && Number.isFinite(v) && Math.abs(v) <= Number.MAX_SAFE_INTEGER ? v : NaN;
}

function currency(unit?: string) {
  const code = /^currency:([a-z]{3})$/i.exec(unit ?? "")?.[1].toUpperCase();
  return code ?? "";
}

function money(n: number, code: string) {
  return formatPreciseNumber(n, { style: "currency", currency: code, maximumFractionDigits: 4 }, "en-US");
}

// A bridge needs an independent net and explicit, same-unit contributions.
// Validate the displayed precision before deriving cumulative positions.
function bridge(grid: Grid, keys: string[]): ComparisonStory | null {
  const codes = new Set(Object.values(grid.column_units ?? {}).map(currency).filter(Boolean));
  if (codes.size > 1) return null;
  const code = Array.from(codes)[0] ?? "";
  const suffix = code ? "_" + code.toLowerCase() : "";
  const fields = keys.map((k, i) => {
    const unit = grid.column_units?.[grid.columns[i]];
    const name = suffix && k.endsWith(suffix) ? k.slice(0, -suffix.length) : k;
    const compatible = code ? currency(unit) === code || (!unit && name !== k) : !unit || ["number", "count"].includes(unit);
    return { name, compatible, amount: numeric(grid.rows[0][i]) };
  });
  if (fields.some(f => /_(effect|contribution)_[a-z]{3}$/.test(f.name))) return null;
  const effects = fields.filter(f => /_(effect|contribution)$/.test(f.name));
  const nets = fields.filter(f => /^(net|total)_(change|delta)$/.test(f.name));
  if (effects.length < 2 || effects.length > 8 || nets.length !== 1) return null;
  const net = nets[0];
  const steps = [...effects, net];
  if (steps.some(f => !f.compatible || !Number.isFinite(f.amount))) return null;
  const cents = steps.map(f => Math.round(f.amount * 100));
  if (steps.some((f, i) => !Number.isSafeInteger(cents[i]) || cents[i] / 100 !== f.amount)) return null;
  const points: Point[] = [];
  let sum = 0;
  for (const [i, field] of steps.entries()) {
    const total = field === net;
    if (total && sum !== cents[i]) return null;
    const start = total ? 0 : sum;
    sum = start + cents[i];
    if (!Number.isSafeInteger(sum)) return null;
    const label = words(field.name.replace(/_(effect|contribution)$/, ""));
    const sign = field.amount < 0 ? "−" : field.amount > 0 ? "+" : "";
    const abs = Math.abs(field.amount);
    points.push({ value: field.amount, label, start: start / 100, end: sum / 100,
      display: sign + (code ? money(abs, code) : formatTableNumber(abs)),
      kind: total ? "Net" : direction(field.amount) });
  }
  if (new Set(points.map(p => p.label)).size !== points.length || points.every(p => p.end === 0)) return null;
  return { dimension: "component", title: "How the changes add up", bridge: true,
    measures: [{ id: "effects", unit: code ? "currency:" + code : "number", title: code || "Change", points }] };
}

// Only show a decomposition where the submitted parts and total reconcile
// at the source precision. A non-zero residual must remain visible in the grid.
function pointsBridge(grid: Grid, keys: string[]): ComparisonStory | null {
  const cols = keys.flatMap((key, i) => key.endsWith("_pp") ? [i] : []);
  const totals = cols.filter(i => /^(?:(?:total|overall|net)_)?(?:gap|change|delta)_pp$/.test(keys[i]));
  if (totals.length !== 1 || cols.length < 3 || cols.length > 9) return null;
  const total = totals[0];
  const points: Point[] = [];
  let sum = 0;
  for (const i of [...cols.filter(i => i !== total), total]) {
    const unit = grid.column_units?.[grid.columns[i]];
    const value = numeric(grid.rows[0][i]);
    if ((unit && unit !== "pp") || !Number.isFinite(value) || Math.abs(value) > 100) return null;
    if (/residual|unexplained/.test(keys[i])) {
      if (value !== 0) return null;
      continue;
    }
    if (i !== total && !/(?:^|_)(?:mix|within|between|impact|effect|contribution|composition|interaction)(?:_|$)/.test(keys[i])) return null;
    if (Math.abs(value) > 0 && Math.abs(value) < 0.00005) return null;
    if (i === total && Math.abs(sum - value) > 1e-9) return null;
    const start = i === total ? 0 : sum;
    sum = start + value;
    points.push({ value, label: words(keys[i].slice(0,-3)), start, end: sum,
      display: signed(value) + " pp", kind: i === total ? "Net" : direction(value) });
  }
  if (points.length < 3 || points.every(p => p.end === 0)) return null;
  return { dimension: "component", title: "Change in percentage points", bridge: true, measures: [{ id:"change_pp", unit:"pp", title:"Change", points }] };
}

function signed(n: number, code = "") {
  const sign = n < 0 ? "−" : n > 0 ? "+" : "";
  return sign + (code ? money(Math.abs(n), code) : formatPreciseNumber(Math.abs(n), { maximumFractionDigits: 4 }, "en-US"));
}

// A total is a cross-check, never another bar. Reject a partial breakdown
// rather than silently dropping a category from an additive comparison.
function signedComparison(grid: Grid, keys: string[], labels: string[], dim: number): ComparisonStory | null {
  const total = labels.findIndex(l => /^(?:overall|(?:grand )?total|all)$/i.test(l));
  const measures: Measure[] = [];
  for (const [i, k] of keys.entries()) {
    const code = currency(grid.column_units?.[grid.columns[i]]);
    const pp = /^(?:.*_)?(?:change|gap|delta|difference)_pp$/.test(k);
    if (!/(?:^|_)(?:change|delta|difference|gap)(?:_|$)/.test(k) || (!code && !pp)) continue;
    if (pp && grid.column_units?.[grid.columns[i]] && grid.column_units[grid.columns[i]] !== "pp") continue;
    if (code && /(?:pct|percent|ratio|share)/.test(k)) continue;
    const points: Point[] = [], omitted: string[] = [];
    let sum = 0;
    for (const [j, row] of grid.rows.entries()) {
      if (j === total) continue;
      const v = numeric(row[i]);
      if (pp && (row[i] == null || /^(?:null|n\/a)$/i.test(String(row[i])))) {
        omitted.push(labels[j]);
        continue;
      }
      if (!Number.isFinite(v) || (v !== 0 && Math.abs(v) < 0.00005) || (pp && Math.abs(v) > 100)) return null;
      sum += v;
      points.push({ value: v, label: labels[j], start: 0, end: v,
        display: signed(v, code) + (pp ? " pp" : ""), kind: direction(v) });
    }
    if (points.length < 2 || points.every(p => !p.end)) continue;
    if (total >= 0 && code) {
      const net = numeric(grid.rows[total][i]);
      if (!Number.isFinite(net) || Math.abs(net - sum) > 1e-7) return null;
    }
    const title = words(code && k.endsWith("_" + code.toLowerCase()) ? k.slice(0, -4) : k.replace(/_pp$/, ""));
    measures.push({ id: k, unit: pp ? "pp" : "currency:" + code, title: title + " · " + (code || "pp"), points, omitted });
  }
  if (!measures.length || new Set(measures.map(m => m.title)).size !== measures.length) return null;
  const subject = measures.length === 1 ? measures[0].title.replace(" · pp", " (pp)") : "Change";
  return { dimension: grid.columns[dim], title: subject + " by " + words(keys[dim]).toLowerCase(), bridge: false, measures };
}

/** Infer from a complete result, never the question, caption or a dataset name. */
export function comparisonStory(grid: Grid): ComparisonStory | null {
  const { columns, rows, row_count, column_units } = grid;
  const keys = columns.map(key);
  if (!rows.length || rows.length > 12 || row_count !== rows.length || new Set(keys).size !== keys.length
    || keys.some(k => !k) || rows.some(r => r.length !== columns.length)) return null;
  if (rows.length === 1) return pointsBridge(grid, keys) ?? bridge(grid, keys);

  const dimensions = keys.flatMap((k, i) => !/(?:^|_)(?:flag|note|warning)$/.test(k) && rows.every(r => typeof r[i] === "string" &&
    !/^(?:null|n\/a|)$/i.test(String(r[i]).trim()) && !Number.isFinite(numeric(r[i]))) ? [i] : []);
  if (dimensions.length !== 1) return null;
  const dim = dimensions[0];
  const labels = rows.map(r => String(r[dim]).trim());
  if (new Set(labels.map(key)).size !== rows.length) return null;
  const totals = labels.filter(l => /^(?:all|overall|(?:grand |sub)?total|sum of)\b/i.test(l));
  if (totals.length > 1 || totals.some(l => !/^(?:overall|(?:grand )?total|all)$/i.test(l))) return null;
  const signedStory = signedComparison(grid, keys, labels, dim);
  if (signedStory || totals.length) return signedStory;

  // Use the same whole-column scale as the source grid. Decline ambiguous
  // sub-one shorthand percentages unless their scale was supplied.
  const units = percentScales(columns, rows, column_units, /_(pct|percent)$/i);
  const measures: Measure[] = [];
  for (const [i, k] of keys.entries()) {
    if (i === dim || /(?:^|_)(?:id|rank|date|key|year|month|week|day|quarter|pp|delta|change|difference)(?:_|$)/.test(k)) continue;
    const unit = units[columns[i]];
    const code = currency(unit);
    const pct = unit === "percent-points";
    if (unit && !code && !pct && !["number", "count", "ratio"].includes(unit)) continue;
    const vals = rows.map(r => numeric(r[i]));
    if (vals.some(v => !Number.isFinite(v) || v < 0) || vals.every(v => !v)) continue;
    const rate = pct || unit === "ratio";
    if (rate && /(?:^|_)(?:pct|percent)_of_.*_change$/.test(k)) continue;
    if (!column_units?.[columns[i]] && rate && vals.every(v => v <= 1)) continue;
    if (!code && !rate && (!vals.every(Number.isSafeInteger) || /(?:rate|ratio|share|pct|percent)/.test(k))) continue;
    const base = code && k.endsWith("_" + code.toLowerCase()) ? k.slice(0, -4) : k;
    const title = words(base.replace(/_(pct|percent)$/, "")) + (code ? " · " + code : rate ? " (%)" : "");
    const points = vals.map((v, j) => ({
      value: v, label: labels[j], start: 0, end: v, kind: "Value",
      display: code ? money(v, code) : rate ? formatPreciseNumber(pct ? v / 100 : v,
        { style: "percent", maximumFractionDigits: 3 }, "en-US") : formatTableNumber(v),
    }));
    if (vals.some((v, j) => v > 0 && !/[1-9]/.test(points[j].display))) continue;
    measures.push({ id: k, unit: unit || "number", title, points });
  }
  // Only replace automatic guessing when the data explicitly marks a primary
  // currency or rate and at least one other measure is available for context.
  const primary = measures.find(m => /_(?:rate|share)_(?:pct|percent)$/.test(m.id)) ??
    measures.find(m => currency(column_units?.[columns[keys.indexOf(m.id)]])) ??
    measures.find(m => m.title.endsWith(" (%)"));
  if (!primary || measures.length < 2 || new Set(measures.map(m => m.title)).size !== measures.length) return null;
  return { dimension: columns[dim], title: "Compare by " + words(keys[dim]).toLowerCase(), bridge: false,
    measures: [primary, ...measures.filter(m => m !== primary)] };
}

/** Supply ordinary fields to the same bar and waterfall forms as the editor.
 * The shared waterfall sums its inputs. Its verified net is a check, not a step. */
export function comparisonData(story: ComparisonStory, measure: Measure) {
  const field = measure.id;
  const ratio = measure.unit === "percent-points";
  return {
    chartType: TYPE_TO_HINT[story.bridge ? "waterfall" : "bar"],
    columns: [story.dimension, field],
    rows: measure.points.filter(p => p.kind !== "Net").map(p =>
      [p.label, ratio ? p.value / 100 : p.value]),
    columnUnits: { [field]: ratio ? "ratio" : measure.unit },
  };
}

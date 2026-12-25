import { z } from "zod";
import type { EditionBlock, EditionFigure, EditionSource } from "@/lib/api";
import { unitWords, PERCENT_POINTS } from "@/lib/columnUnits";
import { formatTableNumber } from "@/lib/format";

const field = z.string().max(256);
export const reportMapping = z.object({
  kind: z.enum(["figure", "compare", "table"]),
  label: field, value: field, baseline: field,
  unit: field, metric: field, dimensions: z.array(field).max(3),
  aggregation: z.enum(["sum", "mean", "unique"]),
  text: z.string().max(2000), ask: z.boolean(),
}).strict();
export type ReportMapping = z.infer<typeof reportMapping>;
export const initialReport: ReportMapping = {
  kind: "figure", label: "", value: "", baseline: "", unit: "", metric: "",
  dimensions: [], aggregation: "unique", text: "", ask: true,
};

type Rows = unknown[][];
type Cut = { column: string; value: unknown };
type Read = { columns: string[]; rows: Rows; sql: string; title: string };
export interface ReportData {
  source: EditionSource;
  block: EditionBlock;
  figures: EditionFigure[];
  detail: Rows;
}
const mean = (a: number[]) => a.reduce((s,v) => s + v, 0) / a.length;
function amount(v: unknown) {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() && Number.isFinite(Number(v))) return Number(v);
  throw new Error("Choose a numeric column with a value in every row. Handle missing values in the query.");
}

function groups(rows: Rows, i: number) {
  const out = new Map<unknown, Rows>();
  for (const row of rows) {
    const key = row[i];
    if (key == null || typeof key === "object") throw new Error("Each group needs a label. Check for missing or nested values.");
    if (!out.has(key)) out.set(key, []);
    out.get(key)!.push(row);
  }
  return out;
}

/** Only read the authorised rows. A drill never constructs SQL from a record value. */
export function queryReport(read: Read, mapping: ReportMapping, by?: string, cuts: Cut[] = []): ReportData {
  const { columns, rows, sql, title } = read;
  const { kind, label, value, baseline, unit, aggregation, text } = mapping;
  const index = (name: string) => {
    const i = columns.indexOf(name);
    if (!name || i === -1) throw new Error("Choose the report columns in Setup.");
    if (columns.lastIndexOf(name) !== i) throw new Error("Give repeated columns distinct names in the query.");
    return i;
  };
  const detail = cuts.reduce((a,c) => a.filter(row => row[index(c.column)] === c.value), rows);
  if (!detail.length) throw new Error("No rows for this selection.");
  const source: EditionSource = { id:"data", label:title, kind:"query", columns, rows:detail, sql, status:"final", facts:{},
    receipts:[], caveats:[], note:"", error:"", unit, better:"none" };
  const block: EditionBlock = { id:"report", title, type:kind, text, source:source.id };
  const figures: EditionFigure[] = [];
  if (kind === "table") return { source: {...source, facts:{appTable:true}}, block, figures, detail };
  const keys = kind === "compare" ? [label,value,baseline] : [label,value];
  keys.forEach(index);
  if (new Set(keys).size !== keys.length) throw new Error("Pick a different column for each field.");
  const sumOrMean = (rs: Rows, column: string) => {
    if (rs.length > 1 && aggregation === "unique") throw new Error("Several rows share a label. Choose Sum or Average in Setup.");
    const i = index(column);
    const vs = rs.map(r => amount(r[i]));
    return aggregation === "mean" ? mean(vs) : vs.reduce((s,v) => s + v,0);
  };
  const history = (rs: Rows) => {
    const points = Array.from(groups(rs,index(label)), ([key, group]) => {
      const start = String(key).slice(0,10);
      if (!/^\d{4}-\d{2}-\d{2}$/.test(start) || !Number.isFinite(Date.parse(start)) || new Date(start).toISOString().slice(0,10) !== start)
        throw new Error("Choose a date column with one observation per period.");
      return { start, label:start, value:sumOrMean(group, value) };
    }).sort((a,b) => a.start.localeCompare(b.start));
    if (new Set(points.map(p=>p.start)).size !== points.length) throw new Error("Group timestamps into dates in the query.");
    return points;
  };
  if (kind === "figure" && !by) {
    const series = history(detail);
    // Same reference band as the edition service. Exclude the latest observation.
    const prior = series.slice(0,-1).map(p=>p.value);
    if (prior.length < 3) throw new Error("The usual range needs at least three earlier dates and the current date.");
    const avg = mean(prior);
    const sd = Math.sqrt(prior.reduce((s,v) => s + (v-avg)**2,0)/(prior.length-1));
    const low = avg-sd, high = avg+sd;
    const current = series.at(-1)!.value, previous = prior.at(-1)!;
    const displayUnit = unit === "percent" ? PERCENT_POINTS : unit === "ratio" ? "ratio" : unit ? "currency:"+unit : "";
    const format = (v:number) => unitWords(v, displayUnit) ?? formatTableNumber(v);
    figures.push({ id:source.id, label:title, metric:mapping.metric || null, unit, better:"none", why:"", current, previous,
      series, usual:{ mean:avg, low, high, n:prior.length, mean_text:format(avg), low_text:format(low), high_text:format(high) },
      sql, n:detail.length, status:"final", last_year:null, last_year_text:null, rel_last_year:null, cells:{}, like_for_like:"",
      rel:previous ? current/previous - 1 : null, current_text:format(current), previous_text:format(previous),
      z:sd ? (current-avg)/sd : null, outside:current < low || current > high, floor:false, streak:null, extreme:null });
    source.note = "Usual range uses the mean ± one sample standard deviation across the preceding " + prior.length + " observations.";
  } else {
    const column = by || label;
    const last = kind === "figure" ? history(rows).at(-1)!.start : "";
    source.columns = ["segment", "current", "baseline"];
    source.rows = Array.from(groups(detail,index(column)), ([key, rs]) => {
      if (kind === "compare") return [key, sumOrMean(rs,value), sumOrMean(rs,baseline)];
      const pts = history(rs);
      const before = pts.filter(p=>p.start < last);
      return [key, pts.find(p=>p.start === last)?.value ?? null, before.length ? mean(before.map(p=>p.value)) : null];
    });
    source.note = kind === "figure" ? "Latest date vs mean of earlier observed dates. Missing observations are left blank."
      : value + " vs " + baseline;
    Object.assign(block,{type:"compare", label:"segment", value:"current", compare:"baseline"});
  }
  if (by) { block.kicker = "Drill"; block.text = ""; block.title = title + " · " + by.replace(/_/g," "); }
  return { source, block, figures, detail };
}

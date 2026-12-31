/** A display projection of one cited result. Never join findings or recompute
 * a change from rounded cells. Keep the original grid for source inspection. */
import { type ColumnUnits, measureUnits, unitWords } from "@/lib/columnUnits";
import { cleanLabel, formatPreciseNumber, formatTableNumber } from "@/lib/format";
import { currencyFromColumn } from "@/lib/orgSettings";

type Result = {
  columns: string[];
  rows: unknown[][];
  row_count: number;
  column_units?: ColumnUnits | null;
};
export type SupportTable = { headers: string[]; rows: string[][]; summaryColumn?: number; steps?: boolean };

const key = (s: string) => s.trim().toLowerCase().replace(/[ _-]+/g, "_");
const decimal = (v: unknown) => (typeof v === "number" || typeof v === "string")
  && /^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(String(v)) && Math.abs(Number(v)) <= Number.MAX_SAFE_INTEGER;

function field(column: string, declared?: string) {
  const tokens = key(column).split("_");
  const codes = tokens.filter((t, i) => t.length === 3 && currencyFromColumn(t)
    && (i === tokens.length - 1 || tokens[i + 1] === "per"));
  const code = codes[0]?.toUpperCase();
  if (codes.length > 1 || (code && declared && declared.toUpperCase() !== "CURRENCY:" + code)) return null;
  const unit = declared || (code ? "currency:" + code : "");
  if (unit.startsWith("currency:") && !/^currency:[a-z]{3}$/i.test(unit)) return null;
  const name = tokens.filter(t => !codes.includes(t)).join("_");
  if (!name || /(?:^|_)(?:id|uuid|key|flag|warning|status|error|conflicting_keys)(?:_|$)/.test(name)) return null;
  return { name, unit };
}

function display(v: unknown, unit: string, name: string) {
  const n = Number(v) || 0;
  // Preserve sub-cent thresholds and very small non-zero measurements.
  const text = unitWords(n, unit) ?? formatTableNumber(n);
  if (unit.startsWith("currency:") && n && (Math.abs(n) < 0.01 ||
      /(^|_)(cap|limit|threshold|cutoff|percentile|p\d+)(_|$)/.test(name))) {
    const exact = formatPreciseNumber(n, { style: "currency", currency: unit.slice(9), maximumFractionDigits: 6 }, "en-US");
    return /[1-9]/.test(exact) ? exact : String(v) + " " + unit.slice(9);
  }
  if (n && !/[1-9]/.test(text)) return String(v) + (unit ? " " + unit : "");
  return text;
}

export function supportingFigures({ columns, rows, row_count, column_units }: Result): SupportTable[] | null {
  if (!rows.length || rows.length > 10 || row_count !== rows.length || columns.length < 2 || columns.length > 16
      || rows.some(r => r.length !== columns.length) || new Set(columns.map(key)).size !== columns.length) return null;
  const units = measureUnits(columns, column_units);
  const fields = columns.map(c => field(c, units?.[c]));
  const names = fields.map(f => f?.name ?? "");
  if (names.includes("") || new Set(names).size !== names.length) return null;
  const label = (i: number) => cleanLabel(names[i])
    .replace(/ Pct$/, fields[i]!.unit ? "" : " (%)")
    .replace(/ Pp$/, fields[i]!.unit === "pp" ? "" : " (pp)");
  const value = (i: number, r = 0) => display(rows[r][i], fields[i]!.unit, names[i]);
  const dimensions = columns.flatMap((_, i) => rows.every(r => decimal(r[i])) ? [] : [i]);

  if (rows.length > 1) {
    // A breakdown can arrive one step per row, with a level populated only
    // for the step where it applies. Keep that blank distinct from zero.
    const step = names.findIndex(n => /^(component|driver|step|factor)$/.test(n));
    const blank = (v: unknown) => v == null || v === "NULL";
    if (step >= 0 && columns.length <= 4 && rows.every(r => typeof r[step] === "string"
        && r[step].trim() && !blank(r[step]) && r.some((v, i) => i !== step && decimal(v))
        && r.every((v, i) => i === step || decimal(v) || blank(v)))) {
      const order = [step, ...names.flatMap((_, i) => i === step ? [] : [i])];
      return [{ steps: true, headers: order.map(label), rows: rows.map((row, r) =>
        order.map(i => i === step ? String(row[i]) : blank(row[i]) ? "—" : value(i, r))) }];
    }
    // Turn wide group comparisons into narrow tables with a row per measure.
    if (columns.length < 5 || rows.length > 7) return null;
    // Some queries append a reference population and a difference to a
    // subtotal. Those checks can have undefined rates. Never infer a
    // reconciliation from row position alone, or discard a nonzero mismatch.
    const dims = dimensions.filter(i => rows.every(r => !blank(r[i]) && !decimal(r[i])));
    if (dims.length !== 1) return null;
    const dim = dims[0];
    const groups = rows.map(r => r[dim]);
    if (!groups.every(g => typeof g === "string" && g.trim() && g.length <= 64
        && !/^(?:null|n\/a|nan|infinity)$/i.test(g.trim()) && !decimal(g))) return null;
    const titles = groups.map(g => String(g).trim());
    if (new Set(titles.map(key)).size !== rows.length) return null;
    const total = titles.findIndex(t => /^(?:(?:grand )?total|overall|all)\b/i.test(t));
    const checks = total >= 2 && total < 4 && total < rows.length - 1 &&
      rows.length - total <= 4 && /^(difference|variance|delta|residual|discrepancy)\b/i.test(titles[titles.length - 1]);
    if (!checks && rows.length > 4) return null;
    const end = checks ? total + 1 : rows.length;
    if (rows.some((row, r) => !row.some(decimal) || row.some((v, i) =>
      i !== dim && !decimal(v) && !(r >= end && blank(v))))) return null;
    const project = (start: number, stop: number, title: string): SupportTable => ({
      headers: [title, ...titles.slice(start, stop)],
      rows: columns.flatMap((_, i) => i === dim ? [] : [[label(i), ...rows.slice(start, stop)
        .map((row, r) => blank(row[i]) ? "—" : value(i, start + r))]]),
    });
    const groupsTable = project(0, end, label(dim));
    if (total >= 0) groupsTable.summaryColumn = total + 1;
    return checks ? [groupsTable, project(end, rows.length, "Reconciliation")] : [groupsTable];
  }

  if (dimensions.length) return null;
  const used = new Set<number>();
  const pairs: string[][] = [];
  for (const [i, name] of names.entries()) {
    const before = /(^|_)before(?=_|$)/;
    if (!before.test(name)) continue;
    const j = names.indexOf(name.replace(before, "$1after"));
    if (j < 0 || fields[i]!.unit !== fields[j]!.unit || used.has(i) || used.has(j)) return null;
    const metric = name.replace(before, "").replace(/^_/, "");
    if (!metric) return null;
    pairs.push([cleanLabel(metric), value(i), value(j)]);
    used.add(i);
    used.add(j);
  }
  if (pairs.length && (names.some((n, i) => /(^|_)after(_|$)/.test(n) && !used.has(i))
      || new Set(pairs.map(p => p[0])).size !== pairs.length)) return null;
  const tables: SupportTable[] = [];
  if (pairs.length) tables.push({ headers: ["Measure", "Before", "After"], rows: pairs });
  const components = names.filter(n => /(^|_)(effect|contribution)(_|$)/.test(n)).length >= 2;
  if (!pairs.length && !components && columns.length <= 6) return null;
  const other = names.flatMap((_, i) => used.has(i) ? [] : [[label(i), value(i)]]);
  if (other.length) tables.push({ headers: [components ? "Breakdown" : "Measure", "Value"], rows: other });
  return tables;
}

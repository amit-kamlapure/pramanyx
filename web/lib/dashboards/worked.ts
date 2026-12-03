/**
 * A view's columns worked out from its rows' own (2026-12-03, Fulfilment Ops Command on a canvas): the days from a date to
 * a day — an order's wait as of the period's end, so a backlog reads "waited 3.5 days" and its signal says Late — or the
 * hour of a time, so a day's hourly rows add up to "placed so far" as a replay plays. Worked out before anything else a
 * view does, so its conditions, sort, signals and figure read them as any column.
 */
import type { TypedColumn } from "@/lib/api";
import type { ValueRef } from "@/lib/dashboards/argRefs";
import { evalFormula, formulaReads, givesDay, readFormula, type Formula } from "@/lib/dashboards/formula";

export type WorkedOp = "days_since" | "hour_of" | "formula";
export interface WorkedColumn {
  name: string;
  op: WorkedOp;
  /** The date or time column it is worked out from; a formula names its own (`lib/dashboards/formula.ts`). */
  column: string;
  /** Days since: up to this day — a day as written, or a canvas value (moved some days); none, now. */
  to?: string | ValueRef | null;
  /** A formula over the row's columns and the canvas's values (2026-12-03, Pricing What-if: a scenario's net sales). */
  expr?: string | null;
  /** The canvas values a formula reads, as they hold now — put in by the canvas before the rows are worked out. */
  bound?: Record<string, unknown> | null;
}

export const WORKED_OPS: { v: WorkedOp; t: string }[] = [
  { v: "days_since", t: "Days since" }, { v: "hour_of", t: "Hour of" }, { v: "formula", t: "Formula" }];

/** A formula's columns and values read, or nothing when it cannot be read. */
const readOf = (w: WorkedColumn) => {
  const got = w.op === "formula" ? readFormula(w.expr ?? "") : null;
  return got && "formula" in got ? { formula: got.formula, ...formulaReads(got.formula) } : null;
};

/** Whether a worked column can be worked out from these columns: its own column held, or a formula's every column —
 *  a worked column before it counting as held (a scenario's margin reads its sales). */
function workable(w: WorkedColumn, names: string[]): boolean {
  if (!w.name || names.includes(w.name)) return false;
  if (w.op !== "formula") return names.includes(w.column);
  const r = readOf(w);
  return !!r && r.columns.every(c => names.includes(c));
}

/** The worked columns kept, in order: each workable from the answer's columns and those kept before it. */
function keptOf(names: string[], worked: WorkedColumn[] | undefined): WorkedColumn[] {
  const have = [...names];
  const kept: WorkedColumn[] = [];
  for (const w of worked ?? []) if (workable(w, have)) { kept.push(w); have.push(w.name); }
  return kept;
}

const DAY = 86_400_000;

/** A moment as a row or a value writes it — "2026-11-20 05:13:00+00:00", "2026-11-20T05:13:00Z", "2026-11-20" (UTC) —
 *  as milliseconds; null for anything else. */
export function momentOf(v: unknown): number | null {
  if (v === null || v === undefined || v === "") return null;
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  let s = String(v).trim().replace(" ", "T");
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) s += "T00:00:00Z";
  else if (/[+-]\d{2}$/.test(s)) s += ":00";                        // "+00" → "+00:00"
  else if (!/(Z|[+-]\d{2}:?\d{2})$/.test(s)) s += "Z";               // no zone: UTC, as the platform writes times
  const t = Date.parse(s);
  return Number.isNaN(t) ? null : t;
}

/** Each worked column's value for a row: a number, or null where its column holds no moment. */
function workedValue(w: WorkedColumn, v: unknown, upTo: number): number | null {
  const t = momentOf(v);
  if (t === null) return null;
  if (w.op === "hour_of") return new Date(t).getUTCHours();
  return Math.round(((upTo - t) / DAY) * 100) / 100;
}

/** The rows with each worked column after their own; one whose column the answer does not hold is left out. `to` is
 *  the day "days since" counts up to, already read from its value; none, `now`. A formula reads the columns before it,
 *  the answer's and the worked ones kept before it. */
export function withWorked(names: string[], rows: unknown[][], worked: WorkedColumn[] | undefined, now = Date.now()):
  { names: string[]; rows: unknown[][] } {
  const kept = keptOf(names, worked);
  if (!kept.length) return { names, rows };
  const all = [...names, ...kept.map(w => w.name)];
  const plan = kept.map(w => ({ w, at: names.indexOf(w.column), formula: readOf(w)?.formula as Formula | undefined,
    upTo: (typeof w.to === "string" ? momentOf(w.to) : null) ?? now }));
  return {
    names: all,
    rows: rows.map(r => {
      const out = [...r];
      for (const p of plan) {
        if (p.formula) {
          const bound = p.w.bound ?? {};
          const v = evalFormula(p.formula, n => out[all.indexOf(n)], n => bound[n]);
          out.push(v);
        } else out.push(workedValue(p.w, r[p.at], p.upTo));
      }
      return out;
    }),
  };
}

/** The typed columns with each worked column after their own, a number. */
export function workedColumns(columns: TypedColumn[], worked: WorkedColumn[] | undefined): TypedColumn[] {
  const kept = keptOf(columns.map(c => c.name), worked);
  // a formula that gives a day is a date — a forecast's month, a year after the month it repeats
  return [...columns, ...kept.map(w => { const f = readOf(w)?.formula; return { name: w.name, type: f && givesDay(f) ? "DATE" : "DOUBLE" }; })];
}

/** The canvas values a worked formula reads. */
export function workedValues(worked: WorkedColumn[] | undefined): string[] {
  return [...new Set((worked ?? []).flatMap(w => readOf(w)?.values ?? []))];
}

/**
 * A view's columns worked out from its rows' own (2026-12-03, Fulfilment Ops Command on a canvas): the days from a date to
 * a day — an order's wait as of the period's end, so a backlog reads "waited 3.5 days" and its signal says Late — or the
 * hour of a time, so a day's hourly rows add up to "placed so far" as a replay plays. Worked out before anything else a
 * view does, so its conditions, sort, signals and figure read them as any column.
 */
import type { TypedColumn } from "@/lib/api";
import type { ValueRef } from "@/lib/dashboards/argRefs";

export type WorkedOp = "days_since" | "hour_of";
export interface WorkedColumn {
  name: string;
  op: WorkedOp;
  /** The date or time column it is worked out from. */
  column: string;
  /** Days since: up to this day — a day as written, or a canvas value (moved some days); none, now. */
  to?: string | ValueRef | null;
}

export const WORKED_OPS: { v: WorkedOp; t: string }[] = [{ v: "days_since", t: "Days since" }, { v: "hour_of", t: "Hour of" }];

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
 *  the day "days since" counts up to, already read from its value; none, `now`. */
export function withWorked(names: string[], rows: unknown[][], worked: WorkedColumn[] | undefined, now = Date.now()):
  { names: string[]; rows: unknown[][] } {
  const kept = (worked ?? []).filter(w => w.name && names.includes(w.column) && !names.includes(w.name));
  if (!kept.length) return { names, rows };
  const plan = kept.map(w => ({ w, at: names.indexOf(w.column), upTo: (typeof w.to === "string" ? momentOf(w.to) : null) ?? now }));
  return {
    names: [...names, ...kept.map(w => w.name)],
    rows: rows.map(r => [...r, ...plan.map(p => workedValue(p.w, r[p.at], p.upTo))]),
  };
}

/** The typed columns with each worked column after their own, a number. */
export function workedColumns(columns: TypedColumn[], worked: WorkedColumn[] | undefined): TypedColumn[] {
  const names = columns.map(c => c.name);
  const kept = (worked ?? []).filter(w => w.name && names.includes(w.column) && !names.includes(w.name));
  return [...columns, ...kept.map(w => ({ name: w.name, type: "DOUBLE" }))];
}

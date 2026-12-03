/**
 * Saved scenarios side by side (2026-12-03, Pricing What-if on a canvas: "save up to four scenarios and compare them in a
 * table"). Each scenario a reader saved is the canvas's values as they were when saved; a view's rows are worked out
 * again with them — its formulas, its conditions, added up as it says — and each compared column is added up beside the
 * column it is read against (a scenario's net sales against its baseline's). One row a scenario: its values, each
 * compared column and its change. Nothing is asked again: the view's own answer, read once.
 */
import type { QueryShown, RowCondition } from "@/lib/api";
import { viewRows } from "@/lib/dashboards/answerShape";
import { workedValues, type WorkedColumn } from "@/lib/dashboards/worked";

export interface Compared { column: string; against?: string | null; label: string; format?: "money" | "number" | "percent" | null }
export interface ScenarioRow { name: string; values: Record<string, number> }
export interface ScenarioInput { name: string; label: string; unit: "percent" | "number" }

const num = (v: unknown): number | null => {
  const n = typeof v === "number" ? v : typeof v === "string" && v.trim() !== "" ? Number(v) : NaN;
  return Number.isFinite(n) ? n : null;
};

/** A view's setup with a scenario's values put in: what its formulas read, and what its conditions compare with. */
export function shownWith(shown: QueryShown, valueOf: (name: string) => unknown): QueryShown {
  const worked = (shown.worked ?? []).map(w => (w.op === "formula"
    ? { ...w, bound: Object.fromEntries(workedValues([w as WorkedColumn]).map(n => [n, valueOf(n)])) } : w));
  const where = (shown.where ?? []).flatMap((c): RowCondition[] => {
    if (c.value === null || typeof c.value !== "object") return [c];
    const got = valueOf(c.value.value_from);
    const one = Array.isArray(got) ? got[0] : got;
    return one === undefined || one === null || one === "" ? [] : [{ ...c, value: one as string | number | boolean }];
  });
  return { ...shown, worked, where };
}

const sum = (names: string[], rows: unknown[][], column: string | null | undefined): number | null => {
  const i = column ? names.indexOf(column) : -1;
  if (i < 0) return null;
  let total = 0, any = false;
  for (const r of rows) { const v = num(r[i]); if (v !== null) { total += v; any = true; } }
  return any ? total : null;
};

/** The comparison's table: a row for each scenario, its values and each compared column with its change. */
export function scenarioTable(answer: { columns: string[]; rows: unknown[][] }, shown: QueryShown, scenarios: ScenarioRow[],
  compare: Compared[], inputs: ScenarioInput[], valueNow: (name: string) => unknown, currency = ""):
  { columns: string[]; rows: (string | number | null)[][]; units: Record<string, string> } {
  const columns = ["Scenario", ...inputs.map(i => i.label), ...compare.flatMap(c => (c.against ? [c.label, `${c.label} change`] : [c.label]))];
  // each column says what it is: a slider's value and a compared number a plain number — never money by its name
  const units: Record<string, string> = Object.fromEntries(inputs.map(i => [i.label, i.unit === "percent" ? "ratio" : "number"]));
  for (const c of compare) {
    const unit = c.format === "money" ? `currency:${currency}` : c.format === "percent" ? "ratio" : "number";
    units[c.label] = unit;
    if (c.against) units[`${c.label} change`] = unit;
  }
  const rows = scenarios.map(s => {
    const valueOf = (n: string) => (n in s.values ? s.values[n] : valueNow(n));
    const view = viewRows(answer.columns, answer.rows, shownWith(shown, valueOf));
    const cells = compare.flatMap(c => {
      const now = sum(view.names, view.rows, c.column);
      if (!c.against) return [now];
      const base = sum(view.names, view.rows, c.against);
      return [now, now === null || base === null ? null : now - base];
    });
    return [s.name, ...inputs.map(i => num(valueOf(i.name))), ...cells];
  });
  return { columns, rows, units };
}

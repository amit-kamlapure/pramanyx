/**
 * A table's signals (the user, 2026-12-02: "Is it possible to add signal column to any table?" — "Both levels").
 *
 * A signal says what a row calls for, in a word and a tone — "Promote" (good), "Watch", "Investigate" (bad) — drawn in
 * the platform's own badge. Two kinds, one shape:
 *
 *   - **from a column**: a column whose values already are signals (a page or a query computed them) is drawn as badges,
 *     each value in the tone it is given ("Promote" → good); a value given none is neutral.
 *   - **by rules**: a new column, its value worked out for each row from the other columns — the first rule whose every
 *     condition holds gives the word and the tone, and when none holds, `otherwise` (or nothing).
 *
 * A signal is kept with a table's chart settings (`VizConfig.signals`), so every table set up in the one chart editor —
 * an answer's, a dashboard card's, a canvas's view of a query, a custom app's part — carries it; a page draws one with
 * `Pramanyx.table(el, rows, {signals})`. The table adds the rule columns to its rows before it draws them, so its sort,
 * its column menu, Copy and CSV read them as any column.
 */

export const SIGNAL_TONES = ["good", "warn", "bad", "info", "neutral"] as const;
export type SignalTone = (typeof SIGNAL_TONES)[number];
export const SIGNAL_OPS = [">", ">=", "<", "<=", "=", "!=", "contains"] as const;
export type SignalOp = (typeof SIGNAL_OPS)[number];

export interface SignalCondition { column: string; op: SignalOp; value: number | string }
export interface SignalRule { when: SignalCondition[]; label: string; tone: SignalTone }
export interface TableSignal {
  /** The column's name: the new column's, or the existing column `from` draws. */
  name: string;
  /** A column whose values are signals already: drawn as badges in the tones given. */
  from?: string | null;
  tones?: Record<string, SignalTone> | null;
  /** A new column, by rules over the others. */
  rules?: SignalRule[] | null;
  otherwise?: { label: string; tone: SignalTone } | null;
}

/** The most signals a table carries, and rules one carries — a person's own, kept small enough to read. */
export const MAX_SIGNALS = 4;
export const MAX_RULES = 6;

export const SIGNAL_OP_WORDS: Record<SignalOp, string> = {
  ">": "is over", ">=": "is at least", "<": "is under", "<=": "is at most", "=": "is", "!=": "is not", contains: "contains",
};
export const SIGNAL_TONE_WORDS: Record<SignalTone, string> = { good: "Good", warn: "Watch", bad: "Bad", info: "Note", neutral: "Plain" };

const num = (v: unknown): number | null => {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v))) return Number(v);
  return null;
};

/** Whether one condition holds of a row's value: numbers compared as numbers, words as words. */
export function holds(value: unknown, op: SignalOp, against: number | string): boolean {
  if (value === null || value === undefined || value === "") return false;
  const a = num(value);
  const b = num(against);
  if (op === "contains") return String(value).toLowerCase().includes(String(against).toLowerCase());
  if (a !== null && b !== null) {
    return op === ">" ? a > b : op === ">=" ? a >= b : op === "<" ? a < b : op === "<=" ? a <= b : op === "=" ? a === b : a !== b;
  }
  const s = String(value).toLowerCase();
  const t = String(against).toLowerCase();
  return op === "=" ? s === t : op === "!=" ? s !== t : false;
}

/** A row's signal by the rules: the first rule whose every condition holds, else `otherwise`, else none. */
export function signalOf(sig: TableSignal, row: Record<string, unknown>): { label: string; tone: SignalTone } | null {
  for (const r of sig.rules ?? []) {
    if (r.when.length && r.when.every(c => holds(row[c.column], c.op, c.value))) return { label: r.label, tone: r.tone };
  }
  return sig.otherwise ?? null;
}

/** A table's columns and rows with its rule signals added as columns, and the tone each signal value is drawn in, by
 *  column — what the table draws, sorts, filters, copies and downloads. A rule over a column the rows do not hold says so,
 *  rather than drawing a signal that reads nothing. */
export function withSignals(columns: string[], rows: unknown[][], signals: TableSignal[] | null | undefined): {
  columns: string[]; rows: unknown[][]; tones: Record<string, Record<string, SignalTone>>; said: string[];
} {
  const tones: Record<string, Record<string, SignalTone>> = {};
  const said: string[] = [];
  const list = (signals ?? []).slice(0, MAX_SIGNALS);
  if (!list.length) return { columns, rows, tones, said };
  const added: TableSignal[] = [];
  for (const s of list) {
    if (s.from) {
      if (!columns.includes(s.from)) { said.push(`The signal ${s.name} reads the column ${s.from}, which this table does not hold.`); continue; }
      tones[s.from] = { ...(s.tones ?? {}) };
      continue;
    }
    const missing = [...new Set((s.rules ?? []).flatMap(r => r.when.map(c => c.column)).filter(c => !columns.includes(c)))];
    if (missing.length) said.push(`The signal ${s.name} reads ${missing.join(", ")}, which this table does not hold.`);
    added.push(s);
    tones[s.name] = Object.fromEntries([...(s.rules ?? []).map(r => [r.label, r.tone]), ...(s.otherwise ? [[s.otherwise.label, s.otherwise.tone]] : [])]);
  }
  if (!added.length) return { columns, rows, tones, said };
  const out = rows.map(r => {
    const rec = Object.fromEntries(columns.map((c, i) => [c, r[i]]));
    return [...r, ...added.map(s => signalOf(s, rec)?.label ?? null)];
  });
  return { columns: [...columns, ...added.map(s => s.name)], rows: out, tones, said };
}

/** The badge a tone is drawn in (`components/ui/badge.tsx`'s own variants). */
export const TONE_BADGE: Record<SignalTone, "green" | "amber" | "destructive" | "cyan" | "secondary"> = {
  good: "green", warn: "amber", bad: "destructive", info: "cyan", neutral: "secondary",
};

/** Whether a value is one of a table's signals (`VizConfig.signals`), as read from a kept record. */
export function readSignals(raw: unknown): TableSignal[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((s): s is TableSignal => !!s && typeof s === "object" && typeof (s as TableSignal).name === "string").slice(0, MAX_SIGNALS);
}

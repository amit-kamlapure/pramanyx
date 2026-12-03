/**
 * A canvas value read outside a query's conditions: any of its arguments — a funnel's steps or its last days, a split —
 * and a cohort's cell, its cohort and its periods since (2026-12-02, the user: "Yes, build it" — who is in a cohort's
 * cell, a click on the heatmap away; 2026-12-03 — Funnel Studio on a canvas, its steps set by the reader). Each is a fixed
 * value or `{value_from}`, read the way a condition reads one, by every reader the conditions have (the resolver, the
 * rules, what reads a value). The server reads them the same way (`pramanyx/dashboards/canvas_queries.py`).
 */
export interface ValueRef {
  value_from: string;
  /** A day read from the value, moved this many days (2026-12-03: a review week ends seven days after the Sunday it
   *  begins; the eight weeks before it begin 49 days earlier). The server moves it the same (`canvas_queries._offset`). */
  offset_days?: number | null;
}

/** A day moved by some days, as an ISO day; anything not a day as it is. */
export function offsetDay(got: unknown, days: number | null | undefined): unknown {
  if (!days) return got;
  const d = new Date(`${String(got).slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return got;
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

export const isValueRef = (v: unknown): v is ValueRef =>
  !!v && typeof v === "object" && !Array.isArray(v) && typeof (v as ValueRef).value_from === "string";

/** Read on their own: a condition's value, and a cohort's cell, each by what holds it. */
const OWN_READERS = new Set(["filters", "members"]);
/** The arguments that are numbers: a value typed as words is read as the number it says. */
const NUMBERS = new Set(["in_last", "within_hours", "cohorts", "periods", "limit", "period_index"]);

const cellOf = (args: Record<string, unknown>): Record<string, unknown> | null =>
  args.members && typeof args.members === "object" && !Array.isArray(args.members) ? args.members as Record<string, unknown> : null;

/** The values a query's arguments read outside its conditions, each once. */
export function argRefs(args: Record<string, unknown>): string[] {
  const out = new Set<string>();
  for (const [k, v] of Object.entries(args)) if (!OWN_READERS.has(k) && isValueRef(v)) out.add(v.value_from);
  const cell = cellOf(args);
  for (const v of Object.values(cell ?? {})) if (isValueRef(v)) out.add(v.value_from);
  return [...out];
}

/** An argument as the value it reads gives it: steps a list in the order held, a number a number, else the value. */
function asArg(key: string, got: unknown): unknown {
  if (key === "steps") return (Array.isArray(got) ? got : String(got).split(",")).map(x => String(x).trim()).filter(Boolean);
  const one = Array.isArray(got) ? got[0] : got;
  return NUMBERS.has(key) ? Number(one) : one;
}

const held = (got: unknown) => !(got === undefined || got === null || got === "" || (Array.isArray(got) && !got.length));

/** The arguments with each value they read put in place — or, when one holds nothing yet, what it waits for: a cell with
 *  no cohort chosen is not asked as some other cell, nor a funnel of no steps as some other funnel. */
export function withArgRefs(args: Record<string, unknown>, valueOf: (name: string) => unknown):
  { args: Record<string, unknown>; waiting: string[] } {
  const waiting: string[] = [];
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(args)) {
    if (OWN_READERS.has(k) || !isValueRef(v)) { out[k] = v; continue; }
    const got = valueOf(v.value_from);
    if (!held(got)) { waiting.push(v.value_from); continue; }
    out[k] = offsetDay(asArg(k, got), v.offset_days);
  }
  const cell = cellOf(args);
  if (cell) {
    const next: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(cell)) {
      if (!isValueRef(v)) { next[k] = v; continue; }
      const got = valueOf(v.value_from);
      if (!held(got)) { waiting.push(v.value_from); continue; }
      const one = Array.isArray(got) ? got[0] : got;
      next[k] = k === "period_index" ? Number(one) : String(one);
    }
    out.members = next;
  }
  return { args: out, waiting };
}

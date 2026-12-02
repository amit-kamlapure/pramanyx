/**
 * A canvas value read outside a query's conditions (2026-12-02, the user: "Yes, build it" — who is in a cohort's cell, a
 * click on the heatmap away): a cohort's cell, its cohort and its periods since, each a fixed value or `{value_from}` —
 * read the way a condition reads one, by every reader the conditions have (the resolver, the rules, what reads a value).
 */
export interface ValueRef { value_from: string }

export const isValueRef = (v: unknown): v is ValueRef =>
  !!v && typeof v === "object" && !Array.isArray(v) && typeof (v as ValueRef).value_from === "string";

const cellOf = (args: Record<string, unknown>): Record<string, unknown> | null =>
  args.members && typeof args.members === "object" && !Array.isArray(args.members) ? args.members as Record<string, unknown> : null;

/** The values a query's arguments read outside its conditions, each once. */
export function argRefs(args: Record<string, unknown>): string[] {
  const cell = cellOf(args);
  return cell ? [...new Set(Object.values(cell).filter(isValueRef).map(r => r.value_from))] : [];
}

/** The arguments with each value they read put in place — or, when one holds nothing yet, what it waits for: a cell with
 *  no cohort chosen is not asked as some other cell, nor as the whole table. */
export function withArgRefs(args: Record<string, unknown>, valueOf: (name: string) => unknown):
  { args: Record<string, unknown>; waiting: string[] } {
  const cell = cellOf(args);
  if (!cell) return { args, waiting: [] };
  const waiting: string[] = [];
  const next: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(cell)) {
    if (!isValueRef(v)) { next[k] = v; continue; }
    const got = valueOf(v.value_from);
    const one = Array.isArray(got) ? got[0] : got;
    if (one === undefined || one === null || one === "") { waiting.push(v.value_from); continue; }
    next[k] = k === "period_index" ? Number(one) : String(one);
  }
  return { args: { ...args, members: next }, waiting };
}

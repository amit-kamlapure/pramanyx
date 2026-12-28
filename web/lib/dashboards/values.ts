/**
 * The dashboard's values a query of the person's own reads (Arc AP-8): written `{{name}}` in the statement, sent as the
 * page holds them now, and bound by the engine — never pasted into the statement (`pramanyx/dashboards/queries.py` `bind`).
 */
import { ISO_DAY, MAX_LIST } from "@/lib/dashboards/catalog";
import type { ValueNow } from "@/lib/dashboards/sets";

/** A value in a query: `{{window}}` — the server's own spelling of one, a value's name as the spec holds it. */
const VALUE_IN_SQL = /\{\{\s*([a-z][a-z0-9_-]{0,39})\s*\}\}/g;

/** The values a statement reads, by name, each once, in the order it names them. */
export function valuesRead(sql: string | null | undefined): string[] {
  const out: string[] = [];
  for (const m of (sql ?? "").matchAll(VALUE_IN_SQL)) if (!out.includes(m[1])) out.push(m[1]);
  return out;
}

/** What a query is sent for its values: each as the page holds it now, with its kind. */
export type ValuesSent = Record<string, { kind: string; value: unknown }>;

/** The values a query reads as the page holds them now — or the choice one waits on, one still being read, or why one
 *  cannot be read: a name the dashboard holds no value of, or one that holds nothing yet. */
export function valuesFor(names: string[], defs: Record<string, { kind: string; label?: string }> | null | undefined,
  valueOf: (name: string) => ValueNow): { values: ValuesSent } | { waiting: string; label: string } | { reading: true } | { refused: string } {
  const values: ValuesSent = {};
  for (const name of names) {
    const def = defs?.[name];
    if (!def) return { refused: `It reads {{${name}}}, and this dashboard holds no value of that name.` };
    const now = valueOf(name);
    if ("refused" in now) return { refused: `It reads ${def.label ?? name}, which cannot be read: ${now.refused}` };
    if ("waiting" in now) return { waiting: now.waiting, label: def.label ?? name };
    if ("reading" in now) return now;
    if (now.value === null || now.value === undefined || now.value === "" || (Array.isArray(now.value) && !now.value.length)) {
      return { refused: `It reads ${def.label ?? name}, which holds nothing yet.` };
    }
    values[name] = { kind: def.kind, value: now.value };
  }
  return { values };
}

/** One item a list holds: a number, or words, at most 120. */
const fitsItem = (x: unknown) => (typeof x === "number" && Number.isFinite(x)) || (typeof x === "string" && x.trim() !== "" && x.length <= 120);

/** Whether `v` is a value of `kind`: a whole number of days, one or more; a number; words, at most 120; a day; yes or no
 *  (Arc AP-8c); or a list of one to 30 numbers or words, each once. */
export function valueFits(kind: string, v: unknown): boolean {
  if (kind === "yesno") return typeof v === "boolean";
  if (kind === "list") {
    return Array.isArray(v) && v.length >= 1 && v.length <= MAX_LIST && v.every(fitsItem)
      && new Set(v.map(x => JSON.stringify(x))).size === v.length;
  }
  if (kind === "days") return typeof v === "number" && Number.isInteger(v) && v >= 1;
  if (kind === "number") return typeof v === "number" && Number.isFinite(v);
  if (kind === "date") return typeof v === "string" && ISO_DAY.test(v) && !Number.isNaN(Date.parse(v));
  return typeof v === "string" && v.trim() !== "" && v.length <= 120;
}

/** Keep the identity of SQL text values such as "001" and "North, East" in an editable list. */
export function listText(items: unknown[]): string {
  return items.map(x => typeof x === "string" && (x !== x.trim() || /[",\r\n]/.test(x) || Number.isFinite(Number(x)))
    ? JSON.stringify(x) : String(x)).join(", ");
}

/** Bare items retain the original number inference. Quoted items must be complete JSON strings. */
export function listItems(text: string): (number | string)[] | null {
  const items = new Set<number | string>();
  const input = text + ",";
  const token = /\s*("(?:[^"\\]|\\.)*"\s*|[^\s",][^,]*|),/y;
  while (token.lastIndex < input.length) {
    const match = token.exec(input);
    if (!match) return null;
    const item = match[1].trim();
    if (!item) continue;
    if (item.startsWith('"')) {
      try { items.add(JSON.parse(item)); } catch { return null; }
    } else {
      items.add(Number.isFinite(Number(item)) ? Number(item) : item);
    }
  }
  const unique = [...items];
  return unique.every(fitsItem) ? unique : null;
}

/** What a reader typed, or null when it is not a value of the requested kind. */
export function typedValue(kind: string, text: string): unknown {
  const t = text.trim();
  if (kind === "yesno") return /^(yes|true)$/i.test(t) ? true : /^(no|false)$/i.test(t) ? false : null;
  if (kind === "list") {
    const items = listItems(t);
    return valueFits(kind, items) ? items : null;
  }
  const v = kind === "days" || kind === "number" ? (t === "" ? Number.NaN : Number(t)) : t;
  return valueFits(kind, v) ? v : null;
}

/** A value as words: a list with a comma between its items, yes or no as "Yes" or "No". */
export function valueWords(kind: string, v: unknown): string {
  if (v === null || v === undefined) return "";
  if (kind === "yesno" || typeof v === "boolean") return v ? "Yes" : "No";
  return Array.isArray(v) ? v.join(", ") : String(v);
}

/** Arc AP-8c — a value read from a query of the dashboard's own: the first row's value of `column` (none, its first column),
 *  as a value of `kind` — or, for a list, that value of every row. Or why it cannot be: the query failed, returned no row,
 *  has no such column, returns more rows than a list holds, or returns something that is not a value of its kind. Never
 *  a value made up to fill one it lacks. */
export function queryValue(kind: string, column: string | null | undefined,
  run: { columns?: string[]; rows?: unknown[][]; error?: string | null } | null | undefined): { value: unknown } | { refused: string } {
  if (!run) return { refused: "The query did not run." };
  if (run.error) return { refused: `The query failed: ${run.error}` };
  const cols = run.columns ?? [];
  const at = column ? cols.indexOf(column) : 0;
  if (at < 0 || !cols.length) return { refused: column ? `The query returns no column ${column}.` : "The query returns no column." };
  const rows = run.rows ?? [];
  if (!rows.length) return { refused: "The query returns no row." };
  const as = (x: unknown): unknown => {
    if (x === null || x === undefined) return null;
    if (kind === "days" || kind === "number") return typeof x === "number" ? x : typeof x === "string" && x.trim() !== "" ? Number(x) : Number.NaN;
    if (kind === "yesno") return x === true || x === "true" || x === 1 ? true : x === false || x === "false" || x === 0 ? false : null;
    if (kind === "date") return typeof x === "string" ? x.slice(0, 10) : null;
    return typeof x === "number" ? x : String(x);
  };
  if (kind === "list") {
    if (rows.length > MAX_LIST) return { refused: `The query returns ${rows.length} rows, and a list holds at most ${MAX_LIST}.` };
    const items = [...new Map(rows.map(r => as(r[at])).filter(x => x !== null && x !== "").map(x => [JSON.stringify(x), x])).values()];
    return valueFits("list", items) ? { value: items } : { refused: "The query returns nothing a list holds." };
  }
  const v = as(rows[0][at]);
  if (v === null) return { refused: "The query's first value is empty." };
  return valueFits(kind, v) ? { value: v } : { refused: `The query's first value is ${JSON.stringify(rows[0][at])}, not ${KIND_WORDS[kind] ?? kind}.` };
}

const KIND_WORDS: Record<string, string> = {
  days: "a whole number of days", number: "a number", text: "words", date: "a day", yesno: "yes or no", list: "a list",
};

/** What a value's kind asks a person for, in words: "Give Window days". */
export const VALUE_KIND_WORDS: Record<string, string> = { days: "days", number: "a number", text: "words", date: "a day" };

/** What a value starts from, as text to try a statement with: the author's or a reader's starting value; one read from a
 *  set or a chosen object starts empty. */
export function startText(def: { value?: unknown; from?: { by?: string } | null }): string {
  return (def.from?.by ?? "author") === "author" || def.from?.by === "reader" ? (def.value === null || def.value === undefined ? "" : String(def.value)) : "";
}

/** The values a statement reads, as it is tried with them — each as typed in `tried`, else as it starts — or each reason
 *  one cannot be: a name the dashboard holds no value of, or one not given. Said before anything runs. */
export function triedValues(names: string[], defs: Record<string, { kind: string; label: string; value?: unknown; from?: { by?: string } | null }> | null | undefined,
  tried: Record<string, string> = {}): { values: ValuesSent } | { refused: string[] } {
  const out: ValuesSent = {};
  const said: string[] = [];
  for (const name of names) {
    const def = defs?.[name];
    if (!def) { said.push(`{{${name}}} is not one of this dashboard's values.`); continue; }
    const v = typedValue(def.kind, tried[name] ?? startText(def));
    if (v === null) said.push(`Give ${def.label} ${VALUE_KIND_WORDS[def.kind] ?? "a value"} to try the query with.`);
    else out[name] = { kind: def.kind, value: v };
  }
  return said.length ? { refused: said } : { values: out };
}

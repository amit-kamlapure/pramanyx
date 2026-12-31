import { measureUnits, type ColumnUnits } from "./columnUnits";

// Infer a comparison only from an unambiguous result schema and complete rows.
// Prose, prompts and entity names never supply values or decide the result.
type Grid = { columns: string[]; rows: unknown[][]; row_count: number; error?: string; column_units?: ColumnUnits | null };
type Pair = { name: string; before: number; after: number; change: number };

function integer(value: unknown) {
  if (typeof value !== "number" && !(typeof value === "string" && /^[-+]?\d+$/.test(value))) return NaN;
  return Number.isSafeInteger(Number(value)) ? Number(value) : NaN;
}

function period(token: string) {
  const calendar = /^(q[1-4]|h[12]|[12]\d{3}|m(?:0?[1-9]|1[0-2])|w(?:0?[1-9]|[1-4]\d|5[0-3]))$/.exec(token);
  if (calendar) return { family: token.replace(/\d/g, "") || "year", order: Number(token.replace(/^\D/, "")), label: token.toUpperCase() };
  if (/^(prior|previous|baseline|before|after|current|observed)$/.test(token)) {
    return { family: "relative", order: Number(/^(after|current|observed)$/.test(token)), label: token[0].toUpperCase() + token.slice(1) };
  }
  return null;
}

function measure(key: string, index: number) {
  const parts = key.split("_");
  const markers = parts.filter(token => period(token));
  if (markers.length !== 1) return [];
  const token = markers[0];
  const metric = parts.filter(p => p !== token).join(" ");
  if (!metric || /\b(start|end|date|days|rate|pct|percent|ratio|avg|average|median|share|index|id|rank|change|delta)\b/.test(metric)) return [];
  return [{ token, metric, index, ...period(token)! }];
}

function day(value: unknown) {
  if (typeof value !== "string" || !/^\d{4}-\d\d-\d\d$/.test(value)) return null;
  const date = new Date(value + "T00:00:00Z");
  return Number.isFinite(+date) && date.toISOString().startsWith(value) ? date : null;
}

function matchedRanges(keys: string[], row: unknown[], periods: string[]) {
  // Derive the length from the boundaries. Any stated duration is a check,
  // never a prerequisite or a substitute for the dates themselves.
  const durations = keys.flatMap((key, i) => /(?:^|_)days(?:_|$)/.test(key) ? [integer(row[i])] : []);
  let days = 0;
  const ranges: string[] = [];
  const fmt = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
  let previous = -Infinity;
  for (const token of periods) {
    const bound = (role: string) => {
      const matches = keys.flatMap((key, i) => {
        const k = key.replace(/_inclusive$/, "");
        return k === token + "_" + role || k === role + "_" + token ? [day(row[i])] : [];
      });
      return matches.length === 1 ? matches[0] : null;
    };
    const start = bound("start"), end = bound("end");
    if (!start || !end || +start <= previous || end < start) return null;
    const length = (+end - +start) / 86400000 + 1;
    if ((days && length !== days) || durations.some(n => n !== length)) return null;
    days = length;
    const months = { q: 3, h: 6, m: 1 }[token[0]];
    if (months && [start, end].some(d => Math.floor(d.getUTCMonth() / months) + 1 !== Number(token.slice(1)))) return null;
    if (/^\d{4}$/.test(token) && [start, end].some(d => d.getUTCFullYear() !== Number(token))) return null;
    previous = +end;
    ranges.push(fmt.formatRange(start, end));
  }
  return { ranges, days };
}

export function periodComparison({ columns, rows, row_count, error, column_units }: Grid) {
  if (error || !rows.length || rows.length > 21 || row_count !== rows.length) return null;
  const keys = columns.map(c => c.trim().toLowerCase().replace(/\s+/g, "_"));
  if (new Set(keys).size !== keys.length || rows.some(row => row.length !== keys.length)) return null;
  const deltas = keys.flatMap((k, i) => /^(?:signed_|absolute_|net_)?(?:change|delta|difference)$/.test(k) ? [i] : []);
  if (deltas.length !== 1) return null;
  const delta = deltas[0];
  const measures = keys.flatMap(measure).sort((x, y) => x.order - y.order);
  if (measures.length !== 2) return null;
  const [a, b] = measures;
  if (a.metric !== b.metric || a.family !== b.family || a.order === b.order) return null;
  const units = measureUnits(columns, column_units);
  const values = [a.index, b.index, delta];
  if (values.some(i => units?.[columns[i]] && !["number", "count"].includes(units[columns[i]]))) return null;
  const common = { labels: [a.label, b.label], metric: a.metric, delta: columns[delta] };
  const pairs: Pair[] = [];
  for (const row of rows) {
    const before = integer(row[a.index]), after = integer(row[b.index]), change = integer(row[delta]);
    if (before < 0 || after < 0 || after - before !== change) return null;
    pairs.push({ name: "", before, after, change });
  }
  if (pairs.length === 1) {
    const match = matchedRanges(keys, rows[0], [a.token, b.token]);
    return match ? { kind: "ranges" as const, ...common, ...match, pair: pairs[0] } : null;
  }

  // A total is a separate check, never a category. Require the label AND both sums.
  const dimensions = keys.flatMap((key, i) => values.includes(i) || /^(sum_of_\w+_changes|reconciliation_difference)$/.test(key) ? [] : [i]);
  if (dimensions.length !== 1 || pairs.length < 3) return null;
  const index = dimensions[0];
  for (const [i, pair] of pairs.entries()) pair.name = String(rows[i][index] ?? "").trim();
  const totals = pairs.filter(p => /^(?:(?:grand )?total(?: \([^)]+\))?|all [\w ]+ \((?:distinct |grand )?total\))$/i.test(p.name));
  const sums = pairs.filter(p => /^sum (?:of|across) [\w ]+$/i.test(p.name));
  if (totals.length > 1 || sums.length > 1) return null;
  const total = totals[0] ?? sums[0];
  if (!total || sums.some(p => p.before !== total.before || p.after !== total.after)) return null;
  const details = pairs.filter(p => p !== total && p !== sums[0]);
  if (details.length < 2) return null;
  const names = new Set(details.map(p => p.name.toLowerCase()));
  if (names.size !== details.length || details.some(p => !p.name || /^(?:grand )?(?:sub)?total\b/i.test(p.name))) return null;
  if (details.reduce((n, p) => n + p.before, 0) !== total.before ||
      details.reduce((n, p) => n + p.after, 0) !== total.after) return null;
  for (const [i, key] of keys.entries()) {
    if (values.includes(i) || i === index) continue;
    const expected = key === "reconciliation_difference" ? 0 : total.change;
    if (rows.some(r => r[i] != null && integer(r[i]) !== expected)) return null;
  }
  return { kind: "groups" as const, ...common, pairs: details, total, dimension: columns[index].replaceAll("_", " ") };
}

/**
 * What an answer says each of its columns is — `{sale_total: "currency:USD", return_rate: "percent"}` — wherever the
 * answer carries it: a deep finding's `column_units`, a quick answer's `chart_config.column_units` (the server's
 * `money_column_units`, from the statement and the dataset's confirmed currency). The grid, the charts and the coworker
 * read the same map, so a column is dollars in all of them or in none (theLook, 2026-11-30).
 */
export type ColumnUnits = Record<string, string>;

export function unitsOf(chartConfig: Record<string, unknown> | null | undefined): ColumnUnits | undefined {
  const u = chartConfig?.column_units;
  if (!u || typeof u !== "object" || Array.isArray(u)) return undefined;
  const out: ColumnUnits = {};
  for (const [k, v] of Object.entries(u as Record<string, unknown>)) if (typeof v === "string" && v) out[k] = v;
  return Object.keys(out).length ? out : undefined;
}

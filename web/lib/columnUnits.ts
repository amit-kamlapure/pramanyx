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

/** A share column's scale, read once for the whole column (`percentScales`). */
export const PERCENT_POINTS = "percent-points";

/**
 * Each share column said or named to be a percentage, as ONE scale for the whole column: `ratio` (0.149 is 14.9%) or
 * `percent-points` (14.9 is 14.9%). The scale used to be guessed cell by cell — a value at or under 1 taken for a
 * fraction, anything above for points — so a column of points read "Plus 95.7%" for a category that made 0.96% of the
 * change, and a column of fractions read "1.2%" for a segment up 119% (theLook's deep report, 2026-12-10). The whole
 * column decides, in this order: nothing above 1 is fractions; parts that add up to a whole say which whole (100 or 1);
 * a cell above 10 is points (a fraction of ten is a thousand per cent); else most cells above 1 is points. A column whose
 * unit says otherwise (money, a ratio, a gap in points, a plain number) keeps it; a column of no numbers is left alone.
 */
export function percentScales(columns: readonly string[], rows: readonly (readonly unknown[])[],
  given: ColumnUnits | null | undefined, named: RegExp): ColumnUnits {
  const out: ColumnUnits = { ...(given ?? {}) };
  columns.forEach((col, i) => {
    const said = given?.[col];
    if (said ? said !== "percent" : !named.test(col)) return;
    const values = rows.map(r => r[i]).filter(v => v !== null && v !== undefined && String(v).trim() !== "")
      .map(Number).filter(n => !isNaN(n));
    if (!values.length) return;
    const mags = values.map(Math.abs).sort((a, b) => a - b);
    const sum = values.reduce((a, b) => a + b, 0);
    const top = mags[mags.length - 1];
    const points = top <= 1.0001 ? false
      : Math.abs(sum - 100) <= 5 ? true
      : Math.abs(sum - 1) <= 0.05 ? false
      : top > 10 ? true
      : mags[Math.floor((mags.length - 1) / 2)] > 1.0001;
    out[col] = points ? PERCENT_POINTS : "ratio";
  });
  return out;
}

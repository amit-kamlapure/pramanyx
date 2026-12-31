/**
 * What an answer says each of its columns is — `{sale_total: "currency:USD", return_rate: "percent"}` — wherever the
 * answer carries it: a deep finding's `column_units`, a quick answer's `chart_config.column_units` (the server's
 * `money_column_units`, from the statement and the dataset's confirmed currency). The grid, the charts and the coworker
 * read the same map, so a column is dollars in all of them or in none (theLook, 2026-11-30).
 */
import { formatMoney, formatPercent, formatPoints, formatTableNumber, pct } from "@/lib/format";
import { currencySymbol } from "@/lib/orgSettings";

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
    // A change in points is never a share, even when its name contains "rate".
    if (!said && /(?:^|[ _])(?:pp|percentage_points)$/i.test(col)) {
      out[col] = "pp";
      return;
    }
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

/** A column that names a change of a measure, or a part of one: `revenue_change`, `abs_change`, `volume_effect`,
 *  `value_effect`, `delta`, `diff`, `impact`. */
const CHANGE_OF_MEASURE = /(?:^|_)(?:change|effect|delta|diff|difference|impact|gain|loss|variance)(?:_|$)/i;
/** …unless it is a share or a rate of it, or counts things. */
// A check can reconcile counts or rates alongside money. Only an explicit
// unit can establish that its residual is in the same currency.
const NOT_IN_THE_MEASURES_UNIT = /pct|percent|share|rate|ratio|proportion|(?:^|[ _-])(?:reconciliation|check|control|residual|pp)(?:[ _-]|$)|(?:of|to)_total|(?:^|_)(?:count|qty|quantity|n|num|orders?|items?|units?|users?|customers?|days?|hours?)(?:_|$)/i;

/**
 * A result's units, with each change of its measure in the measure's own unit. A price-volume split of revenue reads
 * `revenue_change · volume_effect · value_effect`: the two effects are dollars because they are parts of a change in
 * dollars, though neither name says so — run 66d1a99a drew "Value Effect 2,444.81" and a "Volume effect" figure of
 * "63278.21" beside "$65.7K" in its own headline (2026-12-10). A change column with no unit of its own takes the one
 * currency the result's other columns are said to be in; two currencies, or none, leave it as it was.
 */
export function measureUnits(columns: readonly string[], given: ColumnUnits | null | undefined): ColumnUnits | undefined {
  if (!given) return undefined;
  const currencies = new Set(Object.values(given).filter(u => u.toLowerCase().startsWith("currency:")));
  if (currencies.size !== 1) return given;
  const [currency] = currencies;
  const out: ColumnUnits = { ...given };
  for (const col of columns) {
    if (!out[col] && CHANGE_OF_MEASURE.test(col) && !NOT_IN_THE_MEASURES_UNIT.test(col)) out[col] = currency;
  }
  return out;
}

/**
 * A value in the words its unit gives it — `currency:XXX` to the cent with its symbol, `ratio` ×100, `percent-points`
 * as written, `percent` by its size, `pp` as a signed move, `number` with separators — or null when there is no unit or
 * no number. What the answer SAYS a column is comes before any guess from its name (theLook's deep answer, 2026-11-30:
 * a `sale_total` column read "264,747.2" with no sign); the grid's cells and an answer's figures read it here, so a
 * value is dollars in both or in neither.
 */
export function unitWords(v: unknown, unit: string | null | undefined, opts?: { preservePrecision?: boolean }): string | null {
  if (!unit || v === null || v === undefined || typeof v === "boolean" || String(v).trim() === "") return null;
  const n = Number(v);
  if (isNaN(n)) return null;
  if (unit.toLowerCase().startsWith("currency:")) return formatMoney(n, currencySymbol(unit.slice("currency:".length).trim()));
  // A table may be the only place to check a narrow margin between rows.
  // Keep the usual tenth when exact, and preserve small nonzero rates.
  const points = unit === "ratio" ? n * 100 : n;
  const digits = opts?.preservePrecision && Math.abs(points * 10 - Math.round(points * 10)) > 1e-8
    ? Math.min(6, Math.max(2, Math.ceil(-Math.log10(Math.abs(points))))) : 1;
  // a fraction said to be one (`ratio`): always ×100 — a change of 1.7 is +170%, never "1.7%" (2026-12-03: a category's
  // revenue up 170% read "1.7%" beside "36.7%" in the same column, its scale guessed cell by cell)
  if (unit === "ratio") return pct(n, digits);
  // …and one already in points, as its column was read (`percentScales`): 0.957 is "1.0%", never "95.7%"
  if (unit === PERCENT_POINTS) return `${n.toFixed(digits)}%`;
  if (unit === "percent") return formatPercent(n, 1);
  // a gap between two percentages, in percentage points (`pp`): signed, never summed (2026-12-02, the user)
  // the value is the points themselves (2.2), written as the platform writes a rate's move: "+2.2 pts"
  if (unit === "pp") return formatPoints(0, n / 100, digits);
  // a plain number, said to be one: never taken for money by its name (2026-12-03: a scenario's "List price change (%)"
  // of 10 read "$10.00")
  if (unit === "number" || unit === "count") return formatTableNumber(n);
  return null;
}

import { TYPE_TO_HINT } from "../chartTypeInference";
import { formatCount, formatPreciseNumber } from "@/lib/format";

/** For coverage claims, a count by week alone says nothing about who was
 * matched. Bind each numerator to its own population in the same result.
 * An ambiguous or missing denominator falls back to the query rows. */
type Grid = { columns: string[]; rows: (string | number | null)[][] };
type Cell = { period: string; group: string; covered: number; total: number };
export type Evidence =
  | { kind: "coverage"; cells: Cell[]; subject: string }
  | { kind: "counts"; columns: string[]; rows: Grid["rows"] }
  | { kind: "table" };

const table = {kind: "table"} as const;
const key = (s: string) => s.toLowerCase().trim().replace(/[^a-z0-9]+/g, "_");
function count(value: unknown) {
  if (typeof value === "string" && /^\d+$/.test(value.trim())) value = Number(value);
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

export function evidenceForClaim(claim: string, grid: Grid): Evidence | null {
  const { rows } = grid;
  const columns = grid.columns.map(key);
  const words = new Set(key(claim).split("_"));
  if (!rows.length) return null;
  // A label audit with a single named channel should show the checked IDs
  // and the population checked, not a leaderboard of unrelated channels.
  const channel = columns.indexOf("channel");
  const campaigns = columns.indexOf("campaigns");
  const ids = columns.findIndex(c => c.endsWith("_like_ids"));
  if (channel >= 0 && campaigns >= 0 && ids >= 0 && /\bids?\b/i.test(claim)) {
    if (new Set(columns).size !== columns.length || columns.filter(c => c.endsWith("_like_ids")).length !== 1) return table;
    const terms = columns[ids].replace(/_like_ids$/, "").split("_or_");
    if (!terms.every(t => words.has(t))) return null;
    const scope = rows.filter(r => typeof r[channel] === "string" && words.has(key(String(r[channel]))));
    if (scope.length !== 1) return table;
    const [row] = scope;
    const all = count(row[campaigns]), hits = count(row[ids]);
    if (all == null || hits == null || hits > all) return table;
    const label = terms.map(t => t.length <= 3 ? t.toUpperCase() : t).join(" or ");
    return {kind: "counts", columns: ["Channel", "Campaigns", "IDs matching " + label],
      rows: [[row[channel], all, hits]]};
  }

  if (!/\b(?:cover(?:age|s|ed)?|match(?:es|ed)?|linked|tagged|with|have|has)\b/i.test(claim) ||
      !/\b(?:non[ -]?convert|not converted|unconverted)/i.test(claim)) return null;
  // Pair e.g. converted_with_order_campaign / not_converted_with_order_campaign.
  const positive = columns.indexOf("converted");
  const negative = columns.findIndex(c => /^(?:not_converted|non_?converted|non_?converters|unconverted)$/.test(c));
  const timeField = /^(?:day|week|month|quarter|year|period|date)(?:_start|_label)?$/;
  const period = columns.findIndex(c => timeField.test(c));
  if (positive < 0 || negative < 0 || period < 0 || rows.length > 12 ||
      new Set(columns).size !== columns.length) return table;
  const pairs = columns.filter(c => c.startsWith("converted_with_"))
    .map(c => c.slice("converted_with_".length))
    .filter(s => columns.includes(columns[negative] + "_with_" + s) &&
      s.split("_").some(t => t.length > 2 && (words.has(t) || words.has(t + "s"))));
  if (pairs.length !== 1 || columns.filter(c => timeField.test(c)).length !== 1) return table;
  const subject = pairs[0];
  const seen = new Set<string>();
  const cells: Cell[] = [];
  for (const row of rows) {
    const label = String(row[period] ?? "").trim();
    if (!label || seen.has(label)) return table;
    seen.add(label);
    for (const idx of [positive, negative]) {
      const total = count(row[idx]);
      const covered = count(row[columns.indexOf(columns[idx] + "_with_" + subject)]);
      if (total == null || covered == null || covered > total) return table;
      cells.push({period: label, group: idx === positive ? "Converted" : "Not converted", total, covered});
    }
  }
  return {kind: "coverage", cells, subject: subject.replaceAll("_", " ")};
}

export function coverageData(evidence: Extract<Evidence, {kind: "coverage"}>) {
  const values = evidence.cells.map(cell => {
    const share = cell.total ? cell.covered / cell.total : null;
    const percent = share == null ? "—" : share > 0 && share < 0.001 ? "<0.1%" :
      share < 1 && share > 0.999 ? ">99.9%" : formatPreciseNumber(share, {style:"percent", maximumFractionDigits:1}, "en-US");
    const counts = cell.total ? formatCount(cell.covered) + " of " + formatCount(cell.total) : "No sessions";
    return {...cell, share, percent, counts};
  });
  return {
    values,
    chart: {
      chartType: TYPE_TO_HINT["grouped-bar"],
      columns: ["Period", "Sessions", "Coverage (%)"],
      rows: values.filter(c => c.share != null).map(c => [c.period, c.group, c.share! * 100]),
    },
  };
}

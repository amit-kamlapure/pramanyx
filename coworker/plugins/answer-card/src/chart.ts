/**
 * How the card reads an answer's columns, as the app reads them. The card's chart is the app's own (`./web.js` →
 * `web/components/answer/ResultFigure`); until 2026-11-30 this file drew one of its own, a Vega view of the card's making
 * beside the app's, and the two drifted (labels on every bar, another box, other corners). What is left is the reading
 * the card's own words need: which columns are figures, and what a column is called.
 */
import { classifyColumns } from "@/components/charts/chartTypeInference";
import { cleanLabel } from "@/lib/format";

/** Which columns are numbers, as the app's chart classifies them: a warehouse hands a decimal back as text. */
export function numericColumns(columns: string[], rows: unknown[][]): boolean[] {
  const numeric = new Set(classifyColumns(columns, rows).numericIdxs);
  return columns.map((_, i) => numeric.has(i));
}

/** A column's name as the app reads it to a person: `total_gmv_eur` → "Total GMV Eur". */
export const labelOf = (column: string): string => cleanLabel(column);

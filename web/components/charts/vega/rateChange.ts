import { TYPE_TO_HINT } from "../chartTypeInference";
export interface RateChange {
  headline: string;
  summary: string;
  dimension: string;
  numerator: string;
  denominator: string;
  periods: string[];
  before: number;
  after: number;
  mix: number;
  within: number;
  change: number;
  drivers: {
    segment: string;
    before: number;
    after: number;
    previousCount: number;
    currentCount: number;
    previousBase: number;
    currentBase: number;
    rateEffect: number;
    mixEffect: number;
    contribution: number;
  }[];
}

/** Rate inputs are already expressed on a 0–100 scale. */
export function rateChangeData(change: RateChange, rates: boolean) {
  const group = change.dimension || "Group";
  return rates ? {
    chartType: TYPE_TO_HINT["grouped-bar"],
    columns: [group, "Period", "Rate (%)"],
    rows: change.drivers.flatMap(d => [
      [d.segment, "Earlier", d.before],
      [d.segment, "Later", d.after],
    ]),
  } : {
    chartType: TYPE_TO_HINT.bar,
    columns: [group, "Change (percentage points)"],
    rows: change.drivers.map(d => [d.segment, d.contribution]),
    columnUnits: { "Change (percentage points)": "pp" },
  };
}

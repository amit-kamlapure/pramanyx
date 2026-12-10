// @vitest-environment jsdom
/**
 * An answer's figures and exhibits read in the measure's unit, and a period written as a month is drawn at the month's
 * grain. Run 66d1a99a (2026-12-10, "Why did revenue change last month…"): its figure row read "65723.02 Revenue
 * increase" and "63278.21 Volume effect" under a headline in dollars, its one-record exhibit read "Value Effect
 * 2,444.81", and its trend's axis said "Oct 2026" seventeen times over two months written "October 2026" and
 * "November 2026". The rows below are that run's own.
 */
import { render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("@/components/charts/ResultChartCard", () => ({
  ResultChartCard: ({ title }: { title: string }) => <div data-testid="chart">{title}</div>,
}));

import { AnswerView } from "@/components/answer/AnswerView";
import { figureWords } from "@/components/FindingFigures";
import { resolveVegaSpec } from "@/components/charts/vega/resolveSpec";
import { EMPTY_ENVELOPE, type AnswerEnvelope } from "@/lib/answerEnvelope";
import { measureUnits } from "@/lib/columnUnits";
import { monthsAsDates } from "@/lib/format";

beforeAll(() => {
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: false, media: q, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  }));
});

const SPLIT_COLS = ["revenue_change", "growth_pct", "volume_effect", "value_effect", "volume_share_pct"];
const SPLIT_ROW = ["65723.02", "17.25", "63278.21", "2444.81", "96.3"];
/** What the server said of the split (`money_column_units`): the change and one effect, not the other. */
const SPLIT_UNITS = { revenue_change: "currency:USD", value_effect: "currency:USD" };

describe("a change of the measure is in the measure's unit", () => {
  it("gives each effect the currency its result is in, and leaves shares and rates alone", () => {
    const u = measureUnits(SPLIT_COLS, SPLIT_UNITS)!;
    expect(u.volume_effect).toBe("currency:USD");
    expect(u.value_effect).toBe("currency:USD");
    expect(u.growth_pct).toBeUndefined();
    expect(u.volume_share_pct).toBeUndefined();
  });

  it("guesses no currency where the result names none, or two", () => {
    expect(measureUnits(SPLIT_COLS, null)).toBeUndefined();
    const two = measureUnits(["a_change", "eur_total", "usd_total"], { eur_total: "currency:EUR", usd_total: "currency:USD" })!;
    expect(two.a_change).toBeUndefined();
    expect(measureUnits(["order_count_change", "revenue"], { revenue: "currency:USD" })!.order_count_change).toBeUndefined();
  });
});

describe("a figure written as a bare number reads in its column's unit", () => {
  const results = [{ columns: SPLIT_COLS, rows: [SPLIT_ROW], units: measureUnits(SPLIT_COLS, SPLIT_UNITS) }];

  it("is written as the cited result's column is", () => {
    expect(figureWords("65723.02", "Revenue increase", results)).toBe("$65,723.02");
    expect(figureWords("63278.21", "Volume effect", results)).toBe("$63,278.21");
  });

  it("leaves a figure already written as it is", () => {
    expect(figureWords("17.25%", "Revenue growth", results)).toBe("17.25%");
    expect(figureWords("$65.7K", "Revenue increase", results)).toBe("$65.7K");
  });

  it("reads one no result holds by its label, else as a number with separators", () => {
    // money by its label, to the cent, with the workspace's own symbol (none is set in a test)
    expect(figureWords("1200.5", "Revenue lost", [])).toMatch(/^\S*1,200\.50$/);
    expect(figureWords("7575", "Order items", [])).toBe("7,575");
  });
});

describe("the answer view draws them so", () => {
  const ANSWER: AnswerEnvelope = {
    ...EMPTY_ENVELOPE,
    headline: "Volume drove 96% of November's $65.7K revenue gain",
    body: "Higher order volume accounted for 96.3% of the gain while revenue per item was nearly flat (+0.6%).",
    figures: [{ label: "Revenue increase", value: "65723.02" }, { label: "Revenue growth", value: "17.25%" },
              { label: "Volume effect", value: "63278.21" }],
    exhibits: [{ claim: "Higher item volume accounted for 96.3% of the revenue increase.",
                 grid: { columns: SPLIT_COLS, rows: [SPLIT_ROW] },
                 chart: { chart_type: "auto", chart_config: { column_units: SPLIT_UNITS } }, caveats: [] }],
  };

  it("writes the figure row and the one-record exhibit in dollars", () => {
    render(<AnswerView answer={ANSWER} layout="full" />);
    const row = screen.getByTestId("answer-figures").textContent ?? "";
    expect(row).toContain("$65,723.02");
    expect(row).toContain("$63,278.21");
    expect(row).not.toContain("65723.02");
    expect(screen.getByTestId("exhibit-exhibit-1").textContent).toContain("$2,444.81");
  });
});

describe("a period written as a month is drawn at the month's grain", () => {
  const COLS = ["period", "revenue", "order_items", "revenue_per_order_item"];
  const ROWS = [["November 2026", "446682.48", "7575", "58.97"], ["October 2026", "380959.46", "6496", "58.65"]];

  it("reads the words as the month's first day", () => {
    expect(monthsAsDates(ROWS).map(r => r[0])).toEqual(["2026-11-01", "2026-10-01"]);
    expect(monthsAsDates([["Jeans", 1], ["Tops", 2]])).toEqual([["Jeans", 1], ["Tops", 2]]);
  });

  it("ticks once a month, in UTC, labelled by month", () => {
    const r = resolveVegaSpec({ columns: COLS, rows: ROWS, chartType: "auto" });
    const x = (r?.spec as { encoding?: { x?: Record<string, unknown> } })?.encoding?.x as
      { type: string; scale: { type: string }; axis: { format: string; tickCount: { interval: string } } };
    expect(x.type).toBe("temporal");
    expect(x.scale.type).toBe("utc");
    expect(x.axis.tickCount.interval).toBe("month");
    expect(x.axis.format).toBe("%b %Y");
  });
});

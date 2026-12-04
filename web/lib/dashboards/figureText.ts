/**
 * A figure drafted from a file, written as its statement says it is: money, a percent, or a plain number
 * (`pramanyx/dashboards/queries.py`, `Shown.format` and `Beside.format`).
 */
import { formatFigureNumber, formatPoints, formatWholeMoney, pct } from "@/lib/format";
import { effectiveCurrencySymbol } from "@/lib/orgSettings";
import { isPlainLook, writeNumber, type NumberLook } from "@/lib/dashboards/numberLook";

export function draftedFigure(value: number | null | undefined, format?: string, look: NumberLook | null = null): string {
  // a placed card's own look (dashboards v16, study R9): whole numbers stay whole unless it asks for compact
  if (look && !isPlainLook(look) && value !== null && value !== undefined && Number.isFinite(value)) {
    if (format === "money") return writeNumber(value, look, { prefix: effectiveCurrencySymbol() || "$", compact: false });
    if (format === "percent") return writeNumber(value * 100, look, { percent: true, compact: false });
    return writeNumber(value, look, { compact: false });
  }
  if (format === "money") return formatWholeMoney(value, effectiveCurrencySymbol() || "$");
  if (format === "percent") return pct(value, 1);
  return formatFigureNumber(value);
}

/** A figure's words as the platform writes one: its value, and — for a series over time — its change on the period before,
 *  with that period's own value ("+51.3% · Prior week 2,337"). One home, so a figure reads the same on a canvas, in an
 *  answer and in a custom app (2026-12-02, the user: "Two different Figure modules on the same app?"). */
export function figureWords(f: { value: number | null; format?: string; prior?: { value: number | null; period: string } | null }):
  { value: string; sub: string } {
  const value = draftedFigure(f.value, f.format);
  const p = f.prior;
  if (!p || p.value === null || p.value === undefined || f.value === null) return { value, sub: "" };
  const change = p.value !== 0 ? (f.value - p.value) / Math.abs(p.value) : null;
  // a share moves in points ("+1.8 pts"), as the platform writes a rate's change everywhere; anything else in percent
  const moved = f.format === "percent" ? `${formatPoints(p.value, f.value)} · `
    : change === null ? "" : `${change >= 0 ? "+" : "−"}${pct(Math.abs(change), 1)} · `;
  // a scenario read against its baseline says so ("+4.0% · Baseline $412,300"), not a period before it
  return { value, sub: `${moved}${p.period === "baseline" ? "Baseline" : `Prior ${p.period}`} ${draftedFigure(p.value, f.format)}` };
}

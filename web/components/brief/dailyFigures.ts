import type { DailyFigure, RangeMeasuresResponse } from "@/lib/api";
import { formatFigure, formatVariance } from "@/lib/format";
import { ownFigures } from "@/lib/dashboards/figures";

export function amount(f: DailyFigure, field: "current" | "previous") {
  if (Intl.supportedValuesOf("currency").includes(f.unit)) {
    return formatFigure(f[field], { format: "currency", currency: f.unit, decimals: 2 });
  }
  return f[`${field}_text`] || formatFigure(f[field], undefined, f.unit);
}

// Keep incomplete periods, historical anchors and non-comparable changes out of headlines.
export function dailyFigures(read: RangeMeasuresResponse, leadMetric?: string): DailyFigure[] {
  const period = read.period;
  if (period.no_data || period.unreachable || period.preset !== "yesterday") return [];
  const { measured } = ownFigures(period);
  const first = measured.find(m => m.current != null && leadMetric && m.metric === leadMetric)
    ?? measured.find(m => m.current != null);
  const rows = first ? [first, ...measured.filter(m => m !== first)].map(m => ({
    ...m, id: m.metric, label: m.name, series: [],
    previous: m.current_partial || m.previous_partial ? null : m.previous,
    why: m.current_partial || m.previous_partial || "",
    current_text: m.current_text ?? null, previous_text: m.previous_text ?? null,
  })) : read.daily?.figures ?? [];
  return rows.filter(f => f.current != null).map(f =>
    period.compare_withheld || f.equal_age?.equal === false || f.status !== "final"
      ? { ...f, previous: null, rel: null, series: [] } : f);
}

export function headline(f: DailyFigure) {
  if (f.rel == null || f.previous == null || f.previous <= 0 || f.current == null || f.current < 0)
    return `${f.label} · ${amount(f, "current")}`;
  if (f.current === f.previous) return `${f.label} unchanged at ${amount(f, "current")}`;
  const size = Math.abs(f.rel) < 0.0005 ? "less than 0.1%" : formatVariance(Math.abs(f.rel)).slice(1);
  return `${f.label} ${f.rel > 0 ? "up" : "down"} ${size} to ${amount(f, "current")}`;
}

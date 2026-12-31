"use client";

import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { formatPreciseNumber } from "@/lib/format";
import { AnswerChartCard } from "@/components/answer/AnswerChartCard";
import { rateChangeData, type RateChange } from "./rateChange";

const fmt = (n: number) => formatPreciseNumber(n, { maximumFractionDigits: 2 }, "en-US");
const day = (s: string) => new Date(s).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

export function RateChangeView({ change, showSummary = true }: { change: RateChange; showSummary?: boolean }) {
  const [rates, setRates] = useState(false);
  const chart = useMemo(() => rateChangeData(change, rates), [change, rates]);
  const [a, b, c, d] = change.periods.map(day);
  const rows = change.drivers;
  const total = (k: "previousCount" | "previousBase" | "currentCount" | "currentBase") => fmt(rows.reduce((n, r) => n + r[k], 0));
  return <section aria-label="What changed" style={{ minWidth: 0, marginBlock: 12, lineHeight: 1.55 }}>
    {showSummary && <p style={{ marginBottom: 10 }}>{change.summary}</p>}
    <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>
      {a} – {b} · {total("previousCount")} / {total("previousBase")} &nbsp; → &nbsp;
      {c} – {d} · {total("currentCount")} / {total("currentBase")} ({change.numerator} / {change.denominator})
    </div>
    <div style={{ display: "flex", alignItems: "center", gap: 6, marginBlock: 13, flexWrap: "wrap" }}>
      <Button size="xs" variant="secondary" aria-pressed={!rates} onClick={() => setRates(false)}>Contribution</Button>
      <Button size="xs" variant="secondary" aria-pressed={rates} onClick={() => setRates(true)}>Compare rates</Button>
    </div>
    <div style={{ maxHeight: 420, overflow: "auto" }}>
      <AnswerChartCard target="rate-change" key={chart.chartType} {...chart} defaultShowLabels
        title={rates ? "Rate by period" : "Contribution to change"} />
    </div>
    <div className="aug-fs-sm" style={{ marginBlock: 10 }}>
      Within groups <strong>{fmt(change.within)} pp</strong> &nbsp; · &nbsp; Mix <strong>{fmt(change.mix)} pp</strong>
      &nbsp; · &nbsp; Total <strong>{fmt(change.change)} pp</strong>
    </div>
    <details className="aug-fs-sm">
      <summary style={{ cursor: "pointer" }}>Check the numbers by {change.dimension}</summary>
      <div style={{ overflowX: "auto" }}>
        <table style={{ textAlign: "right", width: "100%", fontVariantNumeric: "tabular-nums" }}>
          <thead><tr><th style={{ textAlign: "left" }}>{change.dimension}</th><th>Earlier</th><th>Later</th><th>Rate (pp)</th><th>Mix (pp)</th><th>Contribution (pp)</th></tr></thead>
          <tbody>{rows.map(r => <tr key={r.segment}><td style={{ textAlign: "left" }}>{r.segment}</td>
            <td>{fmt(r.previousCount)} / {fmt(r.previousBase)}</td><td>{fmt(r.currentCount)} / {fmt(r.currentBase)}</td>
            <td>{fmt(r.rateEffect)}</td><td>{fmt(r.mixEffect)}</td><td>{fmt(r.contribution)}</td></tr>)}</tbody>
        </table>
      </div>
      <p>Each rate change is weighted by the group’s average share over both periods. Each change in share is weighted by the group’s average rate. Figures are rounded.</p>
    </details>
  </section>;
}

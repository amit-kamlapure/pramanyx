"use client";

import { useState } from "react";
import type { DailyFigure, RangeMeasuresResponse } from "@/lib/api";
import { formatVariance, utcDayWords } from "@/lib/format";
import { amount, headline } from "./dailyFigures";
import { Button } from "@/components/ui/button";
import { Sparkline } from "./Sparkline";
import styles from "./DailyFront.module.css";

export function DailyFront({ read, rows, openGuide }: {
  read: RangeMeasuresResponse; rows: DailyFigure[]; openGuide?: () => void;
}) {
  const [picked, pick] = useState("");
  const { daily, period } = read;
  const lead = rows.find(f => f.id === picked) ?? rows[0];
  const others = rows.filter(f => f !== lead);
  const series = lead.series;
  const trend = series.length > 1 && series.every(p => p.value != null);
  const lowest = trend && series.length > 2 && series.slice(0, -1).every(p => p.value! > lead.current!);
  const highest = trend && series.length > 2 && series.slice(0, -1).every(p => p.value! < lead.current!);
  const day = utcDayWords(period.start);
  const before = utcDayWords(period.previous_start);
  return (
    <section aria-label="Daily briefing" className={styles.paper}>
      <div className={styles.mast}>
        <strong>Daily briefing</strong>
        <span>{utcDayWords(period.as_of)} {period.as_of.slice(0, 4)}</span>
        <span>{daily ? `${daily.published ? "Published" : "Draft"} guide · v${daily.version}` : "Approved metrics"}</span>
      </div>
      {daily?.business && <p className="aug-fs-sm">{daily.business}</p>}
      <div className={styles.columns}>
        <div aria-live="polite">
          <div className="aug-label">{period.data_ended ? "Historical data" : "In focus"} · {day}</div>
          <h2 className="aug-fs-display">{headline(lead)}</h2>
          {lead.previous != null && <p>It was <strong>{amount(lead, "previous")}</strong> on {before}.
            {(lowest || highest) && ` This is the ${lowest ? "lowest" : "highest"} reading for this weekday in ${series.length} weeks.`}</p>}
          {lead.status !== "final" && <p>Preliminary figures may change.</p>}
          {(period.compare_withheld || lead.equal_age?.why) && <p>{period.compare_withheld || lead.equal_age?.why}</p>}
          {trend && <figure className={styles.graph}>
            <Sparkline values={series.map(p => p.value!)} width={300} height={76} color="var(--blue4)" showDot={false} />
            <figcaption className="aug-fs-xs">{utcDayWords(series[0].start)} – {day} · Same weekday over {series.length} weeks</figcaption>
          </figure>}
          {lead.why && <p className="aug-fs-sm">{lead.why}</p>}
          {daily && openGuide && <Button size="sm" variant="outline" onClick={openGuide}>View sources and definitions</Button>}
        </div>
        {others.length > 0 && <div>
          <div className="aug-label">In brief · {day}{rows.some(f => f.previous != null) && ` vs ${before}`}</div>
          {others.slice(0, 5).map(f => (
            <Button variant="ghost" style={{ justifyContent: "space-between" }} key={f.id} className={styles.story} onClick={() => pick(f.id)}
              aria-label={`Focus on ${f.label}`}>
              <span>{f.label}<br /><strong>{amount(f, "current")}</strong>
                {f.previous != null ? ` from ${amount(f, "previous")}` : f.status !== "final" ? " · preliminary" : ""}</span>
              <span>{f.rel != null && f.previous != null && f.previous > 0 ? formatVariance(f.rel) : ""}</span>
            </Button>
          ))}
        </div>}
      </div>
      {daily?.missing.map(m => <p key={m.id}>{m.label} unavailable · {m.reason}</p>)}
      {!!daily?.notes.length && <details className="aug-fs-sm"><summary>How to read these figures</summary>
        {daily.notes.map((note, i) => <p key={i}>{note}</p>)}</details>}
    </section>
  );
}

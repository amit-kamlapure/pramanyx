"use client";

import { useState } from "react";

import { Chip, MUTED, NUM, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import type { BriefingRangeBlock, HealthStatus } from "@/lib/api";
import { figureWords } from "@/lib/dashboards/ledger";
import { formatCount } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";
import { requestTab } from "@/lib/navigate";

export function ScorecardLink({ connectionId }: { connectionId: string }) {
  if (!connectionId) return null;
  return (
    <a className="aug-fs-sm" href={`/?tab=health&conn=${encodeURIComponent(connectionId)}`}
      title="Runs every targeted metric on this connection without the Briefing date filter"
      onClick={e => {
        if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        requestTab("health", { conn: connectionId });
      }}>
      Full Scorecard
    </a>
  );
}

const ORDER: HealthStatus[] = ["red", "yellow", "unknown", "green"];
const WORDS = { red: "off target", yellow: "warning", unknown: "not scored", green: "on target" };
const TONE = { red: "down", yellow: "amber", unknown: "plain", green: "up" } as const;

/** Only the range's own measures. Older monthly readings can have a target without a server verdict. */
export function BriefTargets({ block, connectionId, failed }: {
  block: BriefingRangeBlock | null; connectionId: string; failed: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const rows = (block?.no_data || block?.unreachable ? [] : block?.measured ?? []).flatMap(m => {
    const value = m.held_to?.value ?? m.target;
    if (value == null) return [];
    const status: HealthStatus = m.current == null ? "unknown" : m.held_to?.status ?? "unknown";
    const direction = m.held_to?.direction;
    const sign = direction === "higher" ? "≥ " : direction === "lower" ? "≤ " : m.held_to ? "≈ " : "";
    return [{ m, status, aim: sign + figureWords(value, m.unit) }];
  }).sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status));
  const preview = rows.filter(r => r.status !== "green").slice(0, 3);
  const summary = ORDER.map(status => {
    const n = rows.filter(r => r.status === status).length;
    const label = status === "yellow" && n !== 1 ? "warnings" : WORDS[status];
    return n ? `${formatCount(n)} ${label}` : "";
  }).filter(Boolean).join(" · ");

  return (
    <section aria-label="Targets" className="aug-fs-sm" style={{ marginTop: 12, color: "var(--t2)" }}>
      <div style={ROW}>
        <strong>Targets</strong>
        {summary ? <>
          <span style={MUTED}>{block?.covers}</span>
          <span style={NUM}>{summary}</span>
          {rows.length > preview.length && (
            <Button size="xs" variant="secondary" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
              {expanded ? "Show less" : `All targets (${formatCount(rows.length)})`}
            </Button>
          )}
        </> : failed || block?.unreachable ? <span style={MUTED}>Target results unavailable.</span>
          : block && <span style={MUTED}>No targets measured for this range.</span>}
        <span style={{ marginLeft: "auto" }}><ScorecardLink connectionId={connectionId} /></span>
      </div>
      {withUniqueKeys(expanded ? rows : preview, r => r.m.metric || r.m.name).map(([key, { m, status, aim }]) => (
        <div key={key} style={{ ...ROW, ...NUM, paddingTop: 6 }}>
          <Chip tone={TONE[status]}>{WORDS[status]}</Chip>
          <span>{m.name}</span>
          <strong>{m.current == null ? "—" : m.current_text || figureWords(m.current, m.unit)}</strong>
          <span style={MUTED}>Target {aim}</span>
          {m.status !== "final" && <span style={MUTED}>{m.status === "to_date" ? "So far" : "Provisional"}</span>}
        </div>
      ))}
    </section>
  );
}

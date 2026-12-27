"use client";
import { usePublishedRead } from "./PublishedVisuals";

/**
 * The dashboard a person opens on (ROADMAP §6 item 43; asked 2026-10-05): the connection's approved
 * metrics, measured for a period — this range, its comparison, the change, a year earlier and
 * whether each figure has settled. It is the Briefing's own measured table, read without writing
 * a Briefing: no model call. A metric's name opens it in its own row (`MetricsLedger`).
 *
 * It belongs to the connection, not to the person, so it is not in "Your dashboards" and cannot be
 * arranged or retired. A person's own dashboards sit beside it, as before.
 */
import { useMemo } from "react";

import type { RangeChoice } from "@/components/brief/BriefRange";
import { Chip, MUTED } from "@/components/clarity/kit";
import { useCut } from "@/components/dashboards/LedgerParts";
import { MetricsLedger, type LedgerOptions } from "@/components/dashboards/MetricsLedger";
import { PeriodPicker, choiceName } from "@/components/dashboards/PeriodPicker";
import { Absent, Gate, useLoad } from "@/components/record/kit";
import { Button } from "@/components/ui/button";
import { ChromeFacts, ChromeToolbar, useInShell } from "@/components/shell/PageChrome";
import { Freshness } from "@/components/ui/freshness";
import { Loading } from "@/components/ui/states";
import { measureRange, type BriefingRange, type BriefingRangeBlock, type DashboardRange } from "@/lib/api";
import { periodShort } from "@/lib/dashboards/figures";
import { formatDateTime, relTime } from "@/lib/format";

/** The strip's id for it. No dashboard a person keeps can carry it. */
export const METRICS_DASHBOARD = "::metrics";

/** The period as the picker says it: its words, and whether every figure in it has settled. */
function showing(block: BriefingRangeBlock): DashboardRange {
  const statuses = new Set(block.measured.map(m => m.status));
  const status = block.under_way || statuses.has("to_date") ? "to_date"
    : statuses.has("provisional") ? "provisional" : "final";
  return {
    status, preset: block.preset, start: block.start, last_day: block.last_day, covers: block.covers,
    as_of: block.as_of, lag_days: block.lag_days, still_moving: block.still_moving,
  };
}

export function MetricsDashboard({ connectionId, schema, value, onChange, inline = false, fixed = null, only = null, options, focus }: {
  connectionId: string;
  schema?: string;
  value: RangeChoice;
  onChange: (c: RangeChoice) => void;
  /** Placed on a canvas as a module (2026-12-03): its picker and facts in its own box, never in the page's chrome. */
  inline?: boolean;
  /** Its period held by the canvas (two of its days), so it shows no picker of its own. */
  fixed?: BriefingRange | null;
  /** The metrics it lists, by name; null, every approved one. */
  only?: string[] | null;
  options?: LedgerOptions;
  /** The canvas's filters, cutting every figure the engine can cut (`useCut`). */
  focus?: unknown[];
}) {
  const range: BriefingRange | null = fixed ?? (value.preset === "standing" ? null : value);
  const rangeKey = JSON.stringify(range);
  const checked = usePublishedRead();
  const load = useLoad(
    () => (range ? checked(() => measureRange(connectionId, range, schema)) : Promise.resolve(null)),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the range is read through its key
    [connectionId, schema, rangeKey, checked]);
  // A new period is being read while the one before it is still on screen: said once, under the
  // picker (the user, 2026-10-08: one indicator), and the table it is about to replace is dimmed,
  // so nobody reads the old figures as the new period's. The first read has no table yet; the
  // gate below says it is loading, in the same place.
  const reading = load.loading && !!range;

  const block = !reading && load.data ? load.data.period : null;
  // the metrics a module lists, and the canvas's filters cutting them
  const chosen = useMemo(() => {
    const p = load.data?.period;
    if (!p || !only) return p ?? null;
    const keep = new Set(only);
    return { ...p, measured: p.measured.filter(m => keep.has(m.metric)), unmeasured: p.unmeasured.filter(u => !u.metric || keep.has(u.metric)) };
  }, [load.data, only]);
  const cut = useCut(connectionId, chosen, focus);
  const inShell = useInShell() && !inline;
  const picker = fixed ? null : (
    <PeriodPicker value={value} onChange={onChange} reading={reading}
      showing={load.data && !reading ? showing(load.data.period) : null} />
  );
  const measuredFor = block && (
    <span data-testid="metrics-period" style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
      <Chip title={`Measured for ${block.covers}`}>{periodShort(block.start, block.end, block.period) || block.covers}</Chip>
      <Chip title={`Against ${block.compared_with}`}>
        {`vs ${periodShort(block.previous_start, block.previous_end, block.period) || block.compared_with}`}
      </Chip>
      {block.lag_days > 1 && (
        <Chip tone="amber" testId="metrics-lag" title={block.settling?.kind === "rewrites" || block.settling?.kind === "moving" ? block.settling.says : block.lag_source === "beyond_horizon"
          ? `${block.still_moving.join(", ") || "A table"} ${block.still_moving.length > 1 ? "were" : "was"} still changing ${block.lag_days - 1} days after a day ended, so recent figures may still move`
          : "Newer days may still change"}>
          {`data ${block.lag_days} days behind`}
        </Chip>
      )}
      {/* Cached or live, said as every figure says it (2026-11-10, ROADMAP §6 item 64): read just now, or kept from the
          Briefing's own measure — with the time in UTC, and how long ago on hover. */}
      <span className="aug-fs-sm" data-testid="metrics-measured-at" style={MUTED}
        title={load.data!.measured_at ? `${formatDateTime(load.data!.measured_at)} · ${relTime(load.data!.measured_at)} ago` : undefined}>
        <Freshness state={load.data!.from_briefing ? "cached" : "live"} at={load.data!.measured_at}
          verb={load.data!.from_briefing ? "as the Briefing measured it," : "measured"} />
      </span>
    </span>
  );
  return (
    <div data-testid="metrics-dashboard">
      {/* The bar (the mockup's): the period, what it is against, how far behind the data is read, when it was measured.
          Inside the app the period goes to the shell's toolbar row and the rest beside the title (2026-11-10, ROADMAP §6
          item 64); outside it, one row. */}
      {inShell ? (
        <>
          <ChromeToolbar><div className="aug-toolbar-tools">{picker}</div></ChromeToolbar>
          {measuredFor && <ChromeFacts>{measuredFor}</ChromeFacts>}
        </>
      ) : (
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 14 }}>
          {picker}
          {measuredFor}
        </div>
      )}
      {block?.edge_note && (
        <div className="aug-fs-sm" data-testid="metrics-edge-note" style={{ color: "var(--t2)", margin: "-6px 0 12px" }}>{block.edge_note}</div>
      )}
      {reading && load.data !== null && (
        <Loading what={`the metrics for ${choiceName(value)}`} style={{ padding: "12px 0" }} />
      )}
      {!range ? (
        <Absent>“As written” is for cards. A metric is measured for a period — pick one above.</Absent>
      ) : (
        <div data-testid="metrics-body" aria-busy={reading || undefined}
          style={{ opacity: reading ? 0.45 : 1, transition: "opacity 120ms ease-out", pointerEvents: reading ? "none" : undefined }}>
          <Gate load={load} what={`the metrics for ${choiceName(value)}`}>
            {d => d?.period.unreachable ? (
              // Said of the data, never as a metric waiting on a person (LuxExperience, 2026-10-23: a Postgres
              // that was down showed as "1 approved metric can't be measured · Set their dates", and the user
              // approved a metric to clear it).
              <div data-testid="metrics-unreachable" style={{ display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap" }}>
                <Absent>
                  {`The data could not be reached, so nothing was measured — ${d.period.unreachable}. `}
                  No metric needs anything from you; the figures are read again when the data answers.
                </Absent>
                <Button size="xs" variant="secondary" onClick={load.reload}>Try again</Button>
              </div>
            ) : (d && (d.period.measured.length > 0 || d.period.unmeasured.length > 0)
              ? (cut.reading || !cut.block ? <Loading what="the figures, cut by the canvas's filters" style={{ padding: "12px 0" }} />
                : <MetricsLedger connectionId={connectionId} schema={schema} block={cut.block}
                  options={options ? { ...options, focus, whole: cut.whole,
                    cutWords: focus?.length ? (cut.problem ? `Not cut by the canvas's filters: ${cut.problem}` : "Cut by the canvas's filters. Each trend, usual range and expected band is still the whole's.") : undefined } : undefined} />)
              : <Absent>No approved metric is on this connection yet. Approve one in the Semantic Layer and it is measured here.</Absent>)}
          </Gate>
        </div>
      )}
    </div>
  );
}

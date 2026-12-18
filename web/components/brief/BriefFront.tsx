"use client";

/**
 * The Briefing's front (2026-11-10, ROADMAP §6 item 64 — the user: "lead figure, then ranked evidence"): one figure for
 * the range, as large as the page's figures get, then the evidence ranked — every approved metric by the size of its
 * change, what the platform has recorded lately, and what waits on a person — and only then the written edition, as it
 * was. Nothing here is written by a model:
 *
 *   · the figures are the Briefing's own measured table for the range (`measureRange`, the read the Metrics dashboard
 *     makes — a cached measure says so, with when it was measured);
 *   · the trends and the queue are the desk's (`getBriefingDesk`): what the Record and the metric registry already
 *     hold — no warehouse query, no model call.
 *
 * A read that fails says so in its place, and a store the desk could not read is named — never an empty table that
 * reads as "nothing happened".
 */
import { useExperience } from "@/lib/profiles";
import { useEffect, useMemo, useState } from "react";

import { Chip } from "@/components/clarity/kit";
import { BriefTargets } from "@/components/brief/BriefTargets";
import { byReason } from "@/components/brief/BriefRange";
import { openDeskAction } from "@/components/brief/BriefPaper";
import { Button } from "@/components/ui/button";
import { ChromeStatus } from "@/components/shell/PageChrome";
import { Freshness } from "@/components/ui/freshness";
import {
  getBriefingDesk, measureRange,
  type BriefingDesk, type BriefingRange, type BriefingRangeBlock, type BriefingRangeMeasure, type DeskItem, type RangeMeasuresResponse,
} from "@/lib/api";
import { ownFigures, periodShort } from "@/lib/dashboards/figures";
import { countNoun, formatCount, formatMetricValue, formatVariance, utcDayWords } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";

const STATUS: Record<BriefingRangeMeasure["status"], { label: string; tone?: "amber" }> = {
  final: { label: "Final" }, provisional: { label: "Provisional", tone: "amber" }, to_date: { label: "So far", tone: "amber" },
};
const KIND: Record<string, string> = {
  answer: "Answer", inquiry: "Question", disagree: "Dispute", lag: "Data lag", metric: "Metric", unmeasured: "Not measured",
  undated: "No date", waiting: "Waiting for data", proposed_run: "Proposed deep analysis", proposed_metric: "Proposed metric",
};

const TH: React.CSSProperties = { textAlign: "left", fontWeight: 500, color: "var(--t3)", padding: "4px 12px 6px 0",
  borderBottom: "1px solid var(--b1)", whiteSpace: "nowrap" };
const TD: React.CSSProperties = { padding: "7px 12px 7px 0", borderBottom: "1px solid var(--b0)", verticalAlign: "top", color: "var(--t2)" };
const NUM: React.CSSProperties = { textAlign: "right", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" };
const HEAD: React.CSSProperties = { display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap", margin: "0 0 8px" };

/** One part of the front, framed as the mockup frames its widgets: a head (its name, what it is, its badges at the
 *  right), then what it holds. Its surface on the ground frames it, no edge (2026-11-20, borders are the exception). */
function Part({ title, kind, badges, children, testid }: {
  title: string; kind?: React.ReactNode; badges?: React.ReactNode; children: React.ReactNode; testid?: string;
}) {
  return (
    <section data-testid={testid} style={{ borderRadius: "var(--r3)", background: "var(--bg-2)",
      padding: "12px 14px", margin: "12px 0 0" }}>
      <div style={HEAD}>
        <h2 className="aug-fs-ui" style={{ margin: 0, color: "var(--t1)", fontWeight: 600 }}>{title}</h2>
        {kind && <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>{kind}</span>}
        {badges && <span style={{ marginLeft: "auto", display: "inline-flex", alignItems: "center", gap: 8 }}>{badges}</span>}
      </div>
      {children}
    </section>
  );
}

/** The figure a measure shows: the server's own words for it, else the number. */
const shown = (m: BriefingRangeMeasure, which: "current" | "previous") =>
  (which === "current" ? m.current_text : m.previous_text) || formatMetricValue(m[which]);

/** The lead: the guide's first check's metric when it was measured, else the first measured. */
export function leadOf(measured: BriefingRangeMeasure[], leadMetric?: string): BriefingRangeMeasure | null {
  const usable = measured.filter(m => m.current != null);
  return usable.find(m => leadMetric && m.metric === leadMetric) ?? usable[0] ?? null;
}

/** Every measure but the lead, the largest change first; one not compared goes last, in the table's own order. */
export function rankedBy(measured: BriefingRangeMeasure[], lead: BriefingRangeMeasure | null): BriefingRangeMeasure[] {
  return measured.filter(m => m !== lead)
    .map((m, i) => ({ m, i }))
    .sort((a, b) => (b.m.rel == null ? -1 : Math.abs(b.m.rel)) - (a.m.rel == null ? -1 : Math.abs(a.m.rel)) || a.i - b.i)
    .map(x => x.m);
}

/** A successful range read lists each approved metric, even when its measurement failed.
 *  A missing value alone says nothing about approval or the dates the data covers. */
function missingFigures(block: BriefingRangeBlock, live: boolean, semantic: boolean): string {
  const range = block.covers || "this range";
  const through = block.data_through;
  if (block.no_data || (block.data_ended && through && through < block.start)) {
    const date = through && !block.unmeasured.some(u => u.data_ends === through || u.reason.includes(through)) ? ` Data ended on ${through}.` : "";
    return `No data for ${range}.${date} Choose an earlier range.`;
  }
  if (!block.measured.length && block.unmeasured.length && block.unmeasured.every(u => u.data_ends && u.data_ends < block.start)) {
    return `Metric data ends before ${range}. Choose an earlier range.`;
  }
  if (live && !block.measured.length && !block.unmeasured.length) {
    return `No approved metrics for ${range}.` + (semantic ? " Approve a metric in the Semantic Layer." : "");
  }
  return `No figures for ${range}.`;
}

export type FrontPart = "alert" | "short" | "lead" | "targets" | "ranked" | "desk";
const EVERY_PART: FrontPart[] = ["alert", "short", "lead", "targets", "ranked", "desk"];
export interface FrontReads {
  measures: { data: RangeMeasuresResponse | null; error?: string } | null;
  desk: { data: BriefingDesk | null; error?: string } | null;
}

/** The front's two reads — the range's measured table and the desk — made once per range. ``off`` makes neither
 *  (a canvas, or a Briefing that is turned off). */
export function useBriefFront(connectionId: string, range: BriefingRange, schema?: string, workspaceId?: string, off = false): FrontReads {
  const [measures, setMeasures] = useState<(FrontReads["measures"] & { scope: string }) | null>(null);
  const [desk, setDesk] = useState<(FrontReads["desk"] & { scope: string }) | null>(null);
  const scope = JSON.stringify([connectionId, schema, workspaceId, range]);

  useEffect(() => {
    if (off || !connectionId) return;
    let alive = true;
    setMeasures(null);
    setDesk(null);
    measureRange(connectionId, range, schema, workspaceId)
      .then(d => { if (alive) setMeasures({ scope, data: d }); })
      .catch(e => { if (alive) setMeasures({ scope, data: null, error: e instanceof Error ? e.message : "could not be read" }); });
    getBriefingDesk(connectionId, range, schema, workspaceId)
      .then(d => { if (alive) setDesk({ scope, data: d }); })
      .catch(e => { if (alive) setDesk({ scope, data: null, error: e instanceof Error ? e.message : "could not be read" }); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the range is read through its key
  }, [scope, off]);
  // Never paint a previous range’s figures or verdicts while the new read starts.
  return {
    measures: !off && measures?.scope === scope ? measures : null,
    desk: !off && desk?.scope === scope ? desk : null,
  };
}

export function BriefFront({ connectionId, schema, workspaceId, range, leadMetric }: {
  connectionId: string;
  schema?: string;
  workspaceId?: string;
  range: BriefingRange;
  /** The guide's first check's metric — the figure the guide puts first. */
  leadMetric?: string;
}) {
  const reads = useBriefFront(connectionId, range, schema, workspaceId);
  return <BriefFrontView reads={reads} connectionId={connectionId} leadMetric={leadMetric} />;
}

/** The front, drawn from reads already made. ``parts`` picks which of it to draw here (all of it by default): the
 *  edition page draws the alert above its opening, the measured table behind the business line's other view and the
 *  desk under the storylines. */
export function BriefFrontView({ reads, connectionId, leadMetric, parts = EVERY_PART }: {
  reads: FrontReads;
  connectionId: string;
  leadMetric?: string;
  parts?: FrontPart[];
}) {
  const { allows } = useExperience();
  const { measures, desk } = reads;
  const has = (p: FrontPart) => parts.includes(p);

  const period = measures?.data?.period;
  const block = useMemo(() => period ? ownFigures(period) : null, [period]);
  // The range and the one before in their short words ("5–11 Oct"), the long ones on hover.
  const now = block ? periodShort(block.start, block.end, block.period) || block.covers : "";
  const before = block ? periodShort(block.previous_start, block.previous_end, block.period) || block.compared_with : "";
  const lead = useMemo(() => leadOf(block?.measured ?? [], leadMetric), [block, leadMetric]);
  const ranked = useMemo(() => rankedBy(block?.measured ?? [], lead), [block, lead]);
  const waiting = desk?.data ? [...(desk.data.gaps?.items ?? []), ...(desk.data.decide?.items ?? [])] : [];
  const waitingMore = (desk?.data?.gaps?.more ?? 0) + (desk?.data?.decide?.more ?? 0);
  const disputes = waiting.filter(w => w.kind === "disagree").length;

  const trends = desk?.data?.trends;
  const unread = Object.entries(desk?.data?.unread ?? {});
  const recorded = trends ? trends.items.length + trends.more : 0;
  const pending = waiting.length + waitingMore;
  const moved = ranked.filter(m => m.rel != null && Math.abs(m.rel) >= 0.1).length;
  // A single comparison is already printed with its figure directly below.
  const summarize = !has("lead") || moved > 0 || recorded > 0 || pending > 0;
  const short = summarize && measures && desk && !measures.error && !desk.error ? [
    lead && lead.rel != null ? `${lead.name} ${formatVariance(lead.rel)} vs ${before}` : "",
    moved ? `${countNoun(moved, lead ? "other metric" : "metric")} moved 10% or more` : "",
    recorded ? `${countNoun(recorded, "answer or finding", "answers and findings")} in the last 30 days` : "",
    pending ? `${countNoun(pending, "gap or proposal", "gaps and proposals")} on this connection${disputes ? `, including ${countNoun(disputes, "dispute")}` : ""}` : "",
  ].filter(Boolean).join(" · ") : "";
  const freshness = <Freshness state={measures?.data?.from_briefing ? "cached" : "live"} at={measures?.data?.measured_at}
    verb={measures?.data?.from_briefing ? "as the Briefing measured it," : "measured"} />;
  const reasonsOnly = block && !block.unreachable && !block.measured.length && block.unmeasured.length > 0 && has("lead") && has("ranked");
  const missing = (block?.unmeasured ?? []).map(u => u.data_ends && !u.reason.includes(u.data_ends)
    ? { ...u, reason: `${u.reason} (data ends ${u.data_ends})` } : u);

  return (
    <div data-testid={parts === EVERY_PART ? "brief-front" : `brief-front-${parts.join("-")}`}>
      {has("alert") && <ChromeStatus>
        {desk?.data && <span>Desk read {utcDayWords(desk.data.as_of, true)} · no model call</span>}
        {block && block.lag_days > 1 && <span>Data read {countNoun(block.lag_days, "day")} behind</span>}
      </ChromeStatus>}
      {/* The range's honesty first, as the mockup opens: recent days still being redrawn are said before any figure. */}
      {has("alert") && block && block.lag_days > 1 && (
        <div role="status" data-testid="brief-redrawn" className="aug-fs-sm"
          style={{ background: "color-mix(in srgb, var(--amb3) 9%, transparent)",
            borderRadius: "var(--r3)", padding: "8px 12px", margin: "12px 0 0", color: "var(--t1)" }}>
          {block.settling?.says || `${block.still_moving.join(", ") || "Data"} can change for ${countNoun(block.lag_days - 1, "day")} after each day ends.`}
          {` · ${now} reflects a ${block.lag_days}-day lag.`}
        </div>
      )}
      {has("short") && short && (
        <Part title="In short" testid="brief-short-part">
          <p className="aug-fs-ui" data-testid="brief-short" style={{ margin: 0, color: "var(--t2)" }}>{short}</p>
        </Part>
      )}
      {/* the lead figure */}
      {has("lead") && <section data-testid="brief-lead" style={{ borderRadius: "var(--r3)", background: "var(--bg-2)",
        padding: "12px 14px", margin: "12px 0 0" }}>
        {measures === null ? (
          <p className="aug-fs-sm" style={{ color: "var(--t3)", margin: 0 }}>Measuring the range…</p>
        ) : measures.error || !block ? (
          <p className="aug-fs-sm" style={{ color: "var(--amb4)", margin: 0 }}>
            Could not read figures{measures.error ? ` — ${measures.error}` : "."}
          </p>
        ) : block.unreachable ? (
          <p className="aug-fs-sm" style={{ color: "var(--amb4)", margin: 0 }}>
            Could not measure {block.covers || "this range"} — {block.unreachable}
          </p>
        ) : !lead ? (
          <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>
            <div style={HEAD}>
              <strong>{missingFigures(block, measures.data?.from_briefing === false, allows("semantic"))}</strong>
              {reasonsOnly && freshness}
            </div>
            {reasonsOnly && byReason(missing).map(([reason, names]) => (
              <div key={reason} data-testid="brief-unmeasured-row">{names.join(", ")} — {reason}</div>
            ))}
          </div>
        ) : (
          <>
            <div className="aug-fs-chrome" style={{ color: "var(--t2)", display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <span style={{ color: "var(--t1)", fontWeight: 600 }}>{lead.name}</span>
              <span title={block?.covers}>· {now}</span>
              <Chip tone={STATUS[lead.status]?.tone} title={lead.current_partial || undefined}>{STATUS[lead.status]?.label ?? lead.status}</Chip>
            </div>
            <div style={{ display: "flex", alignItems: "baseline", gap: 14, flexWrap: "wrap", margin: "4px 0 2px" }}>
              <span data-testid="brief-lead-value" className="aug-fs-display"
                style={{ color: "var(--t1)", fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>{shown(lead, "current")}</span>
              {lead.rel != null ? (
                // The sign only, never a colour: a rise is good news for revenue and bad news for a return rate, and the
                // measure does not say which way is better.
                <span className="aug-fs-ui" style={{ color: "var(--t1)", fontVariantNumeric: "tabular-nums" }}>
                  {formatVariance(lead.rel)} <span style={{ color: "var(--t3)" }} title={block?.compared_with}>against {before} ({shown(lead, "previous")})</span>
                </span>
              ) : (
                <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>
                  not compared{block?.compare_withheld ? ` — ${block.compare_withheld}` : ""}
                </span>
              )}
            </div>
            {freshness}
          </>
        )}
      </section>}

      {has("targets") && connectionId && (
        <BriefTargets key={block?.key} block={block} connectionId={connectionId} failed={!!measures && !block} />
      )}

      {/* every other figure, the largest change first */}
      {has("ranked") && block && !reasonsOnly && (ranked.length > 0 || block.unmeasured.length > 0) && (
        <Part testid="brief-ranked" title={ranked.length ? "Metric changes" : "Not measured"}
          kind={ranked.length ? "Largest change first" : block.covers}
          badges={!lead || !has("lead") ? freshness : undefined}>
          <table className="aug-fs-sm" style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead>
              <tr>
                <th style={TH}>Metric</th>
                <th style={{ ...TH, textAlign: "right" }} title={block.covers}>{now}</th>
                <th style={{ ...TH, textAlign: "right" }} title={block.compared_with}>{before}</th>
                <th style={{ ...TH, textAlign: "right" }}>Change</th>
                <th style={TH}>State</th>
              </tr>
            </thead>
            <tbody>
              {withUniqueKeys(ranked, m => m.metric || m.name).map(([k, m]) => (
                <tr key={k} data-testid="brief-ranked-row">
                  <td style={{ ...TD, color: "var(--t1)" }}>{m.name}</td>
                  <td style={{ ...TD, ...NUM, color: "var(--t1)" }}>{m.current != null ? shown(m, "current") : "—"}</td>
                  <td style={{ ...TD, ...NUM }}>{m.previous != null ? shown(m, "previous") : "—"}</td>
                  <td style={{ ...TD, ...NUM, color: m.rel == null ? "var(--t3)" : "var(--t1)" }}>
                    {m.rel != null ? formatVariance(m.rel) : "not compared"}
                  </td>
                  <td style={TD}><Chip tone={STATUS[m.status]?.tone}>{STATUS[m.status]?.label ?? m.status}</Chip></td>
                </tr>
              ))}
              {withUniqueKeys(missing, u => u.metric || u.name).map(([k, u]) => (
                <tr key={`u-${k}`} data-testid="brief-unmeasured-row">
                  <td style={{ ...TD, color: "var(--t1)" }}>{u.name}</td>
                  <td colSpan={4} style={{ ...TD, color: "var(--t3)" }}>not measured — {u.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Part>
      )}

      {/* what the platform recorded lately, newest first, and what waits on a person — the desk's, never a model's */}
      {!has("desk") ? null : desk === null ? (
        <p className="aug-fs-sm" style={{ color: "var(--t3)", margin: "14px 0 0" }}>Reading the desk…</p>
      ) : desk.error ? (
        <p className="aug-fs-sm" style={{ color: "var(--amb4)", margin: "14px 0 0" }}>The desk could not be read — {desk.error}.</p>
      ) : desk.data && (
        <>
          {trends && recorded > 0 && <DeskTable title="Answers and findings" sub="Last 30 days" testid="brief-trends"
            items={trends.items} more={trends.more} connectionId={connectionId} />}
          {pending > 0 && <DeskTable title="Disputes, gaps and proposals" testid="brief-waiting"
            items={waiting} more={waitingMore} connectionId={connectionId} kinds />}
          {!recorded && !pending && trends && desk.data.gaps && desk.data.decide && !unread.length && (
            <p className="aug-fs-sm" style={{ color: "var(--t2)", margin: "12px 0 0" }}>
              No answers or findings in the last 30 days. No pending items.
            </p>
          )}
          {!unread.length && (!trends || !desk.data.gaps || !desk.data.decide) && (
            <p className="aug-fs-sm" style={{ color: "var(--amb4)" }}>Part of the desk could not be read.</p>
          )}
          {unread.map(([store, why]) => (
            <p key={store} className="aug-fs-xs" data-testid="brief-unread" style={{ color: "var(--t3)", margin: "4px 0 0" }}>
              Not read: {store} — {why}
            </p>
          ))}
          {!has("alert") && <div style={{ margin: "6px 0 0" }}>
            <Freshness state="live" at={desk.data.as_of} verb="desk read" />
          </div>}
        </>
      )}
    </div>
  );
}

function DeskTable({ title, sub, items, more, connectionId, testid, kinds }: {
  title: string; sub?: string; items: DeskItem[]; more: number; connectionId: string; testid: string;
  /** Draw each item's kind — the queue mixes disputes, gaps and proposals. */
  kinds?: boolean;
}) {
  const { ready, allows } = useExperience();
  return (
    <Part testid={testid} title={title} kind={sub}>
      <table className="aug-fs-sm" style={{ width: "100%", borderCollapse: "collapse" }}>
        <thead>
          <tr>
            <th style={TH}>{kinds ? "Issue" : "What was recorded"}</th>
            {kinds ? <th style={TH}>Kind</th> : <th style={TH}>State</th>}
            {!kinds && <th style={TH}>As of</th>}
            <th style={{ ...TH, textAlign: "right" }}>{kinds ? "Next step" : ""}</th>
          </tr>
        </thead>
        <tbody>
          {withUniqueKeys(items, it => `${it.kind}:${it.source.ref}:${it.title}`).map(([k, it]) => (
            <tr key={k}>
              <td style={TD} title={it.source.label}>
                <div style={{ color: "var(--t1)" }}>{it.title}</div>
                {it.text && <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>{it.text}</div>}
              </td>
              {kinds
                ? <td style={TD}>{KIND[it.kind] ?? it.kind.replace(/_/g, " ")}</td>
                : <td style={TD}>{it.status ? <Chip tone={it.status === "Provisional" ? "amber" : undefined}>{it.status}</Chip> : "—"}</td>}
              {!kinds && <td style={{ ...TD, whiteSpace: "nowrap" }}>{it.as_of || "—"}</td>}
              <td style={{ ...TD, textAlign: "right" }}>
                {it.action && ready && allows(it.action.kind === "inquiry" ? "record" : "semantic") && (
                  <Button size="xs" variant="outline" onClick={() => openDeskAction(it.action!, connectionId)}>{it.action.verb}</Button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {more > 0 && <p className="aug-fs-xs" style={{ color: "var(--t3)", margin: "4px 0 0" }}>{formatCount(more)} more on the desk, not shown here.</p>}
    </Part>
  );
}

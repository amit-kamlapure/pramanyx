"use client";

import { DeepAnalysisPage } from "@/components/pages/DeepAnalysisPage";
import { SENT_QUESTION } from "@/lib/typeRoles";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { useExperience } from "@/lib/profiles";
import { useOpenInQuery } from "@/lib/openInQuery";
import {
  objectLinkRender, useObjectKeyColumns, useObjectTitles,
} from "@/components/objects/objectColumnLinks";
import { ExportButton } from "@/components/ExportButton";
import { hideAskPanel } from "@/lib/askPanel";
import { openInApp } from "@/lib/addressOnce";
import { showRunFindings } from "@/lib/evidenceRun";
import { BriefDetails, BriefDetailBlock } from "@/components/brief/Brief";
import { CautionLine } from "@/components/chat/AnswerLead";
import { Button, menuRowStyle } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { ErrorState, Loading } from "@/components/ui/states";
import { answersDeep, UNCERTAIN_RESULT, type ChatTurn, type CompiledFrame } from "@/lib/chatTurn";
import { BACKEND_LABEL } from "@/lib/llmMeta";
import { validateQuery, annotateTable, proposeLearnedSkill, saveLearnedSkill, getGroundingContext, pinQueryToDashboard, type QueryValidation, type GroundingReceipt } from "@/lib/api";
import { KeepOnDashboard } from "@/components/dashboards/KeepOnDashboard";
import { InvestigationReportView, concludedAnswer, isConcluded } from "@/components/InvestigationReport";
import { AnswerChartScope } from "@/components/answer/AnswerChartCard";
import { AnswerView, type AnswerViewProps } from "@/components/answer/AnswerView";
import {
  ResultFigure, fmt, inferSourceTitle, sortRowsForDisplay,
} from "@/components/answer/ResultFigure";
import { AnswerReview } from "@/components/chat/AnswerReview";
import { AnswerFoot } from "@/components/chat/AnswerFoot";
import { TeamReadings } from "@/components/chat/TeamReadings";
import { CanvasChatDock } from "@/components/chat/CanvasChatDock";
import { AnswerFeedback } from "@/components/AnswerFeedback";
import { WhyThisNumber } from "@/components/WhyThisNumber";
import { answerOfTurn, type AnswerEnvelope, type MetricSource } from "@/lib/answerEnvelope";
import type { AnswerSource } from "@/lib/answerSources";
import { OverviewReportView } from "@/components/OverviewReport";
import { ThinkingTrace, latestThought, turnToTraceState } from "@/components/ThinkingTrace";
import { DelegationTrail } from "@/components/DelegationTrail";
import { withUniqueKeys } from "@/lib/listKeys";
import { Popover } from "radix-ui";
import { SqlView } from "@/components/query/SqlView";
import { formatSql } from "@/lib/query/format";


import { figureValue } from "@/components/FindingFigures";
import { PlanList } from "@/components/chat/PlanList";
import { ToolTrail } from "@/components/ToolTrail";
import { isDashboardProposal, ProposalCardById } from "@/components/ProposalCard";
import { approverName } from "@/lib/auth";
import { AnswerSources } from "@/components/chat/AnswerSources";
import { DashboardChangeCard } from "@/components/chat/DashboardChangeCard";
import { useHarness } from "@/components/chat/harnessLook";
import { deletePlaybookEntry, editPlaybookRecommendation, type PlaybookRef } from "@/lib/api";
import {
  type Gran,
  granFromName,
  detectGranularity,
  fmtDate,
  cleanLabel,
  formatCount,
} from "@/lib/format";
import {
  SHARE_COL,
  ORDINAL_COL,
  isNumeric,
  firstNonNull,
} from "@/components/charts/columnRoles";
import { isAdditiveMeasure } from "@/lib/measureKind";
import { Icon } from "@/components/ui/icon";
import { AnswerRecheck } from "@/components/AnswerRecheck";
import { SqlResultTable } from "@/components/AugTable";
import { Textarea } from "@/components/ui/textarea";

/** How a finished turn's time is said: "Completed in" a turn that answered, "Stopped after" one that failed. */
const endedIn = (turn: { status: string }) => (turn.status === "error" ? "Stopped after" : "Completed in");

// Format a wall-clock duration for the "Completed in …" line.
/** Open one built-in agent's page in Agent Ops — where its per-run budget is raised. The
 *  page shell follows the address on popstate, and the workspace reads `?agent=` once. */
function openAgentPage(agentId: string) {
  const u = new URL(window.location.href);
  u.searchParams.set("tab", "agentic-ops");
  u.searchParams.set("layer", "agents");
  u.searchParams.set("agent", agentId);
  window.history.pushState(null, "", u);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

function formatElapsed(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  const s = ms / 1000;
  if (s < 59.95) return `${s.toFixed(1)}s`;
  const seconds = Math.round(s);
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

// Moved to `answer/ResultFigure` with the figure itself; still read from here.
export { inferSourceTitle };

// ── Public types (re-imported by ChatPanel) ───────────────────────────────────
export interface SourcePanelData {
  findingId?: string;
  columns: string[];
  rows: unknown[][];        // already sorted for display
  sql: string | null;
  title: string;
  /** The answer it is the source of, when opened from an answer's foot: the panel then says why the number and how it
   *  was answered under the SQL. */
  turn?: ChatTurn;
}

// Column-role classification (DATE_COL / SHARE_COL / ORDINAL_COL / isNumeric /
// firstNonNull / …) now lives in @/components/charts/columnRoles (imported above),
// shared with the extracted <Chart> component.

// Date normalization, granularity detection, date/label formatting, and the
// Gran type now live in @/lib/format (imported above) — the single formatting home.


// ── Sort rows: date dims first (ISO-sort = chronological), then text dims A→Z ─
/** An answer's source as the Source panel shows it: its rows, sorted for reading, and the SQL that read them. None when it
 *  read no rows. The answer's foot opens it ("1 source", 2026-11-20). */
export function sourceOf(turn: ChatTurn): SourcePanelData | null {
  if (!turn.columns.length) return null;
  const team = turn.route?.engine === "team" || answerOfTurn(turn).provenance.path.engine === "team";
  return { columns: turn.columns, rows: team ? turn.rows : sortRowsForDisplay(turn.columns, turn.rows, turn.sql), sql: turn.sql,
           title: team ? "Team readings" : inferSourceTitle(turn.columns, turn.rows), turn };
}


/** A source table's cell: the full figure, as a result table reads it — "7,027", never "7.0K". The
 *  source panel is where a reader checks a number against the answer, so it does not round one
 *  (2026-10-02: Q1's 7,027 units opened as "7.0K"). Dates read at their grain. */
function sourceCell(col: string, val: unknown, gran?: Gran): string {
  if (val === null || val === "NULL") return "—";
  const s = String(val);
  if (/^\d{4}-\d{2}-\d{2}/.test(s)) return fmtDate(s, gran ?? granFromName(col) ?? "day");
  return figureValue(col, val);
}


// ── Data summary ──────────────────────────────────────────────────────────────
// Computes a 1-2 sentence actionable insight from the result rows.
// Pure computation — no LLM call, zero latency.
function computeSummary(columns: string[], rows: unknown[][], sql?: string | null): string | null {
  if (!rows.length || !columns.length) return null;
  const n = rows.length;

  const numIdx = columns.findIndex(
    (c, i) => !ORDINAL_COL.test(c) && rows.slice(0, 5).every((r) => isNumeric((r as unknown[])[i]))
  );
  const catIdx = columns.findIndex(
    (c, i) => i !== numIdx && !isNumeric(firstNonNull(rows, i)) && !ORDINAL_COL.test(c)
  );
  const cat2Idx = columns.findIndex(
    (c, i) => i !== numIdx && i !== catIdx && !isNumeric(firstNonNull(rows, i)) && !ORDINAL_COL.test(c)
  );

  if (numIdx === -1) {
    return n === 1 ? "1 result." : `${formatCount(n)} rows returned.`;
  }

  const numCol = columns[numIdx];
  const isShare = SHARE_COL.test(numCol) &&
    rows.slice(0, 5).every((r) => { const v = Number((r as unknown[])[numIdx]); return !isNaN(v) && v <= 1; });
  const fmtVal = (v: number) => fmt(numCol, v);

  if (n === 1) {
    const label = catIdx >= 0 ? String((rows[0] as unknown[])[catIdx]) : cleanLabel(numCol);
    return `${label}: ${fmtVal(Number((rows[0] as unknown[])[numIdx]))}`;
  }

  // No non-numeric category. If a TIME axis is present (including a numeric year/
  // quarter), this is a SERIES — describe first→last and the net change, never SUM a
  // level metric across periods ("3.8K total across 5 rows" for annual net sales is
  // meaningless; fiscal_year is the time axis, not a category to total). A plain
  // numeric list with no time axis still gets a total.
  if (catIdx < 0) {
    const timeIdx = columns.findIndex((c, i) => i !== numIdx && granFromName(c) !== null);
    if (timeIdx >= 0 && n >= 2) {
      const seq = [...rows].sort((a, b) => {
        const av = (a as unknown[])[timeIdx], bv = (b as unknown[])[timeIdx];
        const an = Number(av), bn = Number(bv);
        return (!isNaN(an) && !isNaN(bn))
          ? an - bn
          : String(av ?? "") < String(bv ?? "") ? -1 : String(av ?? "") > String(bv ?? "") ? 1 : 0;
      });
      const fv = Number((seq[0] as unknown[])[numIdx]);
      const lv = Number((seq[n - 1] as unknown[])[numIdx]);
      const fp = String((seq[0] as unknown[])[timeIdx]);
      const lp = String((seq[n - 1] as unknown[])[timeIdx]);
      if (!isNaN(fv) && !isNaN(lv)) {
        const label = cleanLabel(numCol);
        if (isShare) return `${label}: ${fmtVal(fv)} (${fp}) → ${fmtVal(lv)} (${lp}).`;
        const pct = fv ? Math.round(((lv - fv) / Math.abs(fv)) * 100) : 0;
        const chg = pct === 0 ? "flat" : pct > 0 ? `+${pct}%` : `${pct}%`;
        return `${label}: ${fmtVal(fv)} (${fp}) → ${fmtVal(lv)} (${lp}), ${chg} over ${n} periods.`;
      }
    }
    const nums = rows.map((r) => Number((r as unknown[])[numIdx])).filter((v) => !isNaN(v));
    const total = nums.reduce((a, b) => a + b, 0);
    return isShare ? `avg ${fmtVal(total / nums.length)}` : `${fmtVal(total)} total across ${n} rows.`;
  }

  // Additivity gate: share-of-total / concentration is ONLY valid for an ADDITIVE measure
  // (revenue, counts). For a NON-ADDITIVE one (an average/rate/ratio — e.g. AOV) summing the
  // per-group values is meaningless ("credit_card accounts for 20% of 346.89" = five ~€69
  // averages summed). The SQL is authoritative (AVG/ratio → non-additive); else the name.
  const additive = isAdditiveMeasure(numCol, sql);

  // Per-category value: SUM for additive measures, MEAN for non-additive ones.
  const groups = new Map<string, number[]>();
  rows.forEach((r) => {
    const k = String((r as unknown[])[catIdx]);
    const v = Number((r as unknown[])[numIdx]);
    if (!isNaN(v)) { if (!groups.has(k)) groups.set(k, []); groups.get(k)!.push(v); }
  });
  const sorted = [...groups.entries()]
    .map(([k, vs]) => [k, additive ? vs.reduce((a, b) => a + b, 0) : vs.reduce((a, b) => a + b, 0) / vs.length] as [string, number])
    .sort((a, b) => b[1] - a[1]);
  if (!sorted.length) return null;

  const [topName, topVal] = sorted[0];
  const parts: string[] = [];

  if (isShare) {
    parts.push(`${topName} leads at ${fmtVal(topVal)}.`);
  } else if (additive) {
    const aggTotal = sorted.reduce((s, [, v]) => s + v, 0);
    const topPct = aggTotal > 0 ? Math.round((topVal / aggTotal) * 100) : 0;
    const concLabel = topPct >= 30 ? "highly concentrated" : topPct >= 18 ? "concentrated" : "spread";
    parts.push(`${cleanLabel(numCol)} is ${concLabel} — ${topName} alone accounts for ${topPct}% of ${fmtVal(aggTotal)}.`);
    // Top-3 tier sentence (additive only — a share of the real total).
    if (sorted.length >= 4) {
      const top3Sum = sorted.slice(0, 3).reduce((s, [, v]) => s + v, 0);
      const top3Pct = aggTotal > 0 ? Math.round((top3Sum / aggTotal) * 100) : 0;
      const top3Names = sorted.slice(0, 3).map(([k]) => k).join(", ");
      parts.push(`${top3Names} together make up ${top3Pct}%.`);
    }
  } else {
    // Non-additive (average/rate/ratio): describe the spread + leader, never a "share".
    const [loName, loVal] = sorted[sorted.length - 1];
    const flat = loVal > 0 && topVal / loVal <= 1.1;   // within 10% → effectively flat
    parts.push(flat
      ? `${cleanLabel(numCol)} is roughly flat across ${sorted.length} ${cleanLabel(columns[catIdx])}s (${fmtVal(loVal)}–${fmtVal(topVal)}).`
      : `${cleanLabel(numCol)} ranges ${fmtVal(loVal)}–${fmtVal(topVal)} across ${sorted.length} ${cleanLabel(columns[catIdx])}s — highest for ${topName}, lowest for ${loName}.`);
  }

  // Stack dimension: which segment dominates overall (additive only — it sums by segment).
  if (cat2Idx >= 0 && parts.length < 2 && additive) {
    const stackAgg = new Map<string, number>();
    rows.forEach((r) => {
      const sk = String((r as unknown[])[cat2Idx]);
      const v = Number((r as unknown[])[numIdx]);
      if (!isNaN(v)) stackAgg.set(sk, (stackAgg.get(sk) ?? 0) + v);
    });
    if (stackAgg.size > 0) {
      const [topStack] = [...stackAgg.entries()].sort((a, b) => b[1] - a[1])[0];
      parts.push(`${topStack} is the dominant ${cleanLabel(columns[cat2Idx])} across all ${cleanLabel(columns[catIdx])}s.`);
    }
  }

  return parts.slice(0, 2).join(" ") || null;
}


// ── FL-2: the run narrates its own transport (loading state only) ──────────────
// The failover chain's failure mode is that it WORKS — the primary dies, a
// fallback answers, and the only witness was a server log line. When the stream
// carries a `chain_state` hop, say so; when it carries nothing at all for a
// while, say that too. Quiet lines, not modals: the turn is still succeeding.

function ChainStateNotice({ turn }: { turn: ChatTurn }) {
  const cs = turn.chainState;
  if (!cs || !cs.to) return null;
  const label = (b: string) => BACKEND_LABEL[b] ?? b;
  const text = cs.event === "link_failed"
    ? `${label(cs.to)} also failed — trying the next backend…`
    : `${label(cs.from)} didn’t respond — continuing with ${label(cs.to)}${cs.model ? ` (${cs.model})` : ""}.`;
  return <p className="aug-fs-xs text-amber-400/90 py-0.5">{text}</p>;
}

/** Silence detector. Every incoming frame re-projects the thread, so `turn` is
 *  a fresh object per frame and re-arms the timer; 12s of loading with no frame
 *  at all is the case the status line cannot describe — name it. */
function SlowTurnHint({ turn }: { turn: ChatTurn }) {
  // Remembers WHICH projection went quiet rather than a boolean, so a new frame
  // (fresh `turn` object) both cancels the pending timer and hides a hint that
  // already fired — no synchronous setState in the effect body.
  const [slowFor, setSlowFor] = useState<ChatTurn | null>(null);
  useEffect(() => {
    const id = window.setTimeout(() => setSlowFor(turn), 12_000);
    return () => window.clearTimeout(id);
  }, [turn]);
  if (slowFor !== turn) return null;
  return (
    <p className="aug-fs-xs text-zinc-500 py-0.5">Taking longer than usual — still working…</p>
  );
}

// ── SQL block with copy button ────────────────────────────────────────────────
function SqlBlock({ sql }: { sql: string }) {
  const [copied, setCopied] = useState(false);

  function handleCopy() {
    navigator.clipboard.writeText(sql).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  }

  return (
    <div className="relative group/sql">
      <pre className="aug-fs-sm font-code text-zinc-400 rounded p-2.5 pr-10 overflow-x-auto whitespace-pre-wrap leading-relaxed" style={{ background: "var(--code-bg)" }}>
        {sql}
      </pre>
      <Button
        variant="ghost"
        size="icon-xs"
        onClick={handleCopy}
        title={copied ? "Copied!" : "Copy SQL"}
        className="absolute top-2 right-2 text-zinc-500 hover:text-zinc-300 hover:bg-zinc-700/60 dark:hover:bg-zinc-700/60 opacity-0 group-hover/sql:opacity-100"
      >
        {copied
          ? <span className="text-emerald-400"><Icon name="check" size={16} label="Copied" /></span>
          : <Icon name="copy" size={16} label="Copy SQL" />}
      </Button>
    </div>
  );
}

// ── SQL syntax highlighter ───────────────────────────────────────────────────
// ── Source panel (a table + expandable SQL) — exported so ───────────────────
// ChatPanel can render it as a top-level right-side drawer.             ────────
export function SourcePanel({
  columns, rows, sql, title, onClose, connectionId, foot, metricSource, inTab,
}: {
  inTab?: boolean; metricSource?: MetricSource;
  columns: string[]; rows: unknown[][]; sql: string | null; title: string; onClose: () => void;
  /** Under the SQL, for a source opened from an answer's foot: why the number and how it was answered. */
  foot?: React.ReactNode;
  /** ON-3 — a column that names an object links to its page, as in the answer's own table. */
  connectionId?: string;
}) {
  const [copied,   setCopied]   = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const opener = document.activeElement;
    panel.current?.focus({ preventScroll: true });
    return () => { if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true }); };
  }, []);
  const { ready, allows } = useExperience();
  const objectColumns = useObjectKeyColumns(ready && allows("ontology") ? connectionId : undefined);
  const objectTitles = useObjectTitles(rows, columns, objectColumns, connectionId);
  const openInQuery = useOpenInQuery();
  // Shown laid out one clause per line, as the SQL editor's Format button lays it out; the
  // statement copied or opened in the Query Builder is the one that ran, as it was written.
  const readableSql = useMemo(() => (sql ? formatSql(sql, null) : ""), [sql]);

  // Detect each date column's true grain once (from the full column), so weekly
  // buckets render as "Jan 5" not four identical "Jan 2026" rows.
  const granByCol: (Gran | undefined)[] = columns.map((c, ci) => {
    const sample = rows.find(r => (r as unknown[])[ci] != null);
    const isDate = sample != null && /^\d{4}-\d{2}-\d{2}/.test(String((sample as unknown[])[ci]));
    return isDate ? detectGranularity(c, rows.map(r => (r as unknown[])[ci])) : undefined;
  });

  function handleCopySql() {
    if (!sql) return;
    navigator.clipboard.writeText(sql).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); });
  }

  return (
    <div ref={panel} role="region" aria-label="Answer source" tabIndex={-1}
      onKeyDown={e => {
        if (!inTab && e.key === "Escape" && !e.defaultPrevented) {
          e.preventDefault();
          e.stopPropagation();
          onClose();
        }
      }}
      className="flex flex-col h-full" style={{ background: "var(--bg-1)" }}>
      {/* ── Header ── */}
      <div className="flex items-center justify-between px-3 pt-2 pb-2.5 flex-shrink-0">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="shrink-0 text-zinc-400">
            <Icon name="table" size={16} label="Table" />
          </span>
          <span className="aug-fs-sm font-medium text-zinc-200 truncate">{title}</span>
        </div>
        <div className="flex items-center gap-0.5 flex-shrink-0 ml-2">
          {/* Copy SQL */}
          {sql && (
            <Button variant="ghost" size="icon-xs" onClick={handleCopySql} title={copied ? "Copied!" : "Copy SQL"}
              className="text-zinc-500 hover:text-zinc-300 hover:bg-zinc-700/60 dark:hover:bg-zinc-700/60">
              {copied
                ? <span className="text-emerald-400"><Icon name="check" size={16} label="Copied" /></span>
                : <Icon name="copy" size={16} label="Copy SQL" />}
            </Button>
          )}
          {/* Close */}
          {!inTab && <Button variant="ghost" size="icon-xs" onClick={onClose} title="Close"
            className="text-zinc-500 hover:text-zinc-300 hover:bg-zinc-700/60 dark:hover:bg-zinc-700/60">
            <Icon name="close" size={16} label="Close" />
          </Button>}
        </div>
      </div>

      {metricSource && metricSource.sql === sql?.trim() && (
        <div className="px-3 pb-2 aug-fs-sm overflow-auto shrink-0" data-testid="metric-source"
          style={{ maxHeight: "24%", overflowWrap: "anywhere" }}>
          <div><strong>Source</strong> · {metricSource.tables.join(", ")}</div>
          {metricSource.filters.length > 0 &&
            <div><strong>Metric filters</strong> · {metricSource.filters.join(" AND ")}</div>}
        </div>
      )}

      {/* Data table — scrollable */}
      <div className="flex-1 overflow-auto min-h-0">
        <SqlResultTable name={title} columns={columns} rows={rows} typeHints
          renderCell={(value, ci) => {
            const col = columns[ci];
            const objectType = objectColumns.get(col.toLowerCase());
            return objectType && value != null && value !== ""
              ? objectLinkRender(objectType, { connectionId, titles: objectTitles })(value)
              : sourceCell(col, value, granByCol[ci]);
          }} />
      </div>

      {/* SQL — bottom ~50% of the panel, always visible for easy reading, with a Query Builder
          hand-off. (Was a collapsed "Show code" strip; the SQL is the point, so it stays open.) */}
      {sql && (
        // the table | SQL split is two panes worked one over the other: a rule in --divide; the SQL's own head
        // needs none, its code sits on another ground (2026-11-20, borders are the exception)
        <div className="flex-1 min-h-0 flex flex-col border-t border-[var(--divide)]">
          <div className="flex items-center justify-between gap-2 px-3 pt-2 pb-2 flex-shrink-0">
            <span className="flex items-center gap-1.5 aug-fs-sm font-medium text-zinc-300">
              <Icon name="sql" size={16} label="SQL" /> SQL
            </span>
            {ready && allows("builder") && openInQuery && (
              <Button
                variant="link"
                size="xs"
                onClick={() => { openInQuery({ sql, connId: connectionId, mode: "sql" }); onClose(); }}
                title="Open this query in the SQL Editor"
                className="h-auto gap-1 px-0 aug-fs-xs text-blue-400 hover:text-blue-300"
              >
                Open in the SQL Editor
                <Icon name="next" size={16} />
              </Button>
            )}
          </div>
          <div className="flex-1 overflow-auto min-h-0" style={{ background: "var(--code-bg)" }}>
            <SqlView sql={readableSql} />
          </div>
        </div>
      )}
      {foot && <div className="flex-shrink-0 overflow-auto px-3 py-2" style={{ maxHeight: "45%" }}>{foot}</div>}
    </div>
  );
}

// ── Deep analysis body — delegates to the appropriate rich report view ──────────
// ── Turn renderer registry (the gen-UI seam · REC-U6 / LAYER-05) ──────────────
// Each answer *shape* (deep / direct / …) is a registry entry, not a
// branch in a god-component. First match wins — array order IS priority (deep
// before direct, exactly the old if-chain). Adding a new
// answer surface = one entry; AnalysisBody never changes. `registerTurnRenderer`
// lets a pack/plugin contribute a surface (prepended → matches before the built-ins)
// without touching this file — the seam the "agent composes its own UI" thesis needs.
export interface TurnRenderProps {
  onShowSource?: (data: SourcePanelData) => void;
  connectionId?: string;
}

export interface TurnRenderer {
  id: string;
  match: (turn: ChatTurn) => boolean;
  render: (turn: ChatTurn, props: TurnRenderProps) => React.ReactNode;
}

/** Shared by a streaming chat turn and its saved answer in an App. */
export function DeepAnswer(props: React.ComponentProps<typeof InvestigationReportView>) {
  return <InvestigationReportView {...props} />;
}

export const TURN_RENDERERS: TurnRenderer[] = [
  {
    id: "deep",
    // `queryMode` is a wire value from the backend — "investigate" stays as sent.
    match: (t) => t.queryMode === "investigate" || !!t.deepReport,
    render: (t, p) => (
      <DeepAnswer
        report={t.deepReport ?? undefined}
        streamingPhases={t.deepReport ? undefined : t.phases}
        streamingReport={t.deepReport ? undefined : (t.reportStream ?? undefined)}
        onShowSource={p.onShowSource}
      />
    ),
  },
  {
    id: "direct", // Direct route — renders like Quick mode, source chip available.
    match: (t) => t.queryMode === "direct",
    render: (t, p) => {
      const rep = t.report as Record<string, unknown> | null;
      const headline = rep ? ((rep.headline ?? rep.summary ?? "") as string) : null;
      return (
        <>
          {headline && <p className="aug-fs-sm text-zinc-300 leading-relaxed mb-2">{headline}</p>}
          <ResultFigure question={t.question} columns={t.columns} rows={t.rows} sql={t.sql} chartType={t.chartType}
            chartConfig={t.chartConfig} shape={t.route?.shape} onShowSource={p.onShowSource} connectionId={p.connectionId} />
        </>
      );
    },
  },
];

/** Contribute an answer surface without editing this file. Prepended by default so a
 *  plugin's renderer matches before the built-ins (override-wins); pass {last:true} to
 *  append as a fallback. */
export function registerTurnRenderer(renderer: TurnRenderer, opts?: { last?: boolean }): void {
  if (opts?.last) TURN_RENDERERS.push(renderer);
  else TURN_RENDERERS.unshift(renderer);
}

function AnalysisBody({
  turn, onShowSource, connectionId,
}: {
  turn: ChatTurn;
  onShowSource?: (data: SourcePanelData) => void;
  connectionId?: string;
}) {
  const renderer = TURN_RENDERERS.find((r) => r.match(turn));
  return renderer ? renderer.render(turn, { onShowSource, connectionId }) : null;
}

// ── Collapsible chevron ───────────────────────────────────────────────────────
function Chevron({ open }: { open: boolean }) {
  return (
    <span className={`text-zinc-500 transition-transform duration-150 inline-block ${open ? "rotate-180" : ""}`}>
      <Icon name="chevd" size={16} />
    </span>
  );
}

// ── Referenced playbook items — keep / edit / remove ────────────────────────────
function PlaybookRefs({ refs }: { refs: PlaybookRef[] }) {
  const [items, setItems] = useState<PlaybookRef[]>(refs);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => { setItems(refs); }, [refs]);
  if (items.length === 0) return null;

  const remove = async (id: string) => {
    setBusy(id);
    const prev = items;
    setItems(list => list.filter(i => i.id !== id));   // optimistic
    try { await deletePlaybookEntry(id); }
    catch { setItems(prev); }
    finally { setBusy(null); }
  };
  const saveEdit = async (id: string) => {
    const text = draft.trim();
    if (!text) { setEditing(null); return; }
    setBusy(id);
    try {
      await editPlaybookRecommendation(id, text);
      setItems(list => list.map(i => i.id === id ? { ...i, recommendation: text } : i));
      setEditing(null);
    } catch { /* keep editor open on failure */ }
    finally { setBusy(null); }
  };

  return (
    <div className="mt-4 rounded-md" style={{ background: "color-mix(in srgb, var(--amb3) 5%, var(--bg-0))" }}>
      <Button
        variant="plain"
        onClick={() => setOpen(v => !v)}
        className="w-full h-auto justify-start gap-2 px-3 pt-2.5 pb-1.5 rounded-none text-left font-normal hover:bg-transparent dark:hover:bg-transparent"
      >
        <span className="shrink-0 text-amber-400/90">
          <Icon name="warning" size={16} label="Playbook" />
        </span>
        <span className="aug-label" style={{ color: "var(--amb4)" }}>Playbook referenced</span>
        <span className="aug-fs-xs text-zinc-500">— {items.length} item{items.length !== 1 ? "s" : ""}</span>
        <span className="ml-auto shrink-0 text-amber-600">{open ? "▲" : "▼"}</span>
      </Button>
      {open && (
      <div className="divide-y divide-amber-700/15">
        {items.map(item => (
          <div key={item.id} className="px-3 py-2.5 group/pb">
            <div className="flex items-start gap-2">
              <span className="shrink-0 mt-1 w-1.5 h-1.5 rounded-[var(--r-pill)] bg-amber-400/70" />
              <div className="flex-1 min-w-0">
                {editing === item.id ? (
                  <div className="space-y-1.5">
                    <Textarea
                      value={draft}
                      onChange={e => setDraft(e.target.value)}
                      rows={2}
                      className="w-full resize-none"
                    />
                    <div className="flex gap-2">
                      <Button variant="ghost" size="xs" onClick={() => saveEdit(item.id)} disabled={busy === item.id}
                        className="h-auto px-2 py-0.5 aug-fs-xs rounded bg-amber-600/20 text-amber-300 hover:text-amber-300 hover:bg-amber-600/30 dark:hover:bg-amber-600/30">Save</Button>
                      <Button variant="ghost" size="xs" onClick={() => setEditing(null)}
                        className="h-auto px-2 py-0.5 aug-fs-xs rounded text-zinc-400 hover:text-zinc-200 hover:bg-transparent dark:hover:bg-transparent">Cancel</Button>
                    </div>
                  </div>
                ) : (
                  <>
                    <p className="aug-fs-sm text-zinc-300 leading-relaxed">{item.recommendation}</p>
                    <div className="flex items-center gap-2 mt-1 flex-wrap">
                      {item.trigger_condition && (
                        <span className="text-[11px] text-zinc-500">when {item.trigger_condition}</span>
                      )}
                      <span className="aug-fs-xs px-1.5 py-px rounded-[var(--r-chip)] bg-[var(--gray-a3)] text-zinc-500">
                        {item.historical_success_rate > 0 ? `${Math.round(item.historical_success_rate * 100)}% success` : "no outcome data"}
                      </span>
                    </div>
                  </>
                )}
              </div>
              {editing !== item.id && (
                <div className="flex items-center gap-1 shrink-0 opacity-0 group-hover/pb:opacity-100 transition-opacity">
                  <Button variant="ghost" size="xs" onClick={() => { setEditing(item.id); setDraft(item.recommendation); }}
                    className="h-auto px-1.5 py-0.5 aug-fs-xs text-zinc-500 hover:text-zinc-200 hover:bg-transparent dark:hover:bg-transparent" title="Edit">Edit</Button>
                  <Button variant="ghost" size="xs" onClick={() => remove(item.id)} disabled={busy === item.id}
                    className="h-auto px-1.5 py-0.5 aug-fs-xs text-zinc-500 hover:text-red-400 hover:bg-transparent dark:hover:bg-transparent" title="Remove from playbook">Remove</Button>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
      )}
    </div>
  );
}

// ── Inline agent trace — closed from the first frame to the last ───────────────────
// No box: the trace sits directly on the chat background, so it reads as
// the agent thinking out loud rather than a boxed status widget.
//
// At the user's word (2026-09-29, 2026-09-30) it is ONE row, closed, during the run and
// after it. While the turn runs the row says only the latest thing the run is doing —
// replaced as the next update arrives — and it ends as "Thought process". The steps, the
// tools the model called and any delegation all sit inside it,
// one click away; none of them is a row of its own, and the wait has no progress box.
function InlineAgentTrace({ turn, onShowSource, incomplete }: {
  turn: ChatTurn; onShowSource?: (data: SourcePanelData) => void; incomplete: boolean;
}) {
  const harness = useHarness();
  const running = turn.status === "loading";
  const [open, setOpen] = useState(false);
  const prevRunning = useRef(running);
  useEffect(() => {
    // A trace opened by hand mid-run closes the moment the turn stops running.
    if (prevRunning.current && !running) setOpen(false);
    prevRunning.current = running;
  }, [running]);

  const traceState = turnToTraceState(turn, running);
  // The stream's own status line is the freshest word on what the run is doing; the
  // trace's step in hand stands in before the first one arrives.
  const latest = turn.statusText || latestThought(traceState) || "Thinking…";
  const steps = traceState.investigationPhases?.length || (harness.on ? turn.converseSteps.length : 0) || 0;
  // The coworker's words for the work once it is done: how long it took, the steps one click away. No word for thinking.
  // A run that failed did not complete: its time is how long it ran before it stopped (2026-12-10: "Completed in 12m 31s"
  // sat over "Answer failed" on a deep analysis the model provider had refused).
  const done = harness.on && turn.elapsedMs != null && !incomplete ? `${endedIn(turn)} ${formatElapsed(turn.elapsedMs)}` : harness.on ? "The work" : "Thought process";

  return (
    <div className="mb-4" role="group" aria-label={harness.on ? "The work" : "Thought process"}>
      <Button
        variant="plain"
        onClick={() => setOpen(o => !o)}
        aria-expanded={open}
        className="h-auto max-w-full justify-start gap-2 px-1 py-1 group/trace font-normal hover:bg-transparent dark:hover:bg-transparent"
      >
        {/* A quiet monochrome row, no chrome: the latest update while running, then "Thought process". */}
        <span className="flex min-w-0 items-center gap-2 aug-fs-xs font-medium text-zinc-400">
          {running ? (
            <span className="relative flex h-2 w-2 shrink-0 items-center justify-center">
              <span className="relative inline-flex rounded-[var(--r-pill)] h-1.5 w-1.5 bg-zinc-400 aug-pulse-dot" />
            </span>
          ) : (
            <span className="inline-flex h-1.5 w-1.5 shrink-0 rounded-[var(--r-pill)] bg-zinc-500" />
          )}
          {running ? (
            <span key={latest} className="min-w-0 truncate aug-anim-fade">{latest}</span>
          ) : (
            <>
              {done}
              {!open && steps > 0 && (
                <span className="text-zinc-500 font-normal">· {steps} {steps === 1 ? "step" : "steps"}</span>
              )}
            </>
          )}
        </span>
        <Chevron open={open} />
      </Button>
      {open && (
        <div className="pl-1">
          <ThinkingTrace state={traceState} onShowSource={onShowSource} />
          <ToolTrail steps={turn.converseSteps} streaming={running} />
          <DelegationTrail hops={turn.delegations} streaming={running} />
        </div>
      )}
    </div>
  );
}

// ── Main component ────────────────────────────────────────────────────────────

// ── Quick answer, rendered as a clean Brief ───────────────────────────────────
// Headline + narrative prose + the one framed result (chart / table /
// metrics) + folded-away machinery. No purple card, no badges, no stacked banners.
/**
 * CA-5 — the follow-up row stops being only *questions*.
 *
 * A suggestion that can only re-ask is half a suggestion: after an answer the two
 * things an analyst most often wants are "go deeper on this" and "keep this", and
 * both already existed in this app — as a conditional escalate bar that appeared only
 * when the backend offered it, and as a pin path reachable from the briefing and the
 * query builder but not from the conversation that produced the number.
 *
 * The actions are DERIVED from the turn, not sent over the wire: the client already
 * holds the whole projected turn (CA-1), so what a turn affords is a function of what
 * it contains. A backend frame restating that would be a second copy of state that can
 * disagree with the first.
 *
 * Pin goes through the SAME guarded door the Query Builder uses — the server re-runs
 * the SQL through the guard battery and REFUSES a card whose query errors or is
 * blocked. A pinned number that nobody re-checked is exactly the lie CA-0 went after.
 */
function TurnActions({
  turn, connectionId, onDrill, onOpenInEditor,
}: {
  turn: ChatTurn;
  connectionId?: string;
  onDrill?: () => void;
  /** The study's "Open in editor": the answer's statement, as it ran, in a new SQL Editor tab — not run. */
  onOpenInEditor?: () => void;
}) {
  const [pin, setPin] = useState<"idle" | "pinning" | "pinned" | "error">("idle");
  const [pinMsg, setPinMsg] = useState("");

  // Whether going deeper is even meaningful is the CALLER's knowledge, not a wire
  // value re-read here: the quick surface passes `onDrill`, the deep one cannot go
  // deeper and passes nothing.
  const { ready, allows } = useExperience();
  const canPin = ready && allows("dashboards") && !!connectionId && !!turn.sql && turn.rows.length > 0;
  const canDrill = !!onDrill && !!turn.question;
  if (!canPin && !canDrill && !onOpenInEditor) return null;

  const doPin = async () => {
    if (!connectionId || !turn.sql) return;
    setPin("pinning"); setPinMsg("");
    try {
      await pinQueryToDashboard(connectionId, turn.sql, turn.headline || turn.question);
      setPin("pinned");
    } catch (e) {
      setPin("error");
      setPinMsg((e as Error).message || "Couldn't pin");
    }
  };

  return (
    <div className="flex flex-col gap-1 empty:hidden">
      {onOpenInEditor && (
        <Button
          variant="ghost"
          size="xs"
          onClick={onOpenInEditor}
          data-testid="answer-open-in-editor"
          title="Open this answer's statement, as it ran, in a new SQL Editor tab — it is not run"
          style={menuRowStyle}
        >
          <Icon name="sql" size={13} className="shrink-0 text-zinc-500" />
          Open in SQL Editor
        </Button>
      )}
      {canDrill && (
        <Button
          variant="ghost"
          size="xs"
          onClick={onDrill}
          title="Re-run this question as a full deep analysis"
          style={menuRowStyle}
        >
          {/* The same glyph the Deep analyses nav item wears, so the action and the
              destination read as the same thing. */}
          <Icon name="search" size={13} className="shrink-0 text-zinc-500" />
          Run a deep analysis
        </Button>
      )}
      {canPin && pin !== "pinned" && (
        <Button
          variant="ghost"
          size="xs"
          onClick={doPin}
          disabled={pin === "pinning"}
          title={pinMsg || "Pin this result to the dashboard (re-run through the guard battery first)"}
          style={menuRowStyle}
        >
          <Icon name="pin" size={13} className="shrink-0 text-zinc-500" />
          {pin === "pinning" ? "Pinning…" : pin === "error" ? "Retry pin" : "Pin to dashboard"}
        </Button>
      )}
      {pin === "pinned" && (
        <span className="aug-fs-sm text-emerald-400">✓ Pinned to dashboard</span>
      )}
      {pin === "error" && pinMsg && (
        <span className="aug-fs-xs text-zinc-500" title={pinMsg}>
          {/* The guard battery refusing is INFORMATION, not a glitch to hide. */}
          {pinMsg.slice(0, 80)}
        </span>
      )}
    </div>
  );
}


/** An answer served from a similar past deep analysis says so, with the question it was asked as and a fresh run. */
function FromCache({ turn, onRunFresh }: { turn: ChatTurn; onRunFresh?: (q: string) => void }) {
  if (!turn.fromCache) return null;
  return (
    <div data-testid="answer-from-cache" className="aug-fs-xs" style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", color: "var(--t3)" }}>
      <Icon name="info" size={13} />
      <span style={{ color: "var(--t2)" }}>From a similar past deep analysis</span>
      {turn.cachedQuestion && turn.cachedQuestion !== turn.question && (
        <span className="italic">originally asked: &ldquo;{turn.cachedQuestion}&rdquo;</span>
      )}
      {onRunFresh && (
        <Button variant="ghost" size="xs" onClick={() => onRunFresh(turn.question)}>Run fresh ↺</Button>
      )}
    </div>
  );
}

/** The statement and the details behind an answer, opened where it stands — for a surface with no source panel to open
 *  them in (the ⌘K overlay, a page with no drawer). Where there is one, the answer's foot opens them there. */
function SqlAndEvidence({ turn, connectionId }: { turn: ChatTurn; connectionId?: string }) {
  const [open, setOpen] = useState<"sql" | "evidence" | null>(null);
  const sql = turn.sql?.trim() ? turn.sql : null;
  const evidence = hasEvidence(turn, connectionId);
  if (!sql && !evidence) return null;
  const toggle = (v: "sql" | "evidence") => setOpen(o => (o === v ? null : v));
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center gap-1">
        {sql && <Button variant="ghost" size="xs" aria-expanded={open === "sql"} onClick={() => toggle("sql")}>SQL</Button>}
        {evidence && <Button variant="ghost" size="xs" aria-expanded={open === "evidence"} onClick={() => toggle("evidence")}>Evidence</Button>}
      </div>
      {open === "sql" && sql && (
        <div data-testid="answer-sql" className="flex flex-col gap-1.5">
          {/* exactly as it ran: a formatter would change an identifier's case (`month` → `MONTH`), and Copy copies what
              is shown */}
          <SqlBlock sql={sql} />
          <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>The statement as it ran.</div>
        </div>
      )}
      {open === "evidence" && (
        <div data-testid="answer-evidence"><AnswerEvidence turn={turn} connectionId={connectionId} bare /></div>
      )}
    </div>
  );
}

/** Actions on the finished answer: open its statement, go deeper, pin it, keep its question on
 *  a dashboard, save it as a skill, ask it again. */
function TurnOnward({ turn, connectionId, deep, onDeeper, onRegenerate }: {
  turn: ChatTurn; connectionId?: string; deep: boolean;
  onDeeper?: ChatMessageProps["onDeeper"]; onRegenerate?: () => void;
}) {
  const { ready, allows } = useExperience();
  const openInQuery = useOpenInQuery();
  return (
    <>
      <TurnActions turn={turn} connectionId={connectionId}
        onDrill={!deep && onDeeper ? () => onDeeper(turn.question, null) : undefined}
        onOpenInEditor={!deep && ready && allows("builder") && openInQuery && turn.sql?.trim()
          ? () => openInQuery({ sql: turn.sql!, connId: connectionId, mode: "sql", name: (turn.question || "Answer").slice(0, 40) })
          : undefined} />
      {/* the multi-format Export (PDF, spreadsheet, document, deck) the classic look carried, beside the run's doors —
          kept when the two looks became one view (a feature may move, never vanish) */}
      <RunFoot turn={turn} connectionId={connectionId} className="flex flex-col gap-1" />
      {onRegenerate && (
        <Button variant="ghost" size="xs" style={menuRowStyle} onClick={onRegenerate}
          title="Ask this again in a new turn">↺ Ask again</Button>
      )}
    </>
  );
}

/** The answer's foot (2026-11-20, `chat/AnswerFoot`): the thumbs, then copy, its PDF and its source. Drawn by the answer
 *  itself, so every surface that shows an answer ends it the same way. */
/** One source list beside the completed answer. Keep data and documents in
 * the same tab host, including results which have no chart in the answer. */
function ReportSources({ turn, connectionId, onShowSource }: {
  turn: ChatTurn; connectionId?: string; onShowSource: (data: SourcePanelData) => void;
}) {
  const {openSource, openReceipt} = useHarness();
  const [open, setOpen] = useState(false);
  const results = (turn.deepReport?.phases ?? [])
    .filter(p => p.phase_id !== "intake" && p.status !== "skipped" && !p._hidden)
    .flatMap(p => p.findings).filter(f => !f.error && f.columns.length && f.rows.length);
  const proof = turn.publicReceiptId;
  if (!results.length && !proof) return null;
  return <Popover.Root open={open} onOpenChange={setOpen}>
    <Popover.Trigger asChild>
      <Button size="xs" variant="ghost" data-testid="report-sources">
        {proof ? "Sources" : results.length === 1 ? "1 source" : results.length + " sources"}
      </Button>
    </Popover.Trigger>
    <Popover.Portal>
      <Popover.Content aria-label="Answer sources" align="start" sideOffset={5} collisionPadding={12}
        className="flex flex-col gap-1 overflow-auto p-2 shadow-lg [&_button]:justify-start [&_button]:text-left"
        style={{background:"var(--bg-1)", color:"var(--t1)", border:"1px solid var(--b2)", borderRadius:"var(--r2)",
          width:"min(380px, 90vw)", maxHeight:"var(--radix-popover-content-available-height)", zIndex:60}}>
        {withUniqueKeys(results, f => f.finding_id).map(([key, f]) =>
          <Button key={key} variant="ghost" size="sm" title={f.title} onClick={() => {
            setOpen(false);
            onShowSource({findingId:f.finding_id, columns:f.columns, rows:f.rows as unknown[][], sql:f.sql || null, title:f.title});
          }}><Icon name="table" size={14}/><span className="truncate">{f.title}</span></Button>)}
        {proof && connectionId && openSource &&
          <AnswerSources receiptId={proof} connectionId={connectionId} onOpen={source => {setOpen(false); openSource(source);}}/>}
        {proof && openReceipt && <Button size="sm" variant="ghost" onClick={() => {
          setOpen(false); openReceipt(proof);
        }}>Why this number</Button>}
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>;
}

function TurnFoot({ turn, connectionId, onShowSource, actions }: {
  actions?: React.ReactNode;
  turn: ChatTurn; connectionId?: string; onShowSource?: (data: SourcePanelData) => void;
}) {
  const harness = useHarness();
  if (turn.status !== "done") return null;
  const grouped = harness.openReceipt && isConcluded(turn.deepReport) && onShowSource;
  const runId = turn.investigationId;
  const historyId = runId || turn.receiptId;
  return (
    <div data-testid="turn-foot" style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
      {connectionId && turn.receiptId && <AnswerFeedback turn={turn} connectionId={connectionId} />}
      <AnswerFoot turn={turn} pdfInMenu={!!harness.openReceipt && !!actions && !!historyId} onSource={!grouped && onShowSource ? () => { const src = sourceOf(turn); if (src) onShowSource(src); } : undefined} />
      {grouped && <ReportSources turn={turn} connectionId={connectionId} onShowSource={grouped} />}
      {(actions || historyId) && <Popover.Root>
        <Popover.Trigger asChild>
          <Button size="icon-xs" variant="ghost" aria-label="Answer actions" title="Answer actions">
            <Icon name="morev" size={16} />
          </Button>
        </Popover.Trigger>
        <Popover.Portal>
          <Popover.Content align="start" sideOffset={5} collisionPadding={12} aria-label="Answer actions"
            className="flex flex-col gap-1 overflow-auto p-1.5 shadow-lg"
            style={{ background: "var(--bg-1)", color: "var(--t1)", border: "1px solid var(--b2)",
              borderRadius: "var(--r2)", width: "min(300px, 90vw)", maxHeight: "var(--radix-popover-content-available-height)", zIndex: 60 }}>
            {actions}
      {historyId && <Button variant="ghost" style={menuRowStyle} size="xs" title="Inspect this run in Answer history"
        onClick={() => {
          hideAskPanel();
          openInApp(`/?tab=recents&inspect_run=${encodeURIComponent(historyId)}`);
        }}>Run details</Button>}
          </Popover.Content>
        </Popover.Portal>
      </Popover.Root>}
    </div>
  );
}

// ── The compiled badge: this answer's SQL is the semantic compiler's, used as written ──────
function CompiledBadge({ compiled }: { compiled: CompiledFrame }) {
  const what = [compiled.measure, compiled.entity && `on ${compiled.entity}`, compiled.dimension && `by ${compiled.dimension}`]
    .filter(Boolean).join(" ");
  return (
    <div className="flex items-center gap-2 my-1 aug-text-xs text-zinc-400"
      title="The SQL was compiled from the declared definitions and used as written — not written freehand by the model">
      <span className="aug-tag aug-tag-blue">compiled</span>
      <span>from declared definitions{what ? `: ${what}` : ""}</span>
    </div>
  );
}

// ── Opt-in actions on a chat answer's query: validate, copy, annotate. The feedback
// control (thumbs + the what-was-wrong form) is AnswerFeedback at the answer's foot,
// once per answer — it is not repeated here (2026-10-22). ──
function InsightActions({ turn, connectionId }: { turn: ChatTurn; connectionId?: string }) {
  const [verdict, setVerdict] = useState<QueryValidation | null>(null);
  const [busy, setBusy] = useState(false);
  const sql = (turn.sql || "").trim();
  // K5 — "annotate this cell": a human note pinned to the answer's primary table,
  // written to the K3 overlay (merged onto future reads; never mutates source).
  const [annotateOpen, setAnnotateOpen] = useState(false);
  const [annotateText, setAnnotateText] = useState("");
  const [annotateBusy, setAnnotateBusy] = useState(false);
  const [annotateDone, setAnnotateDone] = useState(false);
  if (!sql || !connectionId) return null;

  const runValidate = async () => {
    setBusy(true);
    try { setVerdict(await validateQuery(connectionId, sql)); }
    catch { setVerdict(null); }
    finally { setBusy(false); }
  };
  const annotateTarget = (turn.tablesUsed || [])[0] || "";
  const submitAnnotation = async () => {
    if (!annotateText.trim() || !annotateTarget) return;
    setAnnotateBusy(true);
    try {
      await annotateTable(connectionId, { table: annotateTarget, body: annotateText.trim() });
      setAnnotateDone(true);
      setAnnotateOpen(false);
      setAnnotateText("");
    } catch { /* stays open to retry */ }
    finally { setAnnotateBusy(false); }
  };
  const issues = verdict
    ? [...verdict.fanout_hits,
       ...verdict.join_warnings.map(w => `Join ${w.table_a}.${w.col_a} ↔ ${w.table_b}.${w.col_b}: only ${Math.round(w.overlap * 100)}% value overlap`),
       ...verdict.filter_warnings.map(w => `Filter ${w.column} = ${w.literal} matches no rows${w.suggestion ? ` — did you mean ${w.suggestion}?` : ""}`)]
    : [];

  return (
    <div className="flex flex-col gap-1.5 pt-1">
      <div className="flex items-center gap-2 aug-text-xs text-zinc-500">
        <Button variant="ghost" size="xs" onClick={runValidate} disabled={busy}
          className="h-auto px-2 py-0.5 aug-text-xs font-normal rounded-md text-zinc-400 hover:text-zinc-200 hover:bg-transparent dark:hover:bg-transparent">
          {busy ? "Validating…" : "Validate"}
        </Button>
        <span className="text-zinc-700">·</span>
        <Button variant="ghost" size="xs" onClick={() => navigator.clipboard.writeText(sql).catch(() => {})}
          className="aug-text-xs font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent">Copy SQL</Button>
        {annotateTarget && (
          <>
            <span className="text-zinc-700">·</span>
            <Button variant="ghost" size="xs" onClick={() => setAnnotateOpen(o => !o)}
              className="aug-text-xs font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent"
              title={`Pin a note to ${annotateTarget} — future reads see it`}>Annotate</Button>
          </>
        )}
        {annotateDone && <span className="text-zinc-600 italic">note pinned to {annotateTarget}</span>}
      </div>
      {annotateOpen && (
        <div className="flex flex-col gap-1.5 rounded-[var(--r2)] p-2 my-1"
             style={{ background: "var(--bg-2)" }}>
          <Textarea aria-label={`Note on ${annotateTarget}`} autoFocus rows={2} value={annotateText}
            onChange={(e) => setAnnotateText(e.target.value)}
            placeholder={`Note on ${annotateTarget} (e.g. 'March data is a partial load — totals run low')`}
            className="w-full resize-none" />
          <div className="flex items-center gap-2">
            <Button variant="plain" size="xs" disabled={annotateBusy || !annotateText.trim()}
              onClick={submitAnnotation}
              className="h-auto px-2 py-0.5 aug-fs-xs rounded-[var(--r1)] bg-[var(--gray-a3)] text-zinc-300 hover:bg-[var(--gray-a4)] dark:hover:bg-[var(--gray-a4)]">
              {annotateBusy ? "Pinning…" : "Pin note"}
            </Button>
            <Button variant="ghost" size="xs" disabled={annotateBusy} onClick={() => setAnnotateOpen(false)}
              className="aug-fs-xs font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent">
              Cancel
            </Button>
            <span className="aug-fs-xs text-zinc-600">Overlay only — the source data is never touched.</span>
          </div>
        </div>
      )}
      {verdict && (
        issues.length === 0 ? (
          <p className="aug-text-xs text-emerald-400/80">✓ Validated — no fan-out, join, or filter issues found.</p>
        ) : (
          <ul className="flex flex-col gap-0.5">
            {issues.map((it, i) => (
              <li key={i} className="aug-text-xs text-amber-300/80 flex items-start gap-1.5">
                <span className="shrink-0 text-amber-400/70">⚠</span>{it}
              </li>
            ))}
          </ul>
        )
      )}
    </div>
  );
}

// ── Grounding receipt (Rec 5): the input-side twin of the Trust Receipt — the
// exact blocks the SQL writer was grounded on. Fetched lazily on demand (the
// endpoint runs real retrievers); hidden entirely when the flag is off (404 → null).
function GroundingDetails({ connectionId, question }: { connectionId: string; question: string }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<GroundingReceipt | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    setOpen(true);
    if (data !== undefined) return;         // fetch once
    setBusy(true);
    try { setData(await getGroundingContext(connectionId, question)); }
    finally { setBusy(false); }
  };

  if (!open) {
    return (
      <Button
        variant="ghost"
        size="xs"
        onClick={load}
        className="self-start gap-1.5 aug-text-sm font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent"
      >
        <Icon name="info" size={16} />
        Show grounding
      </Button>
    );
  }

  const present = data?.receipt.blocks.filter(b => b.present) ?? [];
  // Said, never implied (PENDING item 24): a source that could not be reached is not one that had nothing.
  const unreached = data?.receipt.blocks.filter(b => !b.present && b.note) ?? [];
  return (
    <div className="flex flex-col gap-2">
      <Button
        variant="ghost"
        size="xs"
        onClick={() => setOpen(false)}
        className="self-start aug-text-sm font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent"
      >
        Hide grounding
      </Button>
      {busy && <Loading what="the grounding" />}
      {data === null && <p className="aug-text-sm text-zinc-500">Grounding receipt isn&rsquo;t available for this answer.</p>}
      {data && present.length === 0 && <p className="aug-text-sm text-zinc-500">No grounding blocks fired for this question.</p>}
      {present.map(b => (
        <div key={b.key} className="flex flex-col gap-1">
          <p className="aug-text-xs text-zinc-400 font-medium">{b.title}</p>
          <pre className="aug-text-xs text-zinc-400 whitespace-pre-wrap break-words bg-zinc-900/40 rounded-md p-2 max-h-48 overflow-auto">{b.content}</pre>
        </div>
      ))}
      {unreached.map(b => (
        <p key={b.key} className="aug-text-xs text-amber-300/80">{b.title} — {b.note}</p>
      ))}
    </div>
  );
}

// ── Insight machinery — folded into one quiet disclosure ──────────────────────
/** Whether an answer has anything for its Evidence view — the same test `AnswerEvidence` makes. */
function hasEvidence(turn: ChatTurn, connectionId?: string): boolean {
  return !!(
    (turn.analysis && (turn.analysis.intent || turn.analysis.steps.length > 0)) || turn.tablesUsed.length > 0
    || turn.columns.length > 0 || turn.playbookRefs.length > 0
    || turn.elapsedMs != null || (turn.sql && turn.sql.trim() && connectionId)
  );
}

export function AnswerEvidence({
  turn, connectionId, onShowSource, bare = false,
}: {
  turn: ChatTurn;
  connectionId?: string;
  onShowSource?: (data: SourcePanelData) => void;
  /** Its blocks as they are, without the fold — the answer's Evidence view (2026-11-10). */
  bare?: boolean;
}) {
  const hasAnalysis = !!turn.analysis && (!!turn.analysis.intent || turn.analysis.steps.length > 0);
  const hasTables   = turn.tablesUsed.length > 0;
  const hasSource   = turn.columns.length > 0;
  const hasPlaybook = turn.playbookRefs.length > 0;
  const hasElapsed  = turn.elapsedMs != null;
  const hasActions  = !!(turn.sql && turn.sql.trim() && connectionId);
  const hasGrounding = !!(connectionId && turn.question && turn.sql && turn.sql.trim());
  if (!(hasAnalysis || hasTables || hasSource || hasPlaybook || hasElapsed || hasActions || hasGrounding)) return null;
  const Fold = bare ? EvidenceBlocks : BriefDetails;

  return (
    <Fold>
      {hasActions && (
        <BriefDetailBlock label="Validate">
          <InsightActions turn={turn} connectionId={connectionId} />
        </BriefDetailBlock>
      )}
      {hasGrounding && (
        <BriefDetailBlock label="Grounding">
          <GroundingDetails connectionId={connectionId!} question={turn.question} />
        </BriefDetailBlock>
      )}
      {hasAnalysis && (
        <BriefDetailBlock label="How this was computed">
          {turn.analysis!.intent && (
            <p className="aug-text-sm text-zinc-400 leading-relaxed">{turn.analysis!.intent}</p>
          )}
          {turn.analysis!.steps.length > 0 && (
            <ol className="flex flex-col gap-1">
              {turn.analysis!.steps.map((s, i) => (
                <li key={i} className="flex gap-2 aug-text-sm text-zinc-400 leading-snug">
                  <span className="shrink-0 text-zinc-500 font-mono">{i + 1}.</span>
                  <span>{s}</span>
                </li>
              ))}
            </ol>
          )}
        </BriefDetailBlock>
      )}

      {hasTables && (
        <BriefDetailBlock label="Tables used">
          <p className="aug-text-sm font-mono text-zinc-400">{turn.tablesUsed.join("  ·  ")}</p>
        </BriefDetailBlock>
      )}

      {hasSource && onShowSource && (
        <Button
          variant="ghost"
          size="xs"
          onClick={() => onShowSource({
            columns: turn.columns,
            rows: sortRowsForDisplay(turn.columns, turn.rows, turn.sql),
            sql: turn.sql,
            title: inferSourceTitle(turn.columns, turn.rows),
          })}
          className="self-start gap-1.5 aug-text-sm font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent"
        >
          <Icon name="table" size={16} label="Table" />
          View source data &amp; SQL
        </Button>
      )}

      {hasPlaybook && <PlaybookRefs refs={turn.playbookRefs} />}

      {hasElapsed && (
        <p className="aug-text-xs text-zinc-500">{endedIn(turn)} {formatElapsed(turn.elapsedMs!)}</p>
      )}
    </Fold>
  );
}

/** The Evidence view's frame: the blocks stacked, no fold. */
function EvidenceBlocks({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-col gap-3">{children}</div>;
}

export interface ChatMessageProps {
  turn: ChatTurn;
  connectionId?: string;
  onFollowUp?: (q: string) => void;
  onRunFresh?: (q: string) => void;
  onShowSource?: (data: SourcePanelData) => void;
  onDeeper?: (question: string, insightId: string | null) => void;
  /** Drill an overview fact into a live seeded deep analysis (see OverviewReportView). */
  onExploreFact?: (question: string, opts: { seedSql: string | null; seedContext: string; lens: string; table: string }) => void;
  /** Wave R4 — re-ask this turn's question after a retryable failure. */
  onRetry?: (question: string) => void;
  /** Ask this, the conversation's last question, again: a fresh answer replaces this one. In the coworker's layout it is a
   *  next step in the folded follow-ups; elsewhere the panel draws its own Regenerate. */
  onRegenerate?: () => void;
  /** A chat beside one object — a sheet (Arc SH) — where the object on screen is the table: the answer and the steps
   *  it took, and nothing of the general chat's template under it — no result figure (it repeated the answer's own
   *  numbers under raw column names), no actions, no details, no export. Shown anyway: the result an answer the
   *  numbers check withheld points at. */
  lean?: boolean;
}

// The SDK also settles an aborted stream or an unpaired question as "done".
// A route, status or follow-up alone does not constitute an answer.
function missingReply(turn: ChatTurn, answer: AnswerEnvelope) {
  if (turn.status !== "done" || turn.overviewReport || turn.deepReport || (turn.report && Object.keys(turn.report).length) ||
      turn.clarify || turn.escalate || turn.keepGoing || turn.answeredEarly ||
      turn.stagedProposals.length || turn.sheetRows.length || turn.recheck) return false;
  const team = turn.route?.engine === "team" || answer.provenance.path.engine === "team";
  return !answer.headline.trim() && !answer.body.trim() && !answer.parts?.length &&
    !answer.figures.some(f => f.value.trim()) && !answer.exhibits.length &&
    !answer.caveats.length && !answer.gaps.trim() && !turn.narrative?.anomalies?.some(Boolean) &&
    !turn.inspectWarning?.issues.length &&
    !(team ? turn.rows.length || answer.grid?.rows.length : answer.grid?.columns.length);
}

function MissingReply({ turn, error }: { turn: ChatTurn; error: string }) {
  const [copy, setCopy] = useState<"idle" | "copied" | "unavailable">("idle");
  const guard = turn.guardReceipts.find(g => g.action === "not_answered" || g.action === "withheld the answer");
  const reason = guard?.detail?.trim() || error?.trim() || turn.error?.trim();
  // Generic regeneration omits the interactive source routing. Return the
  // question to the person so a new send goes through the normal composer.
  return (
    <Callout tone="amber" role="status" data-testid="missing-reply">
      <strong>{guard ? "Answer withheld" : "No answer received"}</strong>
      <div>{reason || (guard ? "No verified answer was returned."
        : `The request may have been interrupted, so ${UNCERTAIN_RESULT}.`)}</div>
      {turn.question && (
        <div className="flex flex-wrap items-center gap-2">
          <span>{copy === "unavailable" ? "Select the question above and paste it into the composer."
            : "To try again, send the question from the composer."}</span>
          <Button type="button" variant="outline" onClick={async () => {
            try {
              await navigator.clipboard.writeText(turn.question);
              setCopy("copied");
            } catch { setCopy("unavailable"); }
          }}>
            <Icon name={copy === "copied" ? "check" : "copy"} />
            {copy === "copied" ? "Question copied" : "Copy question"}
          </Button>
        </div>
      )}
    </Callout>
  );
}

export function ChatMessage({
  turn,
  connectionId,
  onFollowUp,
  onRunFresh,
  onShowSource,
  onDeeper,
  onExploreFact,
  onRetry,
  onRegenerate,
  lean = false,
}: ChatMessageProps) {
  const { ready, allows } = useExperience();
  const [collapsed, setCollapsed] = useState(false);
  const unsupportedTools = turn.errorDetail?.reason === "tools_unsupported" || /declares tool calling but returned no tool call/i.test(turn.error || "");
  const missingKey = turn.errorDetail?.reason === "bad_key" || /missing API key for this backend/i.test(turn.error || "");
  const setupNeeded = missingKey || unsupportedTools || turn.errorDetail?.recovery === "fix_config";
  const missingOntology = turn.error?.startsWith("This metric needs an ontology.");
  const missingModel = /No model configured for the ['"]([^'"]+)['"] role/i.exec(turn.error || "");
  const harness = useHarness();
  const deep = answersDeep(turn);
  const hasResult = deep
    ? !!(turn.deepReport ?? turn.report)
    : turn.status === "done";
  const isDone = turn.status === "done" || hasResult;
  // An Agent turn's process — its steps, the tools it called and any delegation — lives in its one thinking row; a turn without that row shows them itself.
  // In the coworker's layout every turn has that one row: what it is doing while it runs, and how long it took once done.
  const hasWork = turn.converseSteps.length > 0 || turn.delegations.length > 0;
  const thinkingRow = harness.on
    ? turn.status === "loading" || deep || hasWork
    : deep && (turn.status === "loading" || isDone || turn.status === "error");
  // Quick-mode scaffold-then-fill: the backend delivers a quick answer's data at
  // `done` (not incrementally), so instead of bare thinking-dots we mount the
  // Brief as a shimmer scaffold for the whole wait — a preview of the answer's
  // shape (headline + figure) that fills in place when the result lands.
  const quickScaffold = !deep && turn.status === "loading";
  // An answer the numbers check withheld says "the result below is what the query returned" — so its result is shown,
  // beside one object or not.
  const withheld = turn.guardReceipts.some(g => g.action === "withheld the answer");
  // The answer region: an overview whenever it is there, a quick answer (its scaffold while it runs), a deep one once done.
  const answerShown = !!turn.overviewReport || (!deep && (isDone || quickScaffold)) || (deep && isDone);
  const view = turnAnswer(turn, { deep, lean, withheld, connectionId, sourcesInFoot:!!harness.openReceipt && !!onShowSource, openSource: harness.openSource, onShowSource,
    onRunFresh, onExploreFact });
  const incomplete = missingReply(turn, view.answer);
  // A report may arrive before the stream finishes. A clarification, refusal or
  // partial result can also close normally without producing a reusable answer.
  // A saved direct report can predate the stop reason and carry a run ID
  // despite having only a heading and a suggestion for a different period.
  const proposal = view.answer.follow_ups.length > 0 && !turn.overviewReport &&
    !turn.rows.length && !view.answer.grid?.rows.length && !view.answer.exhibits.length &&
    !turn.deepReport?.phases?.some(p => p.findings?.some(f => !f.error && f.rows?.length)) &&
    (turn.queryMode === "direct" || !!turn.investigationId || turn.route?.engine === "analyst") &&
    !turn.sql && !turn.deepReport?.executive_summary?.trim() && !view.answer.body.trim();
  const complete = turn.status === "done" && !incomplete && !withheld && !turn.error &&
    !turn.comparisonUnavailable && !proposal &&
    !(turn.queryMode === "final_text" && !turn.rows.length && !turn.publicReceiptId && !turn.deepReport) &&
    !(!turn.rows.length && /^“.+?” is not present in this data\./.test(turn.headline ?? "")) &&
    !turn.clarify && !turn.escalate && !turn.keepGoing && !turn.answeredEarly &&
    !turn.deepReport?.stopped && turn.deepReport?.scope_update?.state !== "needs_review" && !turn.deepReport?.answered_early &&
    !turn.guardReceipts.some(g => g.action === "not_answered") &&
    !!(turn.overviewReport || turn.deepReport?.headline || view.answer.headline.trim() || view.answer.body.trim() ||
      view.answer.grid?.rows.length || view.answer.exhibits.length || view.answer.parts?.length || turn.rows.length);
  const chartId = turn.publicReceiptId || turn.receiptId || turn.investigationId;
  const chartScope = complete && chartId && (view.answer.exhibits.length || view.answer.grid || turn.deepReport?.rate_change)
    ? JSON.stringify(["coworker", connectionId, chartId]) : undefined;
  // Show streaming deep analysis phases even while still loading (not for direct/explore routes)
  const showStreamingBody = deep && turn.status === "loading" && turn.phases.length > 0
    && turn.queryMode !== "direct";

  // Context-aware loading text: once the backend tells us the route, use a specific label
  function defaultStatusText(): string {
    if (!deep) return "Thinking…";
    switch (turn.queryMode) {
      case "direct":  return "Running query…";
      case "explore": return "Analyzing…";
      default:        return "Analyzing…";
    }
  }

  return (
    /* No card — content flows directly on the page background */
    <div className="group">
      <CanvasChatDock />

      {/* ── Question (right-aligned bubble) ── */}
      <div className="flex justify-end mb-4">
        <div className="flex items-start gap-2 max-w-full sm:max-w-[75%]">
          {isDone && (
            <Button
              variant="ghost"
              size="icon-xs"
              onClick={() => setCollapsed(v => !v)}
              className="h-auto w-auto p-0.5 mt-2 text-zinc-500 hover:text-zinc-500 opacity-0 group-hover:opacity-100 shrink-0 hover:bg-transparent dark:hover:bg-transparent"
              title={collapsed ? "Expand" : "Collapse"}
            >
              <Chevron open={!collapsed} />
            </Button>
          )}
          {harness.on ? (
            <div data-testid="question-bubble"
              style={{ padding: SENT_QUESTION.padding, borderRadius: SENT_QUESTION.radius, fontSize: SENT_QUESTION.fontSize,
                       lineHeight: SENT_QUESTION.lineHeight, background: `light-dark(${SENT_QUESTION.fillLight}, ${SENT_QUESTION.fillDark})`,
                       color: "var(--t1)", overflowWrap: "anywhere" }}>
              {turn.question}
            </div>
          ) : (
            <div
              className="py-1 aug-fs-sm font-semibold leading-snug"
              style={{ color: deep ? "var(--vio5)" : "var(--blue5)" }}
            >
              {turn.question}
            </div>
          )}
        </div>
      </div>

      {/* ── Stage 4 (2026-11-20): the plan of a request with several parts, above the work, kept when it folds ── */}
      <PlanList steps={turn.plan} />

      {/* ── Inline agent trace (agentic modes) — streams live, collapses when done ── */}
      {thinkingRow && <InlineAgentTrace turn={turn} onShowSource={onShowSource} incomplete={incomplete} />}

      {/* ── CI-6a: the converse body's tool trail — which tools the model chose this
             turn; renders nothing on quick/deep turns (no steps) ── */}
      {!thinkingRow && <ToolTrail steps={turn.converseSteps} streaming={turn.status === "loading"} />}

      {/* ── AV-1/AV-2: the answer's structured half (the parts the model composed through `present`) is drawn by the
             one answer view, after its figures (`answer.parts`, below) ── */}

      {/* ── SP-9: proposals this turn STAGED, as the same approval card the inbox and
             Attention render — built from the record (fetched by id), never from the
             prose, with Accept and its open-choice fields right here ── */}
      {turn.stagedProposals.length > 0 && (
        <div className="flex flex-col gap-2 my-2">
          {turn.stagedProposals.map(ref => (isDashboardProposal(ref.kind)
            // a change to the dashboard on screen, asked in the conversation: its lines, and Allow or Reject, right here
            ? ready && allows("dashboards") && <DashboardChangeCard key={ref.proposalId} proposalId={ref.proposalId} />
            : <ProposalCardById key={ref.proposalId} proposalId={ref.proposalId} actor={approverName("chat")} />
          ))}
        </div>
      )}

      {/* ── VA-2: work this turn handed to a named specialist. Sits under the tool
             trail because a delegation IS a tool call — this says who answered it.
             Renders nothing when nothing was delegated (most turns) ── */}
      {!thinkingRow && <DelegationTrail hops={turn.delegations} streaming={turn.status === "loading"} />}

      {turn.compiled && <CompiledBadge compiled={turn.compiled} />}

      {/* ── Loading state ── */}
      {turn.status === "loading" && (
        <div>
          {/* The "Interpreting automatically" banner is removed — users don't value the
              intake/assumptions disclosure in the trace; it read as a stuck human-in-the-loop
              prompt. The thinking trace itself carries what the run is doing. */}
          {!deep && !harness.on ? (
            <>
              {/* Quick (ask) mode has no multi-step trace — a compact thinking cue
                  sits above the shimmer scaffold (rendered below) during the wait */}
              <div className="flex items-center gap-3 py-2">
                <span className="flex gap-1">
                  {[0, 150, 300].map(d => (
                    <span key={d} className="w-1.5 h-1.5 rounded-[var(--r-pill)] bg-zinc-700 animate-bounce" style={{ animationDelay: `${d}ms` }} />
                  ))}
                </span>
                <span className="aug-fs-sm text-zinc-500">
                  {turn.statusText || defaultStatusText()}
                </span>
              </div>
              {/* FL-2 — transport narration: a fallback hop, and silence past 12s */}
              <ChainStateNotice turn={turn} />
              <SlowTurnHint turn={turn} />
            </>
          ) : (
            <>
              {/* No progress box (the user, 2026-09-30): the thinking row above carries
                  the latest update. The FL-2 transport notices still speak when a hop
                  falls back or the turn goes quiet — they render nothing otherwise. */}
              <ChainStateNotice turn={turn} />
              <SlowTurnHint turn={turn} />
              {/* Live deep analysis phase stream — show completed phases as they arrive */}
              {showStreamingBody && <AnalysisBody turn={turn} />}
            </>
          )}
        </div>
      )}

      {/* ── Error state (Wave R4: typed, with the ONE recovery that applies) ──
           The partial the user watched stays rendered above this — a failed turn keeps
           what it produced; only the tail changes. `errorDetail` is null for a backend
           that predates the typed fields, which degrades to exactly the old red line. */}
      {turn.status === "error" && (
        <ErrorState
          kind={missingModel || setupNeeded ? "Model setup needed" : "Answer failed"}
          style={{ margin: "4px 0" }}
          what={missingKey ? "The selected provider needs a valid API key." : missingModel ? `This question needs a model for the ${missingModel[1]} role.` : unsupportedTools ? "The selected model returned no tool call." : turn.error}
          means={missingOntology ? (ready && allows("ontology") ? "Build or select the matching ontology, then ask again." : "Ask your data steward to check the metric setup.") : missingKey ? undefined : missingModel ? "Choose a model in Settings, then ask again." : unsupportedTools ? "Enable JSON output for this model if available, or choose a model that supports tool calls." : [
            turn.errorDetail?.hint,
            turn.errorDetail?.recovery === "switch_model"
              ? "Switching the model in Settings → Models is the other way through."
              : null,
          ].filter(Boolean).join(" ") || undefined}
          doors={missingOntology ? (ready && allows("ontology") ? [{label: "Open Ontology", primary: true, onClick: () => {
            const path = "/?tab=ontology&metric_setup=1" + (connectionId ? "&conn=" + encodeURIComponent(connectionId) : "");
            if (window.location.pathname === "/coworker") window.location.assign(path);
            else openInApp(path);
          }}] : undefined) : missingModel || setupNeeded ? [{ label: "Open Models", primary: true, onClick: () => {
            const url = new URL(window.location.href);
            url.search = "?tab=settings&layer=models";
            if (connectionId) url.searchParams.set("conn", connectionId);
            if (url.pathname === "/coworker") {
              url.pathname = "/";
              window.location.assign(url.href);
              return;
            }
            window.history.pushState(null, "", url);
            window.dispatchEvent(new PopStateEvent("popstate"));
          } }] : turn.errorDetail?.recovery === "raise_budget" && turn.errorDetail.agentId
            ? [{ label: "Raise the budget", primary: true,
                 onClick: () => openAgentPage(turn.errorDetail!.agentId!) }]
            : turn.errorDetail?.retryable && onRetry
            ? [{ label: "Retry", onClick: () => onRetry(turn.question), primary: true }]
            : undefined}
        />
      )}

      {/* ── Timing. The "Found relevant data" row of table chips that sat here is gone
           at the user's word (2026-09-29): each query in the trace opens its own SQL and
           rows in the right panel, which already says which tables an answer read. ── */}
      {isDone && !incomplete && deep && !harness.on && turn.elapsedMs != null && (
        <p className="aug-fs-xs text-zinc-500 mb-3">{endedIn(turn)} {formatElapsed(turn.elapsedMs)}</p>
      )}

      {/* Idea 5 — a later re-check found a number in this answer has moved. */}
      {!collapsed && turn.recheck && <AnswerRecheck recheck={turn.recheck} />}

      {/* ── The answer: one view (`answer/AnswerView`) for every kind of turn, in one order — the headline, the body, the
           figures, the exhibits or the grid, the caveats, how it was answered, the follow-ups, the foot. A quick answer
           mounts as its scaffold during the wait and fills in place; once the stream's envelope comes, the view draws it.
           A report whose structure the envelope does not map (an overview, the phase script)
           is drawn by its own organ in the body's place, and ends as every answer ends. ── */}
      {!collapsed && incomplete && <MissingReply turn={turn} error={view.answer.error} />}
      {!collapsed && answerShown && !incomplete && (
        <AnswerChartScope scope={chartScope}>
          <AnswerView
            layout="compact"
            answer={view.answer}
            findings={view.findings}
            resultsTotal={view.resultsTotal}
            live={quickScaffold ? { headline: turn.headline == null ? turn.headlineStream : null,
                                    body: turn.narrative == null ? turn.narrativeStream : null, pending: true } : undefined}
            animate={turn.startedAt > 0}
            standsOut={!deep ? (turn.narrative?.anomalies ?? []).filter(Boolean) : []}
            showGrid={!lean || withheld}
            gridNote={turn.fromCache ? ["kept from a past deep analysis"] : []}
            alert={view.alert}
            bodyNote={view.bodyNote}
            meta={view.meta}
            drawn={view.drawn}
            evidence={view.evidence}
            how={view.how}
            sourceInFooter={!!onShowSource && complete && turn.columns.length > 0}
            foot={complete && <TurnFoot turn={turn} connectionId={connectionId} onShowSource={onShowSource}
              actions={!lean && (turn.receiptId || deep || turn.sql || onRegenerate || onDeeper) ?
                <TurnOnward turn={turn} connectionId={connectionId} deep={deep} onDeeper={onDeeper} onRegenerate={onRegenerate} /> : undefined} />}
            connectionId={connectionId}
            onShowSource={onShowSource}
            onFollowUp={onFollowUp}
          />
        </AnswerChartScope>
      )}
    </div>
  );
}

interface TurnAnswerParts {
  answer: AnswerEnvelope;
  findings?: AnswerViewProps["findings"];
  resultsTotal?: number;
  alert?: React.ReactNode;
  bodyNote?: React.ReactNode;
  meta?: React.ReactNode;
  drawn?: React.ReactNode;
  evidence?: React.ReactNode;
  how?: React.ReactNode;
}

/** What the one answer view is handed for a turn: the answer object, and what the turn knows beyond it, by its place. */
function turnAnswer(turn: ChatTurn, o: {
  deep: boolean; lean: boolean; withheld: boolean; connectionId?: string; sourcesInFoot?: boolean;
  openSource?: (source: AnswerSource) => void;
  onShowSource?: (data: SourcePanelData) => void;
  onRunFresh?: (q: string) => void;
  onExploreFact?: ChatMessageProps["onExploreFact"];
}): TurnAnswerParts {
  const done = turn.status === "done";
  const told = answerOfTurn(turn);
  // The footer opens one result source with its rows, SQL and receipt links.
  // Keep links inline only on surfaces without that entry point.
  const inPanel = Boolean(o.onShowSource && turn.columns.length);
  const sources = done && !inPanel && turn.publicReceiptId && o.openSource && o.connectionId
    ? <AnswerSources key={turn.publicReceiptId} receiptId={turn.publicReceiptId} connectionId={o.connectionId} onOpen={o.openSource} /> : null;
  const inline = !o.onShowSource && !o.lean && done ? <SqlAndEvidence turn={turn} connectionId={o.connectionId} /> : null;
  // "Why this number" — the signed receipt — is under the source's SQL when the foot opens a source (`SourceFoot`); an
  // answer with a receipt and no source there to open (a deep answer, a surface with no source panel) says it here
  const why = done && turn.publicReceiptId && !inPanel
    ? <div><WhyThisNumber receiptId={turn.publicReceiptId} /></div> : null;
  const how = sources || inline || why ? <>{why}{sources}{inline}</> : undefined;
  const fromCache = turn.fromCache ? <FromCache turn={turn} onRunFresh={o.onRunFresh} /> : undefined;
  const playbook = turn.playbookRefs.length > 0 ? <PlaybookRefs refs={turn.playbookRefs} /> : undefined;
  // a report the envelope does not map keeps its own organ; the answer around it is its caveats, path and follow-ups
  const around: AnswerEnvelope = { ...told, headline: "", body: "", grid: null, chart: null, figures: [], exhibits: [] };

  // A team can return different units, sources and ordered operands in one grid.
  // Explore the verified rows locally without changing the evidence or the headline.
  if (done && turn.rows.length && (turn.route?.engine === "team" || told.provenance.path.engine === "team")) {
    return { answer: { ...told, grid: null, chart: null }, how,
      drawn: <TeamReadings key={turn.id} columns={turn.columns} rows={turn.rows} /> };
  }
  if (turn.overviewReport) {
    return { answer: around, how,
      drawn: <OverviewReportView report={turn.overviewReport} onShowSource={o.onShowSource} onExploreFact={o.onExploreFact} /> };
  }
  if (o.deep) {
    if (isConcluded(turn.deepReport)) {
      const c = concludedAnswer(turn.deepReport, { onShowSource: o.onShowSource, sourcesInFoot:o.sourcesInFoot });
      const path = Object.keys(told.provenance.path).length ? told.provenance.path : c.answer.provenance.path;
      return {
        ...c,
        answer: { ...c.answer, figures: [], question: turn.question, follow_ups: told.follow_ups,
                  provenance: { ...told.provenance, confidence: c.answer.provenance.confidence, path } },
        alert: fromCache,
        evidence: c.evidence || playbook ? <>{c.evidence}{playbook}</> : undefined,
        how: o.sourcesInFoot ? c.how : c.how || how ? <>{c.how}{how}</> : undefined,
      };
    }
    return { answer: around, alert: fromCache, evidence: playbook, how,
      drawn: <AnalysisBody turn={turn} onShowSource={o.onShowSource} connectionId={o.connectionId} /> };
  }

  // a quick answer: the turn's own words, or — beside one object, where no figure is drawn — the platform's summary of
  // the rows, said as computed
  const showGrid = !o.lean || o.withheld;
  const narrative = turn.narrative?.narrative?.trim() ?? "";
  const computed = !narrative && !showGrid ? computeSummary(turn.columns, turn.rows, turn.sql) ?? "" : "";
  const answer: AnswerEnvelope = {
    ...told,
    body: told.body || computed,
    // the parts the conversation composed: the live frame's, else the filed envelope's — a reopened conversation draws
    // the same ones (2026-11-30)
    parts: turn.answerParts.length ? (turn.answerParts as unknown as Record<string, unknown>[]) : (told.parts ?? []),
    // beside one object the answer is its words and the steps it took: no path line under it
    provenance: o.lean ? { ...told.provenance, path: {} } : told.provenance,
  };
  const inspect = turn.inspectWarning;
  const alert = (
    <>
      {inspect && inspect.issues.length > 0 && (
        <CautionLine>
          {/* what the platform found, said as what it found — never a doubt over the answer: "this may not be right" was
              the platform unsure of itself (the user, 2026-11-30). Its check now repairs before answering; an answer
              filed before that still carries the note, said plainly. */}
          {inspect.issues.join(inspect.kind === "not_what_was_asked" ? " " : "; ")}
        </CautionLine>
      )}
      {/* No "Narrative" label over the answer (the user, 2026-11-30: "Who needs to read this …? Who is going to
          check? An English teacher?"): who wrote what is on the receipt, not on the page. */}
      {fromCache}
    </>
  );
  // no "Computed"/"Narrative" label on the words (the user, 2026-11-30): who wrote what is on the receipt
  const bodyNote = undefined;
  return { answer, alert, bodyNote, how };
}

/** Under a finished answer: what its run may become, and its export. Nothing when there is no run or receipt. In the
 *  coworker's layout the export is the foot's PDF, so the doors come without it (`exported={false}`). */
function RunFoot({ turn, connectionId, className, exported = true }: {
  turn: ChatTurn; connectionId?: string; className: string; exported?: boolean;
}) {
  const run = turn.investigationId;
  const handle = run ?? turn.receiptId;
  if (!handle || (!exported && !(run && connectionId))) return null;
  return (
    <div className={className}>
      {run && connectionId && <RunDoors invId={run} connectionId={connectionId} question={turn.question} />}
      {run && connectionId && turn.deepReport?.rate_change &&
        <AnswerReview run={run} corrected={turn.deepReport.scope_update?.state === "applied" &&
          turn.deepReport.scope_update.instruction.startsWith("Exclude ")} />}
      {exported && <ExportButton invId={handle} inline />}
    </div>
  );
}

/** What a finished deep analysis may become: its question kept on a dashboard, this answer its first (PENDING 54), and
 *  a reusable skill. */
function RunDoors({ invId, connectionId, question }: { invId: string; connectionId: string; question: string }) {
  const { ready, allows } = useExperience();
  if (!ready) return null;
  return (
    <>
      <DeepAnalysisPage menuRow connection={connectionId} runId={invId}/>
      {allows("dashboards") && <KeepOnDashboard menuRow connectionId={connectionId} question={question} runId={invId} />}
      {allows("ontology") && <SaveAsSkillButton invId={invId} connectionId={connectionId} />}
      {/* the run's findings, to confirm, dispute or mark as needing context — the Evidence tab a past run's own panel had
          (2026-11-30), opened on the Evidence page held to this run */}
      {allows("record") && <Button size="xs" variant="ghost" style={menuRowStyle} data-testid="run-findings" onClick={() => showRunFindings(invId, question)}
        title="This run's findings, each with the query behind it — confirm, dispute, or say it needs context">
        Findings to review
      </Button>}
    </>
  );
}

// Crystallize a finished deep analysis into a reusable, governed learned skill: propose
// (the candidate from its grounded, read-only SQL) → save (EXPLAIN-gated server-side). A
// 422 means the run wasn't skill-worthy (low confidence / ungrounded / no read-only query).
function SaveAsSkillButton({ invId, connectionId }: { invId: string; connectionId: string }) {
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [msg, setMsg] = useState("");
  const save = async () => {
    setState("saving"); setMsg("");
    try {
      const candidate = await proposeLearnedSkill(invId, connectionId);
      await saveLearnedSkill(candidate, connectionId);
      setState("saved");
    } catch (e) {
      setState("error"); setMsg((e as Error).message || "Couldn't save");
    }
  };
  if (state === "saved")
    return <span className="aug-fs-xs text-emerald-400">✓ Saved as a skill</span>;
  return (
    <Button
      variant="ghost"
      size="xs"
      onClick={save}
      disabled={state === "saving"}
      title={msg || "Crystallize this deep analysis into a reusable, governed skill (Ontology ▸ Learned skills)"}
      style={menuRowStyle}
    >
      {state === "saving" ? "Saving…" : state === "error" ? "Retry — not skill-worthy?" : "Save as a skill"}
    </Button>
  );
}

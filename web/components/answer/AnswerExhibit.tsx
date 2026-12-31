"use client";
/**
 * One exhibit of an answer: a result the answer cites, captioned by the claim the reader takes from it, drawn as its
 * chart, its figures (one record) or its table, with its rows, its tables and its SQL one click away. Moved out of
 * the deep analysis report (the analyst's concluded answer drew it first, P1) so the one answer view
 * (`answer/AnswerView.tsx`) draws every answer's exhibits with it.
 */
import { useMemo, useState } from "react";

import { SqlResultTable } from "@/components/AugTable";
import { coverageData, evidenceForClaim } from "@/components/charts/vega/coverage";
import { AnswerChartCard } from "@/components/answer/AnswerChartCard";
import { Chip, ROW, RULE } from "@/components/clarity/kit";
import { FindingFigures, isOneRecord } from "@/components/FindingFigures";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { measureUnits } from "@/lib/columnUnits";
import { deriveFigureSource } from "@/lib/figureSource";
import { periodComparison } from "@/lib/periodComparison";
import { comparisonStory } from "@/components/charts/vega/comparisonStory";
import { ComparisonFigure } from "./ComparisonFigure";
import { PeriodComparison } from "./PeriodComparison";
import { comparisonChart } from "@/lib/answerCharts";
import { supportingFigures } from "@/lib/supportingFigures";
import { SupportingFigures } from "./SupportingFigures";

/** Open the right-side Source-data drawer (data + SQL + Query Builder) for a result. */
export type ShowSource = (data: { findingId?: string; columns: string[]; rows: unknown[][]; sql: string | null; title: string }) => void;

export interface PhaseKeyNumber {
  label: string;
  value: string;
  delta?: string;
  context?: string;
}

export interface ExhibitFinding {
  finding_id: string;
  title: string;
  sql: string;
  columns: string[];
  rows: (string | number | null)[][];
  row_count: number;
  error?: string;
  interpretation: string;
  key_numbers: PhaseKeyNumber[];
  chart_type: string;
  stat_note?: string;
  is_significant: boolean;
  trust_caveat?: string | null;   // advisory from the trust battery — surfaced, never blocking
  column_units?: Record<string, string> | null;  // per-column display unit ({metric_total:"percent"})
  exhibit?: import("@/components/charts/exhibit").ExhibitSpec | null;  // chart-grammar semantics
  claim?: string | null;     // CA-4: the one-sentence claim — the chart's title when present
  subtitle?: string | null;  // CA-4: scope · period · unit under the claim
  /** 2026-11-06 — `names`: what the model's cryptic columns read as (`answer/series_names.py`). */
  chart_config?: Record<string, unknown>;
}

/** The prefixes that mark the READER-FACING half of a `stat_note`.
 *
 *  Mirror of the backend's `READER_FACING_STAT_MARKERS` (grep that name), which
 *  interpolates these into the notes it writes. `test_stat_note_markers_parity` walks both
 *  — the same arrangement chart_vocab.JOB_TO_FORM has with chartTypeInference.ts. */
const STAT_WARNING_MARKERS = ["PARTIAL FINAL PERIOD", "EXPOSURE CHECK"] as const;

/** A stat note split into the machinery and the warning.
 *
 *  A note is two things concatenated: a verdict ("z = 8.2 — significant"), and sometimes a
 *  warning about whether the number can be read at all ("PARTIAL FINAL PERIOD: September
 *  2026 holds 21 of 30 days (70%) — its total is not comparable to a full month…").
 *
 *  They are split because the clean-output policy below is right about one and wrong about
 *  the other. A z-score is the machine talking to itself and belongs out of the body. A
 *  sentence telling the reader the final month is incomplete is not machinery — it changes
 *  what the number in front of them MEANS, and withholding it is how run 29c3c169 shipped
 *  "reaching $342,313 in September 2026 … an increase of 27.4%" about a month that was 70%
 *  over (2026-09-18). Sniffing for capitals instead of these declared markers would split
 *  on "THE OUTNET", a retailer's name quoted out of the data. */
export function splitStatNote(note?: string): { verdict: string; warning: string } {
  const t = (note || "").trim();
  if (!t) return { verdict: "", warning: "" };
  const at = STAT_WARNING_MARKERS
    .map((m) => t.indexOf(m))
    .filter((i) => i >= 0)
    .sort((a, b) => a - b)[0];
  if (at === undefined) return { verdict: t, warning: "" };
  return { verdict: t.slice(0, at).trim(), warning: t.slice(at).trim() };
}

export function sourceLabel(title: string): string {
  const t = (title || "").replace(/\*/g, "").trim();
  if (!t) return "Source data";
  return t.length > 46 ? t.slice(0, 46).trimEnd() + "…" : t;
}

/** A caveat as a chip: its first clause on the page, the whole of it on hover. */
export function caveatChip(text: string) {
  const first = text.split(/[:;—]/)[0].trim();
  return first.length > 72 ? first.slice(0, 72).trimEnd() + "…" : first;
}

/** The one grid slot of an exhibit — today the result table; the one line the grid consolidation changes. */
function ExhibitGrid({ finding }: { finding: ExhibitFinding }) {
  return <SqlResultTable columns={finding.columns} rows={finding.rows as unknown[][]} maxHeight={280}
                         columnUnits={measureUnits(finding.columns, finding.column_units)} />;
}

// A long list of samples encoded inside each cell cannot be plotted as one
// measure. Keep the evidence available in Source rows in multi-result reports.
function hasPackedSeries(finding: ExhibitFinding) {
  return finding.rows.length >= 2 && finding.columns.some((_, i) =>
    finding.rows.every(row => {
      const cell = row[i];
      if (typeof cell !== "string" || cell.length < 40) return false;
      const values = cell.split(/,\s+|;\s*/);
      return values.length >= 10 && values.every(v => /^(?:[-+]?\d+(?:\.\d+)?|n\/a|null)$/i.test(v.trim()));
    }));
}

// In a two-row comparison a single automatic axis can hide the baseline,
// or select a count and omit the monetary amounts being reconciled.
function needsComparisonGrid({ columns, rows, chart_type, chart_config, column_units, exhibit }: ExhibitFinding) {
  if (chart_type !== "auto" || chart_config?.y || chart_config?.x || chart_config?.filter || exhibit || columns.length < 3) return false;
  // Without an explicit or verified projection, do not let an automatic
  // chart select the single audit value from the total row.
  if (columns.some((c, i) => /(?:^|[ _])reconciliation(?:[ _]|$)/i.test(c) &&
      rows.filter(r => r[i] != null && r[i] !== "NULL").length === 1 &&
      rows.some(r => r[i] != null && r[i] !== "NULL" && r.some(v => /^(?:grand total|total|overall)$/i.test(String(v)))))) return true;
  if (rows.length !== 2) return false;
  const missing = (v: unknown) => v == null || /^(?:null|n\/a|)$/i.test(String(v).trim());
  const money = (c: string) => column_units?.[c]?.startsWith("currency:");
  if (columns.filter(money).length >= 2 && columns.some((c, i) =>
    !money(c) && rows.every(r => !missing(r[i]) && Number.isFinite(Number(r[i]))))) return true;
  return columns.some((name, i) => /(?:^|[ _])(?:change|delta|difference|diff|pp)(?:[ _]|$)/i.test(name)
    && missing(rows[0][i]) !== missing(rows[1][i]));
}

function planExhibit(finding: ExhibitFinding, claim: string, multiple?: boolean, question = "") {
  const hasData = finding.columns.length > 0 && finding.rows.length > 0;
  const packed = multiple && claim.trim() && finding.chart_type === "auto" && hasPackedSeries(finding);
  const hasChart = hasData && !packed && finding.chart_type !== "none" && finding.rows.length >= 2;
  const oneRecord = hasData && !hasChart && isOneRecord(finding.columns, finding.rows as unknown[][]);
  const caption = claim.trim() || finding.title;
  const evidence = hasChart ? evidenceForClaim(caption, finding) : null;
  const automatic = !evidence && !packed && finding.chart_type === "auto"
    && !finding.error && !finding.exhibit && !finding.chart_config?.y && !finding.chart_config?.x;
  // A residual compares a group sum with an independent control total.
  // Keep all its rows as evidence, never plot the residual as another group.
  const controlTable = automatic && !finding.chart_config?.filter && finding.rows.some(row =>
    row.some(cell => typeof cell === "string" &&
      /^(?:grand total|total|overall|check|reconciliation)\s*[(\[:–—-].*\b(?:minus|reconciliation|residual|difference|delta)\b/i.test(cell.trim())));
  const auto = automatic && !controlTable && !finding.trust_caveat;
  const comparison = auto ? periodComparison(finding) : null;
  const chart = automatic && !controlTable && !comparison && finding.row_count === finding.rows.length && !finding.chart_config?.filter
    ? comparisonChart(finding, question) : null;
  const projected = auto || chart?.chartType === "grouped_bar" ? chart : null;
  return { hasData, packed, hasChart, oneRecord, caption, evidence, controlTable, auto, comparison, projected };
}

// Two cited grids can carry different checks beside the exact same plotted
// series. Share only the automatic plot. Each claim, table and source stays.
export function planExhibits(items: { grid: ExhibitFinding; claim: string }[], question = "") {
  const seen = new Set<string>();
  return items.map(({ grid, claim }) => {
    const plan = planExhibit(grid, claim, items.length > 1, question);
    const key = plan.projected && JSON.stringify(plan.projected);
    const repeated = !!key && seen.has(key);
    if (key) seen.add(key);
    return { ...plan, repeated };
  });
}

export function Exhibit({ finding, original = finding, claim, answer, onShowSource, multiple, plan }: {
  finding: ExhibitFinding; original?: ExhibitFinding; claim: string; answer: string; onShowSource?: ShowSource; multiple?: boolean;
  plan?: ReturnType<typeof planExhibits>[number];
}) {
  const [open, setOpen] = useState(false);
  // What the card above is showing. A table needs no "Table" beneath it (the user, 2026-11-06), so the
  // disclosure is offered only beside a chart, or where no card is drawn at all.
  const [cardView, setCardView] = useState<"chart" | "table" | "pivot" | null>(null);
  const { warning } = splitStatNote(finding.stat_note);
  const { hasData, packed, hasChart, oneRecord, caption, evidence, controlTable, auto, comparison, projected } =
    useMemo(() => plan ?? planExhibit(finding, claim, multiple), [plan, finding, claim, multiple]);
  const source = deriveFigureSource(finding.sql, finding.columns, finding.rows as unknown[][], finding.row_count);
  const coverage = useMemo(() => evidence?.kind === "coverage" ? coverageData(evidence) : null, [evidence]);
  const story = useMemo(() => auto && !comparison && !projected ? comparisonStory(finding) : null, [auto, comparison, finding, projected]);
  const support = useMemo(() => auto && !comparison ? supportingFigures(finding) : null, [auto, comparison, finding]);
  // Totals and intermediate steps are not peer categories on a chart.
  // A dedicated Vega-Lite comparison, when available, owns its own axes.
  const gridOnly = controlTable || !projected && (evidence?.kind === "table" || (!evidence && !story && !comparison &&
    (support?.[0].summaryColumn != null || support?.[0].steps || needsComparisonGrid(finding))));
  // Short side-by-side amounts stay visible even when a different series is selected.
  const inlineGrid = !support && (projected || (story && finding.rows.length <= 12 &&
    finding.columns.filter(c => finding.column_units?.[c]?.startsWith("currency:")).length >= 2));
  const showSupport = support && (gridOnly || cardView !== "table");
  const canShowTable = !inlineGrid && (support ? showSupport
    : !gridOnly && (!!story || !!evidence || !!comparison || !hasChart || cardView === "chart"));
  // each change of the measure in the measure's unit — the chart, the figures and the table read the same map
  const units = measureUnits(finding.columns, finding.column_units);
  return (
    <div className="aug-hover-frame flex flex-col gap-2 pt-3" style={RULE} data-testid={`exhibit-${finding.finding_id}`}>
      <div style={{ ...ROW, alignItems: "baseline" }}>
        <span className="aug-text-ui font-medium text-zinc-100">{caption}</span>
        {finding.trust_caveat?.trim() && (
          <span style={{ marginLeft: "auto" }}>
            <Chip tone="amber" title={finding.trust_caveat}>⚠ {caveatChip(finding.trust_caveat)}</Chip>
          </span>
        )}
      </div>
      {coverage && evidence?.kind === "coverage" && (
        <div style={{ overflowX: "auto" }}>
          {coverage.chart.rows.length > 1 &&
            <AnswerChartCard target={finding.finding_id} {...coverage.chart} title={"Coverage of " + evidence.subject} />}
          <table className="aug-text-ui w-full text-right tabular-nums">
            <thead><tr><th scope="col" className="text-left">Period</th><th scope="col">Sessions</th>
              <th scope="col">With {evidence.subject}</th><th scope="col">Coverage</th></tr></thead>
            <tbody>{coverage.values.map(cell =>
              <tr key={JSON.stringify([cell.period, cell.group])}>
                <th scope="row" className="text-left font-normal">{cell.period}</th><td>{cell.group}</td>
                <td>{cell.counts}</td><td>{cell.percent}</td>
              </tr>)}</tbody>
          </table>
        </div>
      )}
      {evidence?.kind === "counts" && (
        <table className="aug-text-ui w-full text-right tabular-nums">
          <thead><tr>{evidence.columns.map(c =>
            <th key={c} className="font-normal text-zinc-400 first:text-left py-1">{c}</th>)}</tr></thead>
          <tbody>{evidence.rows.map(row => <tr key={String(row[0])}>{row.map((v,i) =>
            <td key={evidence.columns[i]} className="first:text-left py-1 font-medium">{v}</td>)}</tr>)}</tbody>
        </table>
      )}
      {projected && !plan?.repeated && <AnswerChartCard target={finding.finding_id} {...projected} title={caption} defaultShowLabels />}
      {story && <ComparisonFigure findingId={finding.finding_id} story={story} />}
      {support && showSupport && <SupportingFigures tables={support} />}
      {((gridOnly && !support) || inlineGrid) && <ExhibitGrid finding={finding} />}
      {comparison && <PeriodComparison data={comparison} />}
      {hasChart && !projected && !evidence && !gridOnly && !story && (
        // The Vega-Lite chart compares groups only. Table and SQL below retain the complete result.
        comparison?.kind === "groups" ?
        <AnswerChartCard target={finding.finding_id} columns={[comparison.dimension, comparison.delta]}
                         rows={comparison.pairs.map(p => [p.name, p.change])}
                         title={caption} chartType="bar_horizontal" defaultShowLabels={false}
                         exhibit={{ order: comparison.pairs[0].change <= comparison.pairs.at(-1)!.change ? "asc" : "desc" }}
                         fillHeight={104 + 28 * comparison.pairs.length} /> :
        <AnswerChartCard target={finding.finding_id} columns={finding.columns} rows={finding.rows as unknown[][]} title={caption}
                         chartType={finding.chart_type} chartConfig={finding.chart_config} columnUnits={units}
                         exhibit={finding.exhibit} defaultShowLabels onViewChange={setCardView} />
      )}
      {oneRecord && !story && !comparison && !support && <FindingFigures columns={finding.columns} row={finding.rows[0] as unknown[]} answer={answer} units={units} />}
      {warning && <div className="aug-fs-xs text-zinc-400 leading-relaxed">⚠ {warning}</div>}
      {finding.error && <p className="aug-text-xs text-red-400 font-mono">{finding.error}</p>}
      {hasData && (
        <div className="aug-fs-xs text-zinc-500" style={ROW}>
          {source?.tables?.length ? <span className="font-mono">{source.tables.join(" · ")}</span> : null}
          <span>{finding.row_count || finding.rows.length} {(finding.row_count || finding.rows.length) === 1 ? "row" : "rows"}</span>
          <span style={{ marginLeft: "auto", display: "inline-flex", gap: 4 }}>
            {canShowTable && (
              <Button variant="ghost" size="xs" aria-expanded={open} onClick={() => setOpen(v => !v)}>
                {open ? <Icon name="chevd" size={16} /> : <Icon name="chevr" size={16} />}{comparison || story || packed || support ? "Source rows" : "Table"}
              </Button>
            )}
            {onShowSource && (
              <Button variant="ghost" size="xs" title={`Data + SQL behind “${finding.title}”`}
                      onClick={() => onShowSource({ findingId: finding.finding_id, columns: original.columns, rows: original.rows as unknown[][], sql: original.sql || null, title: finding.title })}>
                <Icon name="table" size={16} label="SQL" />SQL
              </Button>
            )}
          </span>
        </div>
      )}
      {open && hasData && canShowTable && <ExhibitGrid finding={finding} />}
    </div>
  );
}


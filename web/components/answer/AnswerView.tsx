"use client";
/**
 * The one answer view (the plan of record, 2026-11-27): every web surface draws an answer through this, from the one
 * answer object (`lib/answerEnvelope.ts`), in one fixed order —
 *
 *   the headline (18) → the body → the figures → the exhibits, or the one grid / chart → the caveats and what it could
 *   not see → how it was answered → the follow-ups → the answer's foot.
 *
 * A chat and a report are LAYOUTS of it, not two views: `compact` (a chat column, a dashboard piece) sets the figures as
 * one quiet line; `full` (a report, a run read back) sets them as a row of figures. Nothing else differs by layout.
 *
 * What the envelope does not carry, the caller hands in by its place in that order, and the view draws it there: a
 * caution under the headline (`alert`), a period beside the figures (`meta`), a report's own body where the envelope
 * maps none of it (`drawn` — an exploration, a dossier, an overview, the phase script), what a report adds after its
 * exhibits (`evidence` — rule-outs, next steps, the results it did not draw), what is known of how it was answered
 * (`how`), and the foot. Every organ it draws is one
 * the answers already used: AnswerLead / AnswerProse, ResultFigure, FindingFigures, the exhibit, the clarity kit.
 */
import { type ReactNode, useState } from "react";

import { Exhibit, planExhibits, type ExhibitFinding, type ShowSource } from "@/components/answer/AnswerExhibit";
import { FigureSkeleton, HeadlineSkeleton, ResultFigure } from "@/components/answer/ResultFigure";
import type { VizConfig } from "@/components/charts/vizConfig";
import { Brief, BriefBullets, BriefHeadline, BriefProse, BriefSection } from "@/components/brief/Brief";
import { AnswerLead } from "@/components/chat/AnswerLead";
import { AnswerProse, readsAsProse } from "@/components/chat/AnswerProse";
import { Figure, Figures, Label, ROW, Tally } from "@/components/clarity/kit";
import { figureWords, FindingFigures, isOneRecord } from "@/components/FindingFigures";
import { measureUnits, unitsOf } from "@/lib/columnUnits";
import { visibleResults, withoutTextCharts } from "@/lib/answerCharts";
import { supportingFigures } from "@/lib/supportingFigures";
import { SupportingFigures } from "./SupportingFigures";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { type AnswerEnvelope, unsaidCaveats } from "@/lib/answerEnvelope";
import { AnswerParts } from "@/components/chat/AnswerParts";
import type { AnswerPart } from "@/lib/chatTurn";
import { withUniqueKeys } from "@/lib/listKeys";
import { safePartial } from "@/lib/useReveal";

export type AnswerLayout = "compact" | "full";

export interface AnswerViewProps {
  /** The one answer object. */
  answer: AnswerEnvelope;
  layout?: AnswerLayout;
  /** What is streaming before the envelope comes: the headline and body as written so far, and whether the answer is
   *  still on its way (the scaffold shows its shape while it is). */
  live?: { headline?: string | null; body?: string | null; pending?: boolean };
  /** Type the headline in as it lands (a live turn only). */
  animate?: boolean;
  /** The whole result behind each exhibit, when the web holds it (the analyst's finding), in the exhibits' order. */
  findings?: (ExhibitFinding | undefined)[];
  /** How many results the answer had, of which its exhibits are the ones it drew. */
  resultsTotal?: number;
  /** What stands out in the rows, as the narrative said it. */
  standsOut?: string[];
  /** Whether the one grid is drawn (a chat beside one object draws none). */
  showGrid?: boolean;
  /** Words after "Computed from the executed query · N rows" on the grid. */
  gridNote?: string[];
  /** Under the headline: a caution, what wrote it. */
  alert?: ReactNode;
  /** Under the body: what wrote it, where that needs saying. */
  bodyNote?: ReactNode;
  /** Beside the figures: the period the answer read. */
  meta?: ReactNode;
  /** A report's own body, where the envelope maps none of it: drawn in the place of the body, figures and exhibits. */
  drawn?: ReactNode;
  /** After the exhibits: what a report adds — rule-outs, next steps, the results it did not draw, why. */
  evidence?: ReactNode;
  /** Under "How it was answered": the sources it stood on, the frame it read the question through, where it came from. */
  how?: ReactNode;
  /** The answer's foot: thumbs, copy, its PDF, its source. */
  foot?: ReactNode;
  sourceInFooter?: boolean;
  connectionId?: string;
  onShowSource?: ShowSource;
  onFollowUp?: (question: string) => void;
  /** The one grid's chart pencil and the chart as a person set it up (`ResultFigure`): a host that keeps chart choices
   *  elsewhere — the coworker's card, whose editor opens beside its conversation — says where. Left out, the chart's own. */
  chartEdit?: (() => void) | null;
  chartSettings?: VizConfig | null;
  testId?: string;
}

/** The headline, its cautions and the rest of it (`AnswerLead`), or what of it has streamed, or its scaffold. */
function Lead({ answer, live, animate }: Pick<AnswerViewProps, "answer" | "live" | "animate">) {
  if (answer.headline) return <AnswerLead report={answer.exhibits.length > 0} text={answer.headline} animate={animate} />;
  const streaming = live?.headline;
  if (streaming != null && streaming !== "") {
    return readsAsProse(streaming)
      ? <AnswerProse className="aug-stream-in" text={safePartial(streaming)} caret />
      : <BriefHeadline conversational animate={false} className="aug-stream-in">{safePartial(streaming)}</BriefHeadline>;
  }
  return live?.pending ? <HeadlineSkeleton /> : null;
}

/** The body: the words written for the answer, or what of them has streamed. */
function Body({ text, streaming }: { text: string; streaming: boolean }) {
  if (!text) return null;
  const shown = streaming ? safePartial(text) : text;
  return readsAsProse(shown)
    ? <AnswerProse className={streaming ? "aug-stream-in" : ""} text={shown} caret={streaming} />
    : <BriefProse className={streaming ? "aug-stream-in" : ""} text={shown} caret={streaming} />;
}

/** The one grid an answer rests on: one record is its figures in a line (only those its words leave out), anything more
 *  its chart or table, said as computed from the executed query. */
function Grid({ answer, pending, said, connectionId, onShowSource, note, chartEdit, chartSettings, sourceInFooter }: {
  sourceInFooter?: boolean;
  answer: AnswerEnvelope; pending: boolean; said: string; connectionId?: string; onShowSource?: ShowSource; note: string[];
  chartEdit?: (() => void) | null; chartSettings?: VizConfig | null;
}) {
  const grid = answer.grid && withoutTextCharts(answer.grid);
  if (!grid || !grid.columns.length) return pending ? <FigureSkeleton /> : null;
  const sql = answer.provenance.sql[answer.provenance.sql.length - 1] ?? null;
  const config = answer.chart?.chart_config;
  // Automatic single-result comparisons can arrive without an exhibit.
  // Respect authored parts, table requests and an explicit chart choice.
  if (!pending && !answer.error && !answer.caveats.length && !answer.parts?.length && !note.length
      && grid.rows.length === 1 && !chartSettings && !config?.x && !config?.y
      && (!answer.chart?.chart_type || answer.chart.chart_type === "auto")
      && !asksForTableOnly(answer.question) && !/\b(?:as a table|in tabular form)\b/i.test(answer.question)) {
    const support = supportingFigures({ ...grid, row_count: 1, column_units: unitsOf(config) });
    if (support) return (
      <div className="flex min-w-0 flex-col gap-1.5">
        <SupportingFigures tables={support} />
        {onShowSource && !sourceInFooter && (
          <Button variant="ghost" size="xs" className="self-end" onClick={() => onShowSource({
            columns: grid.columns, rows: grid.rows, sql, title: grid.caption || answer.headline,
          })}>Source data</Button>
        )}
      </div>
    );
  }
  if (!pending && !asksForTableOnly(answer.question) && isOneRecord(grid.columns, grid.rows)) {
    return <FindingFigures columns={grid.columns} row={grid.rows[0] ?? []} answer={said}
                           units={measureUnits(grid.columns, unitsOf(answer.chart?.chart_config))} />;
  }
  return (
    <div data-testid="answer-exhibit" className="flex flex-col gap-1.5" style={{ minWidth: 0 }}>
      <ResultFigure sourceInFooter={sourceInFooter} question={answer.question} columns={grid.columns} rows={grid.rows} sql={sql}
        chartType={answer.chart?.chart_type ?? null} chartConfig={answer.chart?.chart_config} shape={answer.provenance.path.kind}
        streaming={pending} connectionId={connectionId} onShowSource={onShowSource}
        chartEdit={chartEdit} chartSettings={chartSettings} key={chartSettings ? JSON.stringify(chartSettings) : undefined} />
      {/* No "Computed" label under the result (the user, 2026-11-30: "Remove the Computed label too"): the chart card
          says its source and rows; what the result is, is on the receipt. A note about where it came from stays. */}
      {!pending && note.length > 0 && (
        <div className="aug-fs-xs" data-testid="answer-grid-note" style={{ ...ROW, gap: 6, color: "var(--t3)" }}>{note.join(" · ")}</div>
      )}
    </div>
  );
}

/** An exhibit the envelope carried without the whole result behind it, as the result the exhibit organ draws. */
function findingOf(ex: AnswerEnvelope["exhibits"][number], i: number): ExhibitFinding {
  return {
    finding_id: `exhibit-${i + 1}`, title: ex.claim || ex.grid.caption || "Result", sql: "",
    columns: ex.grid.columns, rows: ex.grid.rows as (string | number | null)[][], row_count: ex.grid.rows.length,
    interpretation: "", key_numbers: [], chart_type: ex.chart.chart_type, chart_config: ex.chart.chart_config,
    column_units: unitsOf(ex.chart.chart_config) ?? null, is_significant: false,
  };
}

/** Follow-ups, folded until opened (the user, 2026-11-20: "Lets follow-ups be default collapsed"): questions only. */
export function AnswerOnward({ followups, onFollowUp }: {
  followups: string[]; onFollowUp?: (q: string) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div data-testid="answer-onward" className="flex flex-col gap-2">
      <Button variant="ghost" size="xs" aria-expanded={open} onClick={() => setOpen(o => !o)} className="self-start gap-1">
        {followups.length ? `Follow-ups · ${followups.length}` : "Follow-ups"}
        <span className={`text-zinc-500 transition-transform duration-150 inline-block ${open ? "rotate-180" : ""}`}>
          <Icon name="chevd" size={16} />
        </span>
      </Button>
      {open && (
        <>
          {followups.length > 0 && (
            <div className="flex flex-col gap-1">
              {followups.map((q, i) => (
                <Button key={i} variant="ghost" size="xs" onClick={() => onFollowUp?.(q)}
                  className="h-auto items-start justify-start gap-1.5 p-0 text-left whitespace-normal aug-text-sm font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent">
                  <span className="shrink-0 text-zinc-500 mt-0.5"><Icon name="next" size={16} /></span>
                  <span>{q}</span>
                </Button>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

// Match an explicit output instruction. "Read the orders table only" limits
// the data source and still needs the normal explanation.
function asksForTableOnly(question: string) {
  return /(?:^|[.!?]\s*|\b(?:return|show|give|display|provide)\s+(?:me\s+)?)(?:a\s+|the\s+)?table only[.!?]*\s*$/i.test(question);
}

export function AnswerView({
  answer, layout = "compact", live, animate = false, findings, resultsTotal, standsOut = [], showGrid = true, gridNote = [],
  alert, bodyNote, meta, drawn, evidence, how, foot, sourceInFooter, connectionId, onShowSource, onFollowUp, chartEdit, chartSettings, testId,
}: AnswerViewProps) {
  const pending = !!live?.pending;
  const bodyStreaming = !answer.body && live?.body != null && live.body !== "";
  const body = (answer.body || (bodyStreaming ? live!.body! : "")).replace(/\s*\(adhoc_\d+_\d+\)/g, "");
  const said = [answer.headline, answer.body].filter(Boolean).join(" ");
  const tableOnly = showGrid && !drawn && !answer.error && !answer.exhibits.length &&
    !!answer.grid?.columns.length && !!answer.grid.rows.length && asksForTableOnly(answer.question);
  const caveats = pending ? [] : unsaidCaveats({
    ...answer, headline: tableOnly ? "" : answer.headline, body: [tableOnly ? "" : answer.body, answer.gaps].join(" "),
  }).filter(c => !/^not independently challenged[.]?$/i.test(c.trim()));
  const gaps = answer.gaps.trim();
  const figures = answer.figures.filter(f => f.value.trim()).slice(0, 4);
  const FigureRow = layout === "compact" ? Tally : Figures;
  // the results a figure may be read from, each with its units: a bare "65723.02" is written as its column is
  const cited = answer.exhibits.map((ex, i) => findings?.[i] ?? findingOf(ex, i));
  const visible = visibleResults(cited);
  const plans = planExhibits(visible.map(({ grid, index }) => ({ grid, claim: answer.exhibits[index].claim })), answer.question);
  const figureResults = [
    ...cited.map(f => ({ columns: f.columns, rows: f.rows as unknown[][], units: measureUnits(f.columns, f.column_units) })),
    ...(answer.grid ? [{ columns: answer.grid.columns, rows: answer.grid.rows,
                         units: measureUnits(answer.grid.columns, unitsOf(answer.chart?.chart_config)) }] : []),
  ];

  return (
    <Brief>
      <div data-testid={testId ?? "answer-view"} data-layout={layout} className="flex flex-col gap-4" style={{ minWidth: 0 }}>
        {/* 1 · the headline, and any caution under it */}
        {!tableOnly && <Lead answer={answer} live={live} animate={animate} />}
        {alert}

        {drawn ?? (
          <>
            {/* 2 · the body */}
            {!tableOnly && <Body text={body} streaming={bodyStreaming} />}
            {bodyNote}
            {!tableOnly && !pending && standsOut.length > 0 && (
              <BriefSection label="What stands out"><BriefBullets items={standsOut} /></BriefSection>
            )}

            {/* 3 · the figures it rests on, and the period it read */}
            {!tableOnly && figures.length > 0 && (
              <FigureRow testId="answer-figures">
                {figures.map((f, i) => <Figure key={i} label={f.label} value={figureWords(f.value, f.label, figureResults)} sub={f.note || undefined} />)}
              </FigureRow>
            )}
            {meta}
            {/* the parts the conversation composed (`present`): fact rows, a status, a section — after the figures, in
                every door's card the same (2026-11-30: drawn above the headline here, and nowhere in the coworker) */}
            {!pending && (answer.parts?.length ?? 0) > 0 && (
              <AnswerParts parts={answer.parts as unknown as AnswerPart[]} onFollowUp={onFollowUp} />
            )}

            {/* 4 · the exhibits — each result it cites, with its claim — or the one grid */}
            {visible.length > 0 ? (
              <BriefSection>
                <Label right={resultsTotal != null ? `${visible.length} of ${resultsTotal} results drawn` : undefined}>Exhibits</Label>
                {withUniqueKeys(visible.map(({ grid, index }) => ({ ex: answer.exhibits[index], f: grid, original: cited[index] })), x => x.f.finding_id)
                  .map(([key, x], i) => (
                    <Exhibit key={key} plan={plans[i]} finding={x.f} original={x.original} claim={x.ex.claim} answer={said} onShowSource={onShowSource}
                             multiple={visible.length > 1} />
                  ))}
              </BriefSection>
            ) : showGrid && (
              <Grid sourceInFooter={sourceInFooter} answer={answer} pending={pending} said={said} connectionId={connectionId} onShowSource={onShowSource} note={gridNote}
                chartEdit={chartEdit} chartSettings={chartSettings} />
            )}
          </>
        )}
        {evidence}

        {/* 5 · what qualifies it, and what it could not see */}
        {caveats.length > 0 && (
          <div data-testid="answer-caveats" className="flex flex-col gap-1">
            {caveats.map(c => <BriefProse key={c} text={c} muted />)}
          </div>
        )}
        {!pending && gaps && (
          <div data-testid="answer-gaps">
            <BriefProse text={gaps} muted />
          </div>
        )}

        {/* 6 · what else is known of how it was answered — its sources, the frame it read the question through. The
            path itself ("A figure · answered by the conversation · quick — answering directly") is the receipt's, under
            the answer's source, never a line on the answer (the user, 2026-12-01: "unnecessary") */}
        {!pending && how && (
          <div data-testid="answer-how" className="flex flex-col gap-1.5">
            {how}
          </div>
        )}

        {/* 7 · the follow-ups, folded */}
        {!pending && answer.follow_ups.length > 0 && (
          <AnswerOnward followups={answer.follow_ups} onFollowUp={onFollowUp} />
        )}

        {/* 8 · the foot */}
        {!pending && foot}
      </div>
    </Brief>
  );
}

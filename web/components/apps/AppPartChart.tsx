"use client";

/**
 * A part of a custom app set up in the one chart editor (Arc CA, 2026-12-02 — the user: "each and every component is
 * editable just like a visualisation is"; "reuse the existing components that I used in visualisation edit").
 *
 * It is the editor an answer's chart opens (`VizEditorPanel` with `queryEditorModel`, rows only): the part's query has
 * already answered, so its rows are charted as they are, and what only another query could say is changed in the part's
 * Data instead. The setup is drawn in the page by the very code an answer's chart and a dashboard card are drawn by
 * (`shapeAnswer`, `queryChartSpec`, bundled into the frame as `pramanyx/apps/charts.bundle.js`).
 */
import { useMemo, useState } from "react";

import { VizEditorPanel } from "@/components/charts/VizEditorPanel";
import { queryEditorModel, type QueryDraft } from "@/components/charts/queryEditorModel";
import { availableChartTypes, type ChartType } from "@/components/charts/chartTypeInference";
import { kindOf } from "@/lib/dashboards/queryShown";
import { openingDraft, shapeAnswer, typedColumns } from "@/lib/dashboards/answerShape";
import { cleanLabel } from "@/lib/format";
import type { AppPartSetup } from "@/lib/apps/edits";

/** A query's rows as the frame last answered them. */
export interface AppRecords { columns: string[]; rows: unknown[][] }

const MARK_KIND: Record<string, ChartType> = { bar: "bar", line: "line", area: "area", point: "scatter", circle: "scatter" };

/** Where the editor opens for a part not yet set up in it: what its rows draw — the field a click on the page's chart
 *  chooses by along the bottom, its first number as the measure, its mark's kind — never a placeholder. */
export function openingSetup(records: AppRecords, opts: { select?: string; mark?: string; as?: "chart" | "table" | "figure" }): QueryDraft {
  const typed = typedColumns(records.columns, records.rows);
  const has = (c?: string) => (c && records.columns.includes(c) ? c : null);
  const x = has(opts.select) ?? typed.find(c => kindOf(c.type) === "date")?.name ?? typed.find(c => kindOf(c.type) === "text")?.name ?? null;
  const measure = typed.find(c => kindOf(c.type) === "number" && c.name !== x)?.name;
  // rows over time that also name a category are a series per category, never stacked into one unnamed bar
  const dated = !!x && kindOf(typed.find(c => c.name === x)?.type ?? "") === "date";
  const color = dated ? typed.find(c => kindOf(c.type) === "text" && c.name !== x)?.name ?? null : null;
  const draft = openingDraft({
    columns: typed, view: opts.as === "table" ? "table" : "chart", type: MARK_KIND[opts.mark ?? ""] ?? (color ? "line" : "bar"),
    across: false, fields: { x, measures: measure ? [measure] : [], color }, seed: {}, labels: false,
  });
  return opts.as === "figure" ? { ...draft, shown: { ...draft.shown, as: "figure" } } : draft;
}

export function AppPartChart({ title, query, records, setup, onSetup, anyKind = false, values }: {
  title: string;
  /** A canvas's values a view's row condition may compare with. */
  values?: { value: string; label: string }[];
  /** Offer every kind an answer's chart draws from these rows — a heatmap, a funnel — as a dashboard card's editor does.
   *  A canvas's query view draws them; a custom app's part is drawn inside its page by the page's own kinds. */
  anyKind?: boolean;
  query: string;
  records: AppRecords | null;
  /** The part's setup as kept or drafted; null while the page draws it its own way. */
  setup: AppPartSetup | null;
  onSetup: (next: AppPartSetup) => void;
}) {
  const typed = useMemo(() => (records ? typedColumns(records.columns, records.rows) : []), [records]);
  const draft = useMemo<QueryDraft | null>(() => (setup ? { shown: setup.shown, viz: setup.viz ?? {} } : null), [setup]);
  const shaped = useMemo(() => {
    if (!draft || !records) return null;
    try { return shapeAnswer(typed, records.rows, draft.shown, { transform: draft.viz.transform as never }); }
    catch { return null; }
  }, [draft, records, typed]);
  const [texts, setTexts] = useState({ yMin: String(setup?.viz?.yMin ?? ""), yMax: String(setup?.viz?.yMax ?? "") });
  if (!records) return <div className="aug-fs-sm" style={{ padding: "8px 14px", color: "var(--t3)" }}>Reading {query}…</div>;
  if (!draft) return null;
  const model = queryEditorModel({
    title, draft, columns: typed, shaped, texts, setText: (which, text) => setTexts(t => ({ ...t, [which]: text })),
    commit: next => onSetup({ query, shown: next.shown, viz: next.viz }),
    // the kinds its rows can be drawn as, read off the rows themselves (as an answer's chart offers them) — whatever it is
    // drawn as now, a table included, so a cohort's rows reach a heatmap from the table every view starts as
    rowsOnly: { otherKinds: anyKind ? availableChartTypes(records.columns, records.rows) : [],
      canPivot: false, label: cleanLabel },
    values,
    dataset: <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>Its rows: <span style={{ fontFamily: "var(--font-mono)" }}>{query}</span>, as Data sets it.</span>,
  });
  return <div data-testid="app-part-chart"><VizEditorPanel model={model} docked onClose={() => {}} /></div>;
}

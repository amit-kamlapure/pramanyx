"use client";

/**
 * A query view (Arc CA, queries and events — the user, 2026-12-02, after Appsmith: "Queries and events first").
 *
 * One of the canvas's named queries — a governed metric or an object query — asked through the door a custom app's call
 * goes through (`POST /apps/call`, as the reader, under their row policies), with the canvas's filters followed into it
 * and any value its conditions read; drawn as the one chart editor set it up, by the very code an answer's chart and a
 * dashboard card are drawn by (`shapeAnswer`, `queryChartSpec`). A click on a mark or a row is its event, handed to the
 * canvas, which cuts itself, sets a value or opens a page.
 */
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";

import { SqlResultTable } from "@/components/AugTable";
import { VegaChart } from "@/components/charts/vega/VegaChart";
import { readVegaTokens } from "@/components/charts/vega/config";
import { chartOptionsOf, type VizConfig } from "@/components/charts/vizConfig";
import { getApiBase } from "@/lib/config";
import { usePublication, type Publication } from "./PublishedVisuals";
import { appCall, type QueryShown } from "@/lib/api";
import { offsetDay, withArgRefs } from "@/lib/dashboards/argRefs";
import { shapeAnswer, typedColumns, viewRows } from "@/lib/dashboards/answerShape";
import { valuesRead } from "@/lib/dashboards/values";
import { pickOf } from "@/components/charts/selection";
import { isOtherKind, keepsTop, queryChartSpec, queryGrid, queryLookOf, type QueryChart } from "@/lib/dashboards/queryChart";
import { Chart } from "@/components/Chart";
import { TYPE_TO_HINT, type ChartType } from "@/components/charts/chartTypeInference";
import type { DashboardQueryDef } from "@/lib/dashboards/catalog";
import { ShapedFigure } from "@/components/figures/ShapedFigure";
import { useMeasured } from "@/components/dashboards/cellBox";

/** A query's answer: its columns and rows, and what a click on its groups cuts a canvas by. */
export interface QueryAnswer {
  truncated?: boolean;
  columns: string[];
  rows: unknown[][];
  byColumn: { table: string; column: string } | null;
  unfollowed: string[];
  /** What the platform said of the answer: a cohort's cells the data has not reached, left empty. */
  said?: string[];
  /** Each column's unit as the platform knows it — a share, money — so the table writes 99.4%, never 0.994. */
  units?: Record<string, string>;
}

type Arg = Record<string, unknown>;

/** A latitude and a longitude, by name — where a point map's place is. */
const PLACE_LAT = /(^|_)(lat|latitude)$/i;
const PLACE_LON = /(^|_)(lon|lng|long|longitude)$/i;

/** What a canvas value holds now, as a query reads it — the value itself; nothing while it waits on a choice, is still
 *  being read, or is refused (2026-12-03: a view handed the pieces' `{value}` itself to its query, so a cohort's cell
 *  asked period `NaN` and a condition compared with an object). */
export const heldNow = (now: { value: unknown } | { waiting: string } | { reading: true } | { refused: string }): unknown =>
  "value" in now ? now.value : undefined;

/** A query's arguments as asked now: each condition that reads a value given that value, or left out (and said) while
 *  the value has none; the canvas's filters beside them. */
export function askedArgs(def: DashboardQueryDef, valueOf: (name: string) => unknown, focus: unknown[],
  kindOf: (name: string) => string | undefined = () => undefined): { args: Arg | null; waiting: string[] } {
  // a query written as SQL (2026-12-03): each value it names as {{name}} sent with its kind, bound by the engine — one
  // holding nothing sent as nothing, NULL in the statement, so the SQL says what nothing means
  // (`({{centre}} IS NULL OR …)`). The canvas's filters do not reach a statement of one's own.
  if (def.op === "sql") {
    const sql = String(def.args.sql ?? "");
    const names = valuesRead(sql);
    const held = (n: string) => { const v = valueOf(n); return v === undefined || v === "" || (Array.isArray(v) && !v.length) ? null : v; };
    return { args: { sql, ...(names.length ? { values: Object.fromEntries(names.map(n => [n, { kind: kindOf(n) ?? "text", value: held(n) }])) } : {}) }, waiting: [] };
  }
  const waiting: string[] = [];
  const filters = (Array.isArray(def.args.filters) ? def.args.filters as Arg[] : []).flatMap(f => {
    if (typeof f.value_from !== "string") return [f];
    const v = valueOf(f.value_from);
    if (v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length)) { waiting.push(f.value_from); return []; }
    const { value_from: _from, offset_days: days, ...rest } = f;
    void _from;
    return [Array.isArray(v) ? { ...rest, op: rest.op === "not_in" ? "not_in" : "in", values: v } : { ...rest, value: offsetDay(v, days as number | undefined) }];
  });
  // a cohort's cell read from the canvas's values: not asked at all until each is chosen — never as another cell
  const cell = withArgRefs({ ...def.args, filters, ...(focus.length ? { focus } : {}) }, valueOf);
  return { args: cell.waiting.length ? null : cell.args, waiting: [...waiting, ...cell.waiting] };
}

/** Ask a named query, again whenever what it is asked with changes. */
/** Each query's answers, kept for the canvas (2026-12-03, the user: "the Viz editor load takes a lot of time… Do we need
 *  cache all the data/SQL outputs to let the dashboard function superfast?"): an answer is asked once for what was asked
 *  — the connection, the kind and the arguments — and shared by every view and the editor that ask the same, for
 *  `ANSWER_KEEP_MS`. One asked while it is on its way waits for it rather than going out again. "Read just now" lets
 *  every kept answer go (`forgetAnswers`), and each view asks again. */
const ANSWER_KEEP_MS = 10 * 60_000;
type Got = { answer: QueryAnswer | null; error: string; at: number };
const ANSWERS = new Map<string, Got>();
const ASKING = new Map<string, Promise<Got>>();
/** The last key answered for each query as written — what the editor reads when any answer of it will do. */
const LATEST = new Map<string, string>();
let epoch = 0;
const listeners = new Set<() => void>();

/** Let every kept answer go: each view reading one asks again (the canvas's "Read just now"). */
export function forgetAnswers(): void {
  ANSWERS.clear(); LATEST.clear(); epoch++;
  listeners.forEach(l => l());
}
const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };
const epochNow = () => epoch;

function freshAnswer(key: string) {
  const kept = ANSWERS.get(key);
  return kept && Date.now() - kept.at < ANSWER_KEEP_MS ? kept : undefined;
}

// A saved private observation must be reauthorized by Workers on each open.
async function receipt(conn: string, args: Arg): ReturnType<typeof appCall> {
  const url = getApiBase() + "/cloud-workers/" + encodeURIComponent(conn) + "/canvas-receipt";
  const response = await fetch(url, { method: "POST", cache: "no-store",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(args) });
  if (!response.ok) return { ok: false, error: "Saved sample unavailable. Check access in Schedules & alerts → Metric checks." };
  return response.json();
}

export function canvasAnswer(conn: string, op: string, args: Arg) {
  return op === "metric" && args.worker_receipt ? receipt(conn, args) : appCall(conn, op, args);
}

// A published view can share an in-flight request only inside this opening.
// It cannot reuse the editor's results or populate its column suggestions.
const publishedRequests = new WeakMap<Publication, Map<string, Promise<Got>>>();
function asked(key: string, written: string, publication: Publication | null): Promise<Got> {
  const kept = publication ? undefined : freshAnswer(key);
  if (kept) return Promise.resolve(kept);
  const pending = publication ? publishedRequests.get(publication) ?? new Map<string, Promise<Got>>() : ASKING;
  if (publication) publishedRequests.set(publication, pending);
  const going = pending.get(key);
  if (going) return going;
  const [conn, op, args] = JSON.parse(key) as [string, string, Arg];
  const load = () => canvasAnswer(conn, op, args);
  const p = (publication ? publication.read(load) : load()).then((out): Got => {
    if (!out.ok) return { answer: null, error: out.error ?? "The query was refused.", at: Date.now() };
    const r = (out.result ?? {}) as { truncated?: boolean; columns?: string[]; rows?: unknown[][]; by_column?: { table: string; column: string }; unfollowed?: string[]; said?: unknown;
      units?: Record<string, string> };
    return { error: "", at: Date.now(), answer: { truncated: r.truncated, columns: r.columns ?? [], rows: r.rows ?? [], byColumn: r.by_column ?? null, unfollowed: r.unfollowed ?? [],
      said: Array.isArray(r.said) ? r.said.map(String) : [], units: r.units ?? {} } };
  }).then(got => {
    pending.delete(key);
    // a refusal is not kept: asked again, it may read
    if (!publication && got.answer && !args.worker_receipt) { ANSWERS.set(key, got); LATEST.set(written, key); }
    return got;
  }, (e: unknown): Got => { pending.delete(key); return { answer: null, error: (e as Error)?.message ?? String(e), at: Date.now() }; });
  pending.set(key, p);
  return p;
}

/** A query's answer as asked — the one kept for it when there is one, at once. With `anyAnswer`, any answer kept for the
 *  same query will do (the chart editor reads its columns, whatever a reader picked on the canvas). */
export function useQueryAnswer(connectionId: string, def: DashboardQueryDef | null, args: Arg | null, opts: { anyAnswer?: boolean } = {}):
  { answer: QueryAnswer | null; error: string; reading: boolean } {
  const ep = useSyncExternalStore(subscribe, epochNow, epochNow);
  const publication = usePublication();
  const written = def ? JSON.stringify([connectionId, def.op, def.args]) : "";
  const own = def && args ? JSON.stringify([connectionId, def.op, args]) : "";
  const latest = !publication && opts.anyAnswer && written ? LATEST.get(written) : undefined;
  const key = latest && ANSWERS.has(latest) ? latest : own;
  const kept = key && !publication ? freshAnswer(key) : undefined;
  const [got, setGot] = useState<{ key: string; ep: number; publication: Publication | null; answer: QueryAnswer | null; error: string } | null>(null);
  useEffect(() => {
    if (!key) return;
    let live = true;
    void asked(key, written, publication).then(g => { if (live) setGot({ key, ep, publication, answer: g.answer, error: g.error }); });
    return () => { live = false; };
  }, [key, written, ep, publication]);
  const now = got && got.key === key && got.ep === ep && got.publication === publication ? got : kept;
  return { answer: now?.answer ?? null, error: now?.error ?? "", reading: !!key && !now };
}

export function QueryViewPiece({ label, answer, error, reading, waiting, shown, viz, emphasis, onClick }: {
  label: string;
  answer: QueryAnswer | null; error: string; reading: boolean;
  /** The values its query waits for, by label. */
  waiting: string[];
  shown: QueryShown; viz: VizConfig;
  /** The values a reader picked on it, lit while the rest dim. */
  emphasis: unknown[] | null;
  /** Its event, when it has one: what a click on a mark or a row hands the canvas — the value along its bottom or in its
   *  first column, and each column of what was clicked (a heatmap's cell: its cohort and its period). */
  onClick?: (value: unknown, row: Record<string, unknown>) => void;
}) {
  const typed = useMemo(() => (answer ? typedColumns(answer.columns, answer.rows) : []), [answer]);
  const shaped = useMemo(() => {
    if (!answer) return null;
    // the answer's units ride along: a share is written as a share, money in its unit (2026-12-03: a figure of a share read "0.096")
    try { return shapeAnswer(typed, answer.rows, shown, { transform: viz.transform as never, units: answer.units ?? null }); } catch { return null; }
  }, [answer, typed, shown, viz]);
  // any kind an answer's chart draws — a heatmap, a funnel — drawn as a dashboard card draws one (`DashboardTile`): its
  // points as a grid, every series kept (a cohort's grid is every cohort, never its largest five)
  const anyKind = !!shaped && shaped.as !== "table" && shaped.as !== "figure" && isOtherKind(viz.type);
  const every = useMemo(() => {
    if (!anyKind || !answer) return null;
    try {
      // a grid keeps every row; a split into lines or bars keeps the top the person chose
      const top = keepsTop(viz.type) ? shown.top : Number.MAX_SAFE_INTEGER;
      const all = shapeAnswer(typed, answer.rows, { ...shown, top }, { transform: viz.transform as never });
      return all.as === "table" || all.as === "figure" ? null : all as QueryChart;
    } catch { return null; }
  }, [anyKind, answer, typed, shown, viz]);
  // rows drawn as the platform returned them keep the platform's order — a funnel's steps in the order a journey takes
  // them, never by name (2026-12-02: cart, department, product, purchase); summed or reshaped, the shaped points
  const grid = useMemo(() => {
    if (!every || !answer) return null;
    // the rows the view keeps, worked out and added up, as every other way it is drawn reads them
    const view = viewRows(answer.columns, answer.rows, shown);
    const at = (n: string) => view.names.indexOf(n);
    const cols = [shown.x, ...(shown.split ? [shown.split] : []), shown.series[0]?.column ?? ""];
    const plain = !shown.summed && !shown.running && (!viz.transform || viz.transform === "none")
      && shown.series.length === 1 && cols.every(c => c && at(c) >= 0);
    const kept = view.rows;
    // a point map is each row a place: its name, where it is, the number its colour reads and the one its size reads
    // (2026-12-03, Fulfilment Ops Command: centres sized by orders shipped, coloured by a breach rate) — never summed
    if (String(viz.type) === "point-map") {
      const lat = view.names.find(c => PLACE_LAT.test(c)), lon = view.names.find(c => PLACE_LON.test(c));
      const placed = [shown.x, lat, lon, shown.split, shown.series[0]?.column]
        .filter((c, i, all): c is string => !!c && at(c) >= 0 && all.indexOf(c) === i);
      return { columns: placed, rows: kept.map(r => placed.map(c => r[at(c)])) };
    }
    // and only the series the chart keeps: a split's top values, when the person chose some
    const si = shown.split ? at(shown.split) : -1;
    const series = si >= 0 ? new Set(every.series) : null;
    const drawn = series ? kept.filter(r => series.has(String(r[si]))) : kept;
    return plain ? { columns: cols, rows: drawn.map(r => cols.map(c => r[at(c)])) } : queryGrid(every, shown);
  }, [every, answer, shown, viz]);
  const spec = useMemo(() => {
    if (!shaped || shaped.as === "table" || shaped.as === "figure" || anyKind) return null;
    const t = readVegaTokens();
    return queryChartSpec(shaped as QueryChart, shown, { palette: t.palette, other: t.deemph }, emphasis, undefined,
      chartOptionsOf(viz), queryLookOf(viz));
  }, [shaped, shown, viz, emphasis, anyKind]);
  const said = [
    ...(answer?.said ?? []),
    ...(waiting.length ? [`Not cut by ${waiting.join(", ")} until a value is chosen.`] : []),
    ...(answer?.unfollowed ?? []),
    // what is said is of what is drawn: every series, when an answer's chart draws them all
    ...(every ? every.said : shaped && "said" in shaped ? shaped.said : []),
  ];
  const foot = said.length > 0 && (
    <div className="aug-fs-xs" data-testid="query-view-said" style={{ color: "var(--t3)" }}>{said.join(" ")}</div>
  );
  if (error) return <div className="aug-fs-sm" data-testid="query-view-error" style={{ color: "var(--t2)" }}>{label} could not be read: {error}</div>;
  if (reading && !answer) return <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>Reading {label}…</div>;
  if (!answer && waiting.length) {
    return <div className="aug-fs-sm" data-testid="query-view-waiting" style={{ color: "var(--t3)" }}>
      {label} waits for {waiting.join(" and ")}: choose {waiting.length > 1 ? "them" : "it"} — a click on the chart that sets {waiting.length > 1 ? "them" : "it"}, or the control.
    </div>;
  }
  if (!shaped) return <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>{label} has nothing to draw.</div>;
  if (shaped.as === "figure") {
    return (
      <div data-testid="query-view-figure" style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <ShapedFigure shaped={shaped} label={label} caption={shown.label} big />
        {(waiting.length > 0 || (answer?.unfollowed ?? []).length > 0 || (answer?.said ?? []).length > 0) && foot}
      </div>
    );
  }
  if (shaped.as === "table") {
    const names = shaped.columns.map(c => c.name);
    // its first rows after its sort, when it shows only some (a shortlist's first three)
    const rows = viz.top ? shaped.rows.slice(0, viz.top) : shaped.rows;
    return (
      <div data-testid="query-view-table" style={{ display: "flex", flexDirection: "column", gap: 4, minHeight: 0, height: "100%" }}>
        <div style={{ cursor: onClick ? "pointer" : undefined, minHeight: 0, flex: 1 }}>
          <TableIn columns={names} rows={rows} signals={viz.signals ?? null} units={answer?.units ?? null}
            onRowPick={onClick ? i => { if (rows[i]) onClick(rows[i][0], Object.fromEntries(names.map((n, j) => [n, rows[i][j]]))); } : undefined} />
        </div>
        {foot}
      </div>
    );
  }
  if (grid) return <EngineChartIn grid={grid} viz={viz} foot={foot} onClick={onClick} />;
  return <ChartIn spec={spec} foot={foot} x={shown.x} onClick={onClick} />;
}

/** What a click on a grid's mark stands for, by the grid's own columns — a day as its ISO day, whatever the chart made of
 *  it; null for a mark that is no cell of the grid (an axis, a legend). */
export function rowOf(datum: Record<string, unknown> | null | undefined, columns: string[]): Record<string, unknown> | null {
  if (!datum || !columns.length || !columns.every(c => c in datum)) return null;
  return Object.fromEntries(columns.map(c => {
    const v = datum[c];
    return [c, v instanceof Date ? v.toISOString().slice(0, 10) : v];
  }));
}

/** An answer's chart kind, in the room its cell gives it. */
function EngineChartIn({ grid, viz, foot, onClick }: {
  grid: { columns: string[]; rows: unknown[][] }; viz: VizConfig; foot: React.ReactNode;
  onClick?: (value: unknown, row: Record<string, unknown>) => void;
}) {
  const [room, size] = useMeasured<HTMLDivElement>();
  const height = Math.max(160, Math.floor(size.height || 260));
  return (
    <div data-testid="query-view-chart" data-kind={String(viz.type ?? "")} style={{ display: "flex", flexDirection: "column", gap: 4, height: "100%", minHeight: 0 }}>
      <div ref={room} style={{ flex: 1, minHeight: 160, overflow: "hidden" }}>
        {/* the engine draws the grid with its measure named — never re-aggregated, as a chart's settings with a measure
            would (2026-12-02: a cohort's grid collapsed to one line); what an answer's card draws another kind with */}
        <Chart columns={grid.columns} rows={grid.rows} measure={grid.columns[grid.columns.length - 1]}
          chartType={TYPE_TO_HINT[String(viz.type) as ChartType] ?? String(viz.type)} chrome={false}
          showLabels={!!viz.showLabels} fitHeight={height} title={String(viz.type ?? "chart")}
          onSelect={onClick ? d => {
            const row = rowOf(d, grid.columns);
            if (row) { onClick(row[grid.columns[0]], row); return; }
            // a funnel's stage, a treemap's tile: a mark that names its own field, mapped back to the column it was drawn from
            const pick = pickOf(d, grid.columns, grid.rows, String(viz.type ?? ""));
            if (pick) onClick(pick.value, { [pick.field]: pick.value });
          } : undefined} />
      </div>
      {foot}
    </div>
  );
}

/** A table that scrolls inside the room its cell gives it — never past the piece's own edge (2026-12-02: a cohort's
 *  rows ran over the canvas below a fixed 600px). */
function TableIn({ columns, rows, signals, units, onRowPick }: {
  columns: string[]; rows: (string | number | boolean | null)[][]; signals: VizConfig["signals"] | null; units: Record<string, string> | null;
  onRowPick?: (row: number) => void;
}) {
  const [room, size] = useMeasured<HTMLDivElement>();
  const height = Math.max(120, Math.floor(size.height || 320));
  return (
    <div ref={room} style={{ height: "100%", minHeight: 120, overflow: "auto" }}>
      <SqlResultTable columns={columns} rows={rows} maxHeight={Math.max(80, height - 42)} signals={signals ?? null} columnUnits={units} onRowPick={onRowPick} />
    </div>
  );
}

/** A chart that takes the room its cell gives it — never a fixed height that spills over the piece below. */
function ChartIn({ spec, foot, x, onClick }: {
  spec: Record<string, unknown> | null; foot: React.ReactNode; x: string; onClick?: (value: unknown, row: Record<string, unknown>) => void;
}) {
  const [room, size] = useMeasured<HTMLDivElement>();
  const height = Math.max(120, Math.floor(size.height || 220));
  return (
    <div data-testid="query-view-chart" style={{ display: "flex", flexDirection: "column", gap: 4, height: "100%", minHeight: 0 }}>
      <div ref={room} style={{ flex: 1, minHeight: 120, overflow: "hidden" }}>
        {spec && <VegaChart spec={spec} height={height} onSelect={onClick ? d => onClick(d.xr ?? d.x, { [x]: d.xr ?? d.x }) : undefined} />}
      </div>
      {foot}
    </div>
  );
}

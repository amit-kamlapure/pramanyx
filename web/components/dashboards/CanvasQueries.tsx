"use client";

/**
 * A canvas's named queries, and a query view's setup (Arc CA, queries and events — the user, 2026-12-02, after Appsmith:
 * "Queries and events first").
 *
 *   - A query is named once on the canvas — a governed metric, or an entity's objects measured and grouped — and read by
 *     any number of query views; changed in the Data tab's SQL editor — SQL only, no setup without it (2026-12-04) —
 *     every view that reads it reads the change.
 *   - A query view says which query it draws, is set up in the one chart editor (`AppPartChart`, rows only), and says what
 *     a click on it does — its event: cut the canvas by what was clicked, set a value to it, or open a page filtered to it.
 */
import { initialReport, reportMapping, type ReportMapping } from "@/lib/dashboards/queryReport";
import { metricKey, useReportMetrics } from "./QueryReport";
import { Checkbox } from "@/components/ui/checkbox";
import { useContext } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { AppPartChart } from "@/components/apps/AppPartChart";
import { Pick, Row, Words, keeping } from "@/components/dashboards/PieceSetup";
import { DataTabShown, pagesOf } from "@/components/dashboards/dataTab";
import { askedArgs, useQueryAnswer } from "@/components/dashboards/QueryViewPiece";
import { getMetrics, type QueryShown } from "@/lib/api";
import type { VizConfig } from "@/components/charts/vizConfig";
import { MAX_CLICK_VALUES, MAX_LABEL, type DashboardQueryDef } from "@/lib/dashboards/catalog";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { isValueRef } from "@/lib/dashboards/argRefs";
import { QUERY_DEFAULT } from "@/lib/dashboards/queryShown";

type Props = Record<string, unknown>;

const words = (id: string) => id.replace(/[_-]+/g, " ");

/** "a, b and c". */
const listWords = (xs: string[]) => (xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`);

/** What a query asks, in a few words: "Revenue · with Units sold beside it · by category · weekly · against the period before". */
export function queryWords(def: DashboardQueryDef, values?: DashboardSpec["values"]): string {
  const a = def.args;
  // a value an argument reads, by its label: "the reader's Steps"
  const named = (v: unknown) => (isValueRef(v) ? `${values?.[v.value_from]?.label ?? words(v.value_from)}` : "");
  if (def.op === "funnel") {
    const steps = Array.isArray(a.steps) ? (a.steps as unknown[]).map(String) : [];
    const stepWords = isValueRef(a.steps) ? `steps from ${named(a.steps)}` : steps.length ? steps.join(" → ") : "no steps yet";
    const split = isValueRef(a.by) ? ` · by ${named(a.by)}` : a.by ? ` · by ${words(String(a.by).split(".").pop() ?? "")}` : a.grain ? ` · by the ${String(a.grain)} entered` : "";
    return `${words(String(a.object_type ?? ""))} funnel · ${stepWords}${split}`;
  }
  if (def.op === "sql") return "Your own SQL";
  if (def.op === "cohort") {
    return `${words(String(a.object_type ?? ""))} cohorts · each ${words(String(a.key ?? "…").split(".").pop() ?? "")} · by ${String(a.grain ?? "month")}`;
  }
  const what = def.op === "metric" ? words(String(a.metric ?? "")) : def.op === "rows" ? `${words(String(a.entity ?? ""))}, each one`
    : `${words(String(a.object_type ?? ""))} objects`;
  const by = Array.isArray(a.by) && a.by.length ? ` · by ${(a.by as string[]).map(b => words(b.split(".").pop() ?? b)).join(", ")}` : "";
  const grain = a.grain ? ` · ${a.grain}ly`.replace("dayly", "daily") : "";
  // a query fitted says what it fits (2026-12-03): "fitted: units with the share of sales off retail"
  const fit = def.op === "query" && a.fit && typeof a.fit === "object" ? a.fit as { y?: string; x?: string; per?: string } : null;
  const fitted = fit?.y && fit.x ? ` · fitted: ${words(fit.y)} with ${fit.per ? `the share of ${words(fit.x)} off ${words(fit.per)}` : words(fit.x)}` : "";
  // what is read beside it and what it is compared with (2026-12-04): the metrics beside a metric, the objects counted in
  // the same rows, each against the whole, and the period before or a year before — as its setup says them
  const beside = def.op === "metric" && Array.isArray(a.metrics)
    ? (a.metrics as unknown[]).map(String).filter(m => m && m !== String(a.metric ?? "")) : [];
  const counted = Array.isArray(a.counts) ? (a.counts as { object_type?: string }[]).map(c => words(String(c.object_type ?? ""))).filter(Boolean) : [];
  const alongside = [...beside.map(words), ...counted.map(c => `${c} counted`)];
  const besideWords = alongside.length ? ` · with ${listWords(alongside)} beside it` : "";
  const whole = a.with_whole ? " · each against the whole" : "";
  const compared = a.compare === "prior" ? " · against the period before" : a.compare === "year" ? " · against a year before" : "";
  return `${what}${besideWords}${by}${grain}${whole}${compared}${fitted}`;
}

/** What a query asks as it starts, for each kind: a funnel over the last thirty days, twelve monthly cohorts. */
export function firstArgs(op: DashboardQueryDef["op"]): Record<string, unknown> {
  if (op === "metric") return { grain: "week" };
  // the last thirty days up to whenever it is read — never two fixed days that go stale on a canvas (2026-12-03)
  if (op === "funnel") return { steps: [], in_last: 30 };
  if (op === "cohort") return { grain: "month", cohorts: 12, periods: 12, measures: [] };
  if (op === "rows") return { columns: [], limit: 50 };
  if (op === "sql") return { sql: "" };
  return { measures: [{ name: "count", agg: "count" }] };
}

/** A first query for a canvas: the connection's first governed metric, by week — the person sets it up from there. */
export async function firstQuery(connectionId: string): Promise<DashboardQueryDef | null> {
  const ms = await getMetrics(connectionId).catch(() => []);
  const m = ms.find(x => !x.connection || x.connection === connectionId);
  return m ? { label: m.label || words(m.name), op: "metric", args: { metric: m.name, grain: "week" } } : null;
}

/** A view of a query as it starts: its rows as a table, set up from there in the one chart editor. */
export const FIRST_SHOWN: QueryShown = { ...QUERY_DEFAULT, as: "table", summed: false };

/** A split's column, as a funnel's or a cohort's rows name it: the property's last part. */
const splitColumn = (d: DashboardQueryDef | null): string => {
  const by = d?.args.by;
  const one = Array.isArray(by) ? by[0] : by;
  return typeof one === "string" ? one.split(".").pop() ?? "" : "";
};

/** A view's setup carried to another query of the same kind — its columns, conditions and chart kept, the split's column
 *  renamed to the new query's (the traffic source's table becomes the browser's) — or null: another kind of query
 *  returns other columns, and starts from its rows (2026-12-03: switching a table from one funnel to its copy lost its
 *  columns and its row condition). */
export function carriedShown(shown: QueryShown, from: DashboardQueryDef | null, to: DashboardQueryDef | null): QueryShown | null {
  if (!from || !to || from.op !== to.op) return null;
  const was = splitColumn(from), now = splitColumn(to);
  // a metric's columns are named by the metric — its value, its prior, its change — so another metric is read by its
  // own (2026-12-03: a figure copied from dispatch on time to delivery on time read "—", its value still "dispatch…")
  const mWas = from.op === "metric" ? String(from.args.metric ?? "") : "", mNow = to.op === "metric" ? String(to.args.metric ?? "") : "";
  const metricMoved = !!mWas && !!mNow && mWas !== mNow;
  if ((!was || !now || was === now) && !metricMoved) return shown;
  const swap = (c: string) => (was && now && c === was ? now
    : metricMoved && (c === mWas || c.startsWith(`${mWas}_`)) ? `${mNow}${c.slice(mWas.length)}` : c);
  return { ...shown, x: swap(shown.x), split: swap(shown.split), sort: swap(shown.sort), columns: shown.columns.map(swap),
    series: shown.series.map(x => ({ ...x, column: swap(x.column) })), ...(shown.where ? { where: shown.where.map(c => ({ ...c, column: swap(c.column) })) } : {}) };
}

/** A query view's setup: the query it draws, its chart in the one chart editor, and its event. */
export function QueryViewSetup({ p, spec, connectionId, schema, set }: {
  p: Props; spec: DashboardSpec; connectionId: string; schema?: string; set: (patch: Props, note: string) => void;
}) {
  const dataTab = useContext(DataTabShown);
  const name = String(p.query ?? "");
  const def = spec.queries?.[name] ?? null;
  const queries = Object.entries(spec.queries ?? {}).map(([value, d]) => ({ value, label: d.label }));
  // the rows the chart editor sets up: the query as asked with its values as they start, no canvas filter
  // set up over the rows as the canvas starts: each value at its start (a cell's cohort and month as first chosen)
  const start = (n: string) => (spec.values?.[n] as { value?: unknown } | undefined)?.value;
  const { args } = def ? askedArgs(def, start, [], n => spec.values?.[n]?.kind) : { args: null };
  // any answer of the query the canvas already holds will do: the editor sets up its columns, whatever a reader picked
  // (2026-12-03: it asked again with each value's start, and a slow query held the editor ~35 s)
  const { answer } = useQueryAnswer(connectionId, def, args, { anyAnswer: true });
  const records = answer ? { columns: answer.columns, rows: answer.rows } : null;
  const shown = (p.shown ?? FIRST_SHOWN) as QueryShown;
  const viz = (p.viz ?? {}) as VizConfig;
  const click = (p.on_click ?? null) as { do: string; value?: string; page?: string; set?: Record<string, string> } | null;
  const columns = (records?.columns ?? []).map(c => ({ value: c, label: c.replace(/_/g, " ") }));
  const values = Object.entries(spec.values ?? {}).map(([value, v]) => ({ value, label: v.label }));
  const pages = pagesOf(spec.elements, false).map(t => ({ value: t.key, label: t.label }));
  const by = def && Array.isArray(def.args.by) ? String((def.args.by as unknown[])[0] ?? "") : "";
  const parsed = reportMapping.safeParse(shown.report);
  const report = parsed.success && def?.op === "sql" ? parsed.data : null;
  const catalogue = useReportMetrics({connectionId,schema}, !!report);
  const update = (changes:Partial<ReportMapping>) => set({shown:{...shown,report:{...(report ?? initialReport),...changes}}},"Updated report");
  const fields = (label:string, field:"label"|"value"|"baseline") => report && <Row label={label}>
    <Pick label={label} none="Choose column" value={report[field]} options={columns} onPick={v=>update({[field]:v})}/>
  </Row>;
  const cuts = !!by && shown.x === by.split(".").pop();
  return (
    <>
      <Row label="Label"><Words label="Label" value={String(p.label ?? "")} max={MAX_LABEL} onSave={v => set({ label: v }, "a query view's label written by hand")} /></Row>
      <Row label="Query" hint="One of the canvas's queries: its SQL is in the Data tab. Changed there, every view that reads it changes.">
        <Pick label="Query" value={name} options={queries} onPick={v => {
          const carried = report ? null : carriedShown(shown, def, spec.queries?.[v] ?? null);
          set(carried ? { query: v, shown: carried } : { query: v, shown: FIRST_SHOWN, viz: null }, "a query view's query chosen by hand");
        }} />
        {def && dataTab?.showQuery && (
          <div><Button size="xs" variant="ghost" data-testid="query-view-open-sql" onClick={() => dataTab.showQuery?.(name)}>
            <Icon name="sql" size={13} /> Open its SQL
          </Button></div>
        )}
      </Row>
      {def?.op === "sql" && <Row label="Display">
        <Pick label="Display" value={report?.kind ?? "standard"} options={[
          {value:"standard", label:"Table, figure or chart"}, {value:"figure",label:"Figure with usual range"},
          {value:"compare",label:"Comparison"}, {value:"table",label:"Report table"},
        ]} onPick={v=>{
          if(v==="standard") { const {report: removed,...rest}=shown; set({shown:rest},"Use chart setup"); }
          else update({kind:v as ReportMapping["kind"], label:"", value:"", baseline:"", dimensions:[]});
        }}/>
      </Row>}
      {report ? <>
        {report.kind !== "table" && <>
          {fields(report.kind==="figure" ? "Date" : "Group","label")}
          {fields(report.kind==="figure" ? "Measure" : "Current","value")}
          {report.kind==="compare" && fields("Baseline","baseline")}
          <Row label="Rows per group" hint={report.kind==="figure" ? "The latest date is compared with the mean ± one standard deviation of all earlier dates. Include at least four comparable dates." : "Use Sum only for additive measures."}>
            <Pick label="Rows per group" value={report.aggregation} options={[
              {value:"unique",label:"One row"}, {value:"sum",label:"Sum"}, {value:"mean",label:"Average"}]}
              onPick={v=>update({aggregation:v as ReportMapping["aggregation"]})}/>
          </Row>
          <Row label="Unit"><Pick label="Unit" none="Number" value={report.unit} options={["EUR","USD","GBP","INR","percent","ratio"].map(value=>({value,label:value}))} onPick={unit=>update({unit})}/></Row>
          <Row label="Drill down" hint="Choose up to three dimensions. Readers can select a group before drilling down.">
            {columns.filter(c=>![report.label,report.value,report.baseline].includes(c.value)).map((c,i)=>
              <label key={i} className="flex items-center gap-2"><Checkbox checked={report.dimensions.includes(c.value)}
                disabled={report.dimensions.length>=3 && !report.dimensions.includes(c.value)}
                onChange={()=>update({dimensions:report.dimensions.includes(c.value) ? report.dimensions.filter(d=>d!==c.value) : [...report.dimensions,c.value]})}/>{c.label}</label>)}
          </Row>
        </>}
        <Row label="Commentary"><Words label="Commentary" value={report.text} max={2000} onSave={text=>update({text})}/></Row>
        <Row label="Owner metric" hint={catalogue?.error || "Assign owner updates the selected metric. Check its definition before assigning a team."}>
          <Pick label="Owner metric" none="No ownership action" value={report.metric} options={(catalogue?.rows ?? []).map(m=>({value:metricKey(m),label:(m.label||m.name)+" · "+[m.schema,m.name].filter(Boolean).join(".")+(m.editable?"":" · proposed")}))}
            onPick={metric=>update({metric})}/>
        </Row>
        <label className="flex items-center gap-2"><Checkbox checked={report.ask} onChange={()=>update({ask:!report.ask})}/>Ask about this</label>
      </> : <>
      {def && (
        <div data-testid="query-view-chart-setup" style={{ borderTop: "1px solid var(--b0)" }}>
          <AppPartChart anyKind values={values} title={String(p.label ?? name)} query={name} records={records}
            setup={{ query: name, shown, viz }}
            onSetup={next => set({ shown: next.shown, viz: Object.keys(next.viz ?? {}).length ? next.viz : null }, "a query view's chart set up by hand")} />
        </div>
      )}
      <Row label="On click" testid="query-view-on-click"
        hint={click?.do === "filter" || click?.do === "page"
          ? cuts ? "A click on a mark or a row cuts the canvas by it; a second click on it lets go."
            : "Only a view drawn along what its query is grouped by can cut the canvas: group the query, and draw it along that."
          : click?.do === "value" ? "A click on a mark or a row sets the value to what was clicked: every query and module reading it asks again."
            : click?.do === "values" ? "A click on a mark, a cell or a row sets each value to its column of what was clicked — a heatmap's cell, its cohort and its period at once."
              : "Nothing happens when it is clicked."}>
        {/* a picker, not a row of buttons: five choices ran past the setup's edge (2026-12-03: "Set values" unseen) */}
        <Pick label="On click" value={click?.do ?? "none"}
          options={[{ value: "none", label: "Nothing" }, { value: "filter", label: "Filter the canvas" },
            ...(values.length ? [{ value: "value", label: "Set a value" }] : []),
            ...(values.length > 1 && columns.length > 1 ? [{ value: "values", label: "Set values" }] : []),
            ...(pages.length > 1 ? [{ value: "page", label: "Open a page" }] : [])]}
          onPick={v => set({ on_click: v === "none" ? null : v === "filter" ? { do: "filter" }
            : v === "value" ? { do: "value", value: values[0].value }
              : v === "values" ? { do: "values", set: { [values[0].value]: columns[0].value } } : { do: "page", page: pages[0].value } },
            "what a click on a query view does, chosen by hand")} />
        {click?.do === "value" && (
          <Pick label="The value" value={click.value ?? ""} options={values} onPick={v => set({ on_click: { do: "value", value: v } }, "the value a click sets, chosen by hand")} />
        )}
        {click?.do === "values" && (
          <div data-testid="query-view-click-values" style={{ display: "grid", gap: 4 }}>
            {values.slice(0, MAX_CLICK_VALUES).map(v => (
              // each picker says the value it sets: a column alone ("cohort") left a person guessing which (2026-12-03)
              <div key={v.value} style={{ display: "grid", gridTemplateColumns: "minmax(0, 0.8fr) minmax(0, 1.2fr)", gap: 6, alignItems: "center" }}>
              <span className="aug-fs-sm" style={{ color: "var(--t2)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{v.label} ←</span>
              <Pick label={`${v.label} is set to`} value={click.set?.[v.value] ?? ""} none="Not set by a click"
                options={keeping(columns, click.set?.[v.value])}
                onPick={col => {
                  const next = { ...(click.set ?? {}) };
                  if (col) next[v.value] = col; else delete next[v.value];
                  if (Object.keys(next).length) set({ on_click: { do: "values", set: next } }, "the values a click sets, chosen by hand");
                }} />
              </div>
            ))}
          </div>
        )}
        {click?.do === "page" && (
          <Pick label="The page" value={click.page ?? ""} options={pages} onPick={v => set({ on_click: { do: "page", page: v } }, "the page a click opens, chosen by hand")} />
        )}
        {(!values.length || pages.length < 2) && (
          <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>
            {!values.length ? "To set a value on click, add one in Variables. " : ""}{pages.length < 2 ? "To open a page on click, add a second page." : ""}
          </div>
        )}
      </Row>
      </>}
    </>
  );
}

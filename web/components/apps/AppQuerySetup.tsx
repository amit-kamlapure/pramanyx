"use client";

/**
 * A custom app's query, set up by hand in Edit (Arc CA, 2026-12-02 — the user: "reuse the existing components that I used
 * in visualisation edit or something that we already have"). Every control here is the dashboards' own: the piece setup's
 * rows and pickers (`PieceSetup.tsx` Row, Pick, MeasureRows — what a breakdown's measures are chosen with), the set
 * editor's conditions (`WiringSetup.tsx` Condition), the metric breakdown's metrics and dimensions. Nothing is typed as a
 * spec: each choice is offered from what the ontology and the governed metrics declare.
 *
 * What is kept is what the person changed, laid over the page's own arguments (`pramanyx/apps/edits.py`): a period the
 * page reckons as it runs stays the page's, unless the person sets one here. A measure keeps its name, which is how the
 * page's own code reads its column.
 */
import { createContext, useContext, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import {
  MeasureRows, Pick, Row, asOptions, fieldsFor, isCategory, isTime, keeping, useEntityFields, type EntityField,
} from "@/components/dashboards/PieceSetup";
import { Condition, useEntities } from "@/components/dashboards/WiringSetup";
import { FIGURE_AGGS, SET_OPS, type DashboardSetDef } from "@/lib/dashboards/catalog";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { getMetricDimensions, getMetrics, type MetricDimensions } from "@/lib/api";
import type { AppQueryOp } from "@/lib/apps/edits";

type Args = Record<string, unknown>;
type Where = NonNullable<DashboardSetDef["where"]>[number];
type Measure = { name: string; agg: string; path?: string };

/** No dashboard holds these conditions: none of a dashboard's variables is offered to compare with. */
const NO_SPEC: DashboardSpec = { root: "", elements: {} };
/** The canvas a query belongs to, whose values its conditions may compare with. */
const WithSpec = createContext<DashboardSpec>(NO_SPEC);
const GRAINS = [{ value: "", label: "None" }, { value: "day", label: "Day" }, { value: "week", label: "Week" },
  { value: "month", label: "Month" }, { value: "quarter", label: "Quarter" }, { value: "year", label: "Year" }];
const OBJECT_GRAINS = GRAINS.filter(g => ["", "day", "week", "month"].includes(g.value));
const words = (id: string) => id.replace(/_/g, " ");
const isEditableCondition = (f: Args): f is Where => (SET_OPS as readonly string[]).includes(String(f.op ?? "="));

export function AppQuerySetup({ connectionId, schema, name, op, own, patch, onPatch, resettable = true, spec = NO_SPEC }: {
  connectionId: string; schema?: string;
  /** The query's name on the page: what its code and its parts read it by. */
  name: string; op: AppQueryOp;
  /** The page's own arguments, and what the person changed of them (kept). */
  own: Args; patch: Args | null;
  onPatch: (next: Args | null) => void;
  /** False for a query a part added in Edit reads: it has no page's own arguments to go back to. */
  resettable?: boolean;
  /** A canvas's query: its conditions may compare with the canvas's values, as a set's do. */
  spec?: DashboardSpec;
}) {
  const args: Args = { ...own, ...(patch ?? {}) };
  // a key set back to what the page says is no change at all
  const put = (changes: Args) => {
    const next: Args = { ...(patch ?? {}) };
    for (const [k, v] of Object.entries(changes)) {
      if (JSON.stringify(v ?? null) === JSON.stringify(own[k] ?? null)) delete next[k];
      else next[k] = v;
    }
    onPatch(Object.keys(next).length ? next : null);
  };
  const changed = (k: string) => !!patch && k in patch;
  return (
    <div data-testid="app-query-setup" data-query={name}>
      <div className="aug-fs-xs" style={{ padding: "8px 14px 0", color: "var(--t3)", display: "flex", gap: 6, alignItems: "baseline" }}>
        <span>Reads <span style={{ fontFamily: "var(--font-mono)", color: "var(--t2)" }}>{name}</span></span>
        {patch && resettable && (
          <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} onClick={() => onPatch(null)}
            data-testid="app-query-reset">As the page asks it</Button>
        )}
      </div>
      <WithSpec.Provider value={spec}>
        {op === "metric" ? <MetricRows connectionId={connectionId} schema={schema} args={args} put={put} changed={changed} />
          : op === "rows" ? <ListingRows connectionId={connectionId} schema={schema} args={args} put={put} />
            : <ObjectRows connectionId={connectionId} schema={schema} args={args} put={put} />}
      </WithSpec.Provider>
    </div>
  );
}

// ── an object query: an entity's objects, measured, grouped, over time ──────────────────────────────────────────────

function ObjectRows({ connectionId, schema, args, put }: {
  connectionId: string; schema?: string; args: Args; put: (c: Args) => void;
}) {
  const entity = String(args.object_type ?? "");
  const entities = useEntities(connectionId);
  const ef = useEntityFields(entity, connectionId, schema);
  const fields = ef && "fields" in ef ? ef : null;
  const measures = (Array.isArray(args.measures) ? args.measures : []) as Measure[];
  const by = (Array.isArray(args.by) ? args.by : []) as string[];
  const offered = fields ? fieldsFor(fields, [...by, String(args.time ?? "")]) : [];
  const groups = offered.filter(f => isCategory(f) || isTime(f));
  const times = offered.filter(isTime);
  const setMeasure = (i: number, m: Partial<Measure>) => put({ measures: measures.map((x, j) => (j === i ? { ...x, ...m } : x)) });
  return (
    <>
      <Row label="Reads" hint="The objects it measures. Another entity starts its measures, groups and conditions again.">
        <Pick label="Reads" value={entity} options={keeping(entities, entity)}
          onPick={v => put({ object_type: v, measures: [{ name: measures[0]?.name ?? "count", agg: "count" }], by: [], time: "", filters: [] })} />
      </Row>
      {ef && "problem" in ef && <Said>{ef.problem}</Said>}
      {fields && measures.map((m, i) => (
        <div key={`${m.name}-${i}`} data-testid="app-query-measure">
          <Row label={`Measure · ${words(m.name)}`}
            right={measures.length > 1 ? (
              <Button size="icon-xs" variant="ghost" aria-label={`Take ${words(m.name)} off`}
                onClick={() => put({ measures: measures.filter((_, j) => j !== i) })}><Icon name="close" size={12} /></Button>
            ) : undefined}
            hint={i === 0 ? "Each keeps its name: it is how the page's own drawing reads it." : undefined}>
            <span />
          </Row>
          <MeasureRows p={{ agg: m.agg, path: m.path ?? null }} ef={fields} aggs={FIGURE_AGGS} note=""
            set={patch => setMeasure(i, { agg: String(patch.agg ?? m.agg), ...(patch.path !== undefined ? { path: patch.path ? String(patch.path) : undefined } : {}) })} />
        </div>
      ))}
      {fields && measures.length < 4 && (
        <div style={{ padding: "0 14px 6px" }}>
          <Button size="xs" variant="outline" data-testid="app-query-add-measure"
            onClick={() => put({ measures: [...measures, { name: freshName(measures.map(x => x.name), "measure"), agg: "count" }] })}>
            Add a measure
          </Button>
        </div>
      )}
      {fields && (
        <Row label="Grouped by" hint={by.length ? undefined : "Not grouped: one row, its measures over every object."}>
          {by.map((b, i) => (
            <div key={`${b}-${i}`} style={{ display: "flex", gap: 4 }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <Pick label="Grouped by" value={b} options={keeping(asOptions(groups), b)}
                  onPick={v => put({ by: by.map((x, j) => (j === i ? v : x)) })} />
              </div>
              <Button size="icon-xs" variant="ghost" aria-label={`Stop grouping by ${words(b)}`}
                onClick={() => put({ by: by.filter((_, j) => j !== i) })}><Icon name="close" size={12} /></Button>
            </div>
          ))}
          {by.length < 3 && (
            <Pick label="Group by" value="" none="+ Group by a property" options={asOptions(groups.filter(f => !by.includes(f.path)))}
              onPick={v => { if (v) put({ by: [...by, v] }); }} />
          )}
        </Row>
      )}
      {fields && (
        <Row label="Over time" hint="A date the objects hold, counted in days, weeks or months.">
          <Pick label="Over time" value={String(args.time ?? "")} none="Not over time" options={keeping(asOptions(times), String(args.time ?? ""))}
            onPick={v => put({ time: v, grain: v ? String(args.grain || "week") : "" })} />
          {!!args.time && (
            <Segmented label="Counted by" value={String(args.grain ?? "")} options={OBJECT_GRAINS} onChange={v => put({ grain: v })} />
          )}
        </Row>
      )}
      <PeriodRow args={args} put={put} />
      {fields && <Conditions fields={fields.fields} args={args} put={put} />}
      <LimitRow args={args} put={put} sortable={measures.map(m => m.name)} />
    </>
  );
}

// ── a governed metric: by a dimension, a grain, over a period ────────────────────────────────────────────────────────

function MetricRows({ connectionId, schema, args, put, changed }: {
  connectionId: string; schema?: string; args: Args; put: (c: Args) => void; changed: (k: string) => boolean;
}) {
  const metric = String(args.metric ?? args.name ?? "");
  const [metrics, setMetrics] = useState<{ value: string; label: string }[]>([]);
  const [dims, setDims] = useState<{ metric: string; d: MetricDimensions | null }>({ metric: "", d: null });
  useEffect(() => {
    let alive = true;
    getMetrics(connectionId).then(ms => { if (alive) setMetrics(ms.filter(m => !m.connection || m.connection === connectionId)
      .map(m => ({ value: m.name, label: m.label || words(m.name) }))); }).catch(() => { if (alive) setMetrics([]); });
    return () => { alive = false; };
  }, [connectionId]);
  useEffect(() => {
    if (!metric) return;
    let alive = true;
    getMetricDimensions(metric, connectionId, schema).then(d => { if (alive) setDims({ metric, d }); })
      .catch(() => { if (alive) setDims({ metric, d: null }); });
    return () => { alive = false; };
  }, [metric, connectionId, schema]);
  const d = dims.metric === metric ? dims.d : null;
  const by = (Array.isArray(args.by) ? args.by : []) as string[];
  const options = d ? d.dimensions.map(x => ({ value: x.path, label: x.via ? `${x.label} via ${x.via}` : x.label })) : [];
  const fields: EntityField[] = d ? d.dimensions.map(x => ({ path: x.path, label: x.label, via: x.via || undefined, role: "", type: x.type, unit: "" })) : [];
  return (
    <>
      <Row label="Metric" hint="A governed metric, read as the catalogue defines it.">
        <Pick label="Metric" value={metric} options={keeping(metrics, metric)} onPick={v => put({ metric: v, by: [] })} />
      </Row>
      <Row label="Grouped by" hint={d && !d.groupable ? d.why : by.length > 1 ? "Grouped by more than one: the first is chosen here, the rest kept." : undefined}>
        <Pick label="Grouped by" value={by[0] ?? ""} none="Nothing — its one figure" options={keeping(options, by[0])}
          onPick={v => put({ by: v ? [v, ...by.slice(1)] : by.slice(1) })} />
      </Row>
      <Row label="Grain" hint={changed("grain") ? undefined : "Its figure for each day, week or month of the period."}>
        <Segmented label="Grain" value={String(args.grain ?? "")} options={GRAINS} onChange={v => put({ grain: v })} />
      </Row>
      <PeriodRow args={args} put={put} />
      {fields.length > 0 && <Conditions fields={fields} args={args} put={put} />}
      <LimitRow args={args} put={put} sortable={[]} />
    </>
  );
}

// ── the objects themselves, a page of them ──────────────────────────────────────────────────────────────────────────

function ListingRows({ connectionId, schema, args, put }: {
  connectionId: string; schema?: string; args: Args; put: (c: Args) => void;
}) {
  const entity = String(args.entity ?? "");
  const entities = useEntities(connectionId);
  const ef = useEntityFields(entity, connectionId, schema);
  const fields = ef && "fields" in ef ? ef : null;
  const columns = (Array.isArray(args.columns) ? args.columns : []) as string[];
  const offered = fields ? fieldsFor(fields, columns) : [];
  return (
    <>
      <Row label="Lists" hint="One row per object.">
        <Pick label="Lists" value={entity} options={keeping(entities, entity)}
          onPick={v => put({ entity: v, columns: [], filters: [], order_by: "" })} />
      </Row>
      {fields && (
        <Row label="Columns" hint={columns.length ? undefined : "Its title and first properties."}>
          {columns.map((c, i) => (
            <div key={`${c}-${i}`} style={{ display: "flex", gap: 4 }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <Pick label="Column" value={c} options={keeping(asOptions(offered), c)} onPick={v => put({ columns: columns.map((x, j) => (j === i ? v : x)) })} />
              </div>
              <Button size="icon-xs" variant="ghost" aria-label={`Take ${words(c)} off`}
                onClick={() => put({ columns: columns.filter((_, j) => j !== i) })}><Icon name="close" size={12} /></Button>
            </div>
          ))}
          {columns.length < 8 && (
            <Pick label="Add a column" value="" none="+ A column" options={asOptions(offered.filter(f => !columns.includes(f.path)))}
              onPick={v => { if (v) put({ columns: [...columns, v] }); }} />
          )}
        </Row>
      )}
      {fields && <Conditions fields={fields.fields} args={args} put={put} />}
      <LimitRow args={args} put={put} sortable={columns} />
    </>
  );
}

// ── rows every kind shares ──────────────────────────────────────────────────────────────────────────────────────────

function Conditions({ fields, args, put }: { fields: EntityField[]; args: Args; put: (c: Args) => void }) {
  const spec = useContext(WithSpec);
  const filters = (Array.isArray(args.filters) ? args.filters : []) as Args[];
  const setAt = (i: number, next: Args | null) =>
    put({ filters: next ? filters.map((x, j) => (j === i ? next : x)) : filters.filter((_, j) => j !== i) });
  return (
    <Row label="Only where" testid="app-query-conditions" hint={filters.length ? undefined : "Every object it reads."}>
      {filters.map((f, i) => isEditableCondition(f) ? (
        <Condition key={`${String(f.path)}-${i}`} spec={spec} c={f} fields={fields}
          onChange={next => setAt(i, next as Args)} onDrop={() => setAt(i, null)} />
      ) : (
        // a condition no editor here says (a range, a set, a comparison with another property) is kept as the page wrote it
        <div key={`${String(f.path)}-${i}`} className="aug-fs-sm" style={{ display: "flex", gap: 6, color: "var(--t2)" }}>
          <span style={{ flex: 1 }}>{words(String(f.path || ""))} {String(f.op)} {JSON.stringify(f.values ?? f.value ?? f.sets ?? "")}</span>
          <Button size="icon-xs" variant="ghost" aria-label="Take the condition off" onClick={() => setAt(i, null)}><Icon name="close" size={12} /></Button>
        </div>
      ))}
      {filters.length < 6 && fields.length > 0 && (
        <Pick label="Add a condition" value="" none="+ A condition on a property" options={asOptions(fields)}
          onPick={v => {
            const f = fields.find(x => x.path === v);
            if (f) put({ filters: [...filters, isTime(f) ? { path: v, op: "in_last", value: 14 } : { path: v, op: "not_null" }] });
          }} />
      )}
    </Row>
  );
}

function PeriodRow({ args, put }: { args: Args; put: (c: Args) => void }) {
  const start = String(args.start ?? "");
  const end = String(args.end ?? "");
  return (
    <Row label="Period" hint="From the first day, up to the last (not including it). The page may move it as a reader chooses.">
      <div style={{ display: "flex", gap: 6 }}>
        <Input type="date" aria-label="From" value={start.slice(0, 10)} onChange={e => put({ start: e.target.value })} />
        <Input type="date" aria-label="Up to" value={end.slice(0, 10)} onChange={e => put({ end: e.target.value })} />
      </div>
    </Row>
  );
}

function LimitRow({ args, put, sortable }: { args: Args; put: (c: Args) => void; sortable: string[] }) {
  const limit = args.limit == null ? "" : String(args.limit);
  const [text, setText] = useState(limit);
  const [seen, setSeen] = useState(limit);
  if (seen !== limit) { setSeen(limit); setText(limit); }
  const keep = () => {
    const n = Number(text);
    if (text.trim() === "") put({ limit: null });
    else if (Number.isInteger(n) && n >= 1 && n <= 5000) put({ limit: n });
    else setText(limit);
  };
  const order = String(args.order_by ?? "");
  return (
    <Row label="Rows" hint="At most this many; the platform returns at most 5,000.">
      <Input aria-label="At most this many rows" inputMode="numeric" value={text} placeholder="All of them"
        onChange={e => setText(e.target.value)} onBlur={keep} onKeyDown={e => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
      {sortable.length > 0 && (
        <div style={{ display: "flex", gap: 6 }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <Pick label="Sorted by" value={order} none="As the platform returns them"
              options={keeping(sortable.map(s => ({ value: s, label: words(s) })), order)} onPick={v => put({ order_by: v })} />
          </div>
          {!!order && (
            <Segmented label="Order" value={args.descending === false ? "asc" : "desc"}
              options={[{ value: "desc", label: "Largest first" }, { value: "asc", label: "Smallest first" }]}
              onChange={v => put({ descending: v !== "asc" })} />
          )}
        </div>
      )}
    </Row>
  );
}

function Said({ children }: { children: React.ReactNode }) {
  return <div className="aug-fs-sm" style={{ padding: "6px 14px", color: "var(--t2)" }}>{children}</div>;
}

function freshName(taken: string[], stem: string): string {
  for (let i = 2; ; i++) if (!taken.includes(`${stem}_${i}`)) return `${stem}_${i}`;
}

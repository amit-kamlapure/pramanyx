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
import { Checkbox } from "@/components/ui/checkbox";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import {
  MeasureRows, Pick, Row, asOptions, fieldsFor, isCategory, isText, isTime, keeping, useEntityFields, type EntityField,
} from "@/components/dashboards/PieceSetup";
import { Condition, useEntities } from "@/components/dashboards/WiringSetup";
import { FIGURE_AGGS, SET_OPS, type DashboardSetDef } from "@/lib/dashboards/catalog";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { appCall, getMetricDimensions, getMetrics, type MetricDimensions } from "@/lib/api";
import type { AppQueryOp } from "@/lib/apps/edits";
import { isValueRef, type ValueRef } from "@/lib/dashboards/argRefs";

type Args = Record<string, unknown>;
type Where = NonNullable<DashboardSetDef["where"]>[number];
type Measure = { name: string; agg: string; path?: string };

/** No dashboard holds these conditions: none of a dashboard's variables is offered to compare with. */
const NO_SPEC: DashboardSpec = { root: "", elements: {} };
/** The canvas a query belongs to, whose values its conditions may compare with. */
const WithSpec = createContext<DashboardSpec>(NO_SPEC);
const GRAINS = [{ value: "", label: "None" }, { value: "day", label: "Day" }, { value: "week", label: "Week" },
  { value: "month", label: "Month" }, { value: "quarter", label: "Quarter" }, { value: "year", label: "Year" }];
// objects are counted by the hour too (2026-12-03: a day's orders replayed hour by hour), as the compiler counts them
const OBJECT_GRAINS = [GRAINS[0], { value: "hour", label: "Hour" }, ...GRAINS.filter(g => ["day", "week", "month"].includes(g.value))];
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
      {/* the name a page's own code reads the query by — a custom app's; a canvas query has no code reading it, and its
          name is said where it is chosen (2026-12-03: "Reads fit" under "Price response" said nothing a person could use) */}
      {resettable && (
        <div className="aug-fs-xs" style={{ padding: "8px 14px 0", color: "var(--t3)", display: "flex", gap: 6, alignItems: "baseline" }}>
          <span>Reads <span style={{ fontFamily: "var(--font-mono)", color: "var(--t2)" }}>{name}</span></span>
          {patch && (
            <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} onClick={() => onPatch(null)}
              data-testid="app-query-reset">As the page asks it</Button>
          )}
        </div>
      )}
      <WithSpec.Provider value={spec}>
        {op === "metric" ? <MetricRows connectionId={connectionId} schema={schema} args={args} put={put} changed={changed} />
          : op === "rows" ? <ListingRows connectionId={connectionId} schema={schema} args={args} put={put} />
          : op === "funnel" ? <FunnelRows connectionId={connectionId} schema={schema} args={args} put={put} />
          : op === "cohort" ? <CohortRows connectionId={connectionId} schema={schema} args={args} put={put} />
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
  // …and each one of a thing the objects hold the key of — each product, each order (2026-12-03, Pricing what-if rebuilt by
  // hand: its fit reads each product's months as its points, and nothing offered "each product")
  const each = offered.filter(f => f.role === "key" && !f.path.includes(".") && f.path !== "id")
    .map(f => ({ ...f, label: `Each ${f.label.replace(/\s*id$/i, "").trim().toLowerCase() || "one"}`, via: undefined }));
  const groups = [...offered.filter(f => isCategory(f) || isTime(f)), ...each];
  const times = offered.filter(isTime);
  const setMeasure = (i: number, m: Partial<Measure>) => put({ measures: measures.map((x, j) => (j === i ? { ...x, ...m } : x)) });
  return (
    <>
      <Row label="Reads" hint="The objects it measures. Another entity starts its measures, groups and conditions again.">
        <Pick label="Reads" value={entity} options={keeping(entities, entity)}
          onPick={v => put({ object_type: v, measures: [{ name: measures[0]?.name ?? "count", agg: "count" }], by: [], time: "", filters: [], segment: null })} />
      </Row>
      {ef && "problem" in ef && <Said>{ef.problem}</Said>}
      {/* a segment the ontology defines — completed order lines — kept to by name, never written again as conditions
          (2026-12-03, Pricing what-if rebuilt by hand: the query read "complete order items", and nothing here chose one) */}
      {fields && fields.segments.length > 0 && (
        <Row label="Kept to" testid="app-query-segment" hint={args.segment ? "Only the segment's objects, as the ontology defines it." : "Every object it reads, or a segment the ontology defines."}>
          <Pick label="Segment" value={String(args.segment ?? "")} none="Every one"
            options={keeping(fields.segments.map(sg => ({ value: sg, label: words(sg) })), String(args.segment ?? ""))}
            onPick={v => put({ segment: v || null })} />
        </Row>
      )}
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
          {/* its name, the column a view reads it by — "dispatch", not "measure_2" (2026-12-03) */}
          <div style={{ padding: "0 14px 6px" }}>
            <MeasureName value={m.name} taken={measures.filter((_, j) => j !== i).map(x => x.name)} onName={name => setMeasure(i, { name })} />
          </div>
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
      <CompareRow args={args} put={put} testid="query-compare" what="Each measure" />
      {fields && <Conditions fields={[...fields.fields, ...(fields.members ?? [])]} args={args} put={put} />}
      <LimitRow args={args} put={put} sortable={measures.map(m => m.name)} />
      {fields && <FitRow args={args} put={put} measures={measures.map(m => m.name)} within={by[0] ?? ""} />}
    </>
  );
}

type Fit = { y: string; x: string; per?: string };

/** The query fitted (2026-12-03, Pricing What-if: "the response of units to price is fitted from history"): how one of
 *  its measures moves with another within each of its first group, read over every period — one row, its slope, R² and
 *  the fit in words (`pramanyx/apps/fit.py`). The other moves as itself, or as the share it is short of a third: a sale's
 *  discount off its list price. */
function FitRow({ args, put, measures, within }: { args: Args; put: (c: Args) => void; measures: string[]; within: string }) {
  const fit = (args.fit && typeof args.fit === "object" ? args.fit : null) as Fit | null;
  const options = measures.map(m => ({ value: m, label: words(m) }));
  const set = (patch: Partial<Fit>) => {
    const next = { ...(fit ?? { y: "", x: "" }), ...patch };
    put({ fit: next.y ? { y: next.y, x: next.x, ...(next.per ? { per: next.per } : {}) } : null });
  };
  return (
    <Row label="Fitted" hint={!fit ? "Not fitted: its rows, as asked." : !within || !args.grain
      ? "A fit reads each group over time: group the query by what it is fitted within, and count it over time."
      : `One row: how ${words(fit.y)} moves with ${fit.per ? `the share of ${words(fit.x)} off ${words(fit.per)}` : words(fit.x)} within each ${words(within)}, its slope and R².`}>
      <div data-testid="query-fit" style={{ display: "grid", gap: 4 }}>
        <Pick label="What moves" value={fit?.y ?? ""} none="Not fitted" options={options}
          onPick={v => set({ y: v, x: fit?.x || measures.find(m => m !== v) || "" })} />
        {fit && (
          <>
            <Pick label="Moves with" value={fit.x} options={options.filter(o => o.value !== fit.y)} onPick={v => set({ x: v })} />
            <Pick label="As the share it is short of" value={fit.per ?? ""} none={`${words(fit.x)} itself`}
              options={options.filter(o => o.value !== fit.y && o.value !== fit.x)} onPick={v => set({ per: v || undefined })} />
          </>
        )}
      </div>
    </Row>
  );
}

type Count = { name: string; object_type: string; agg: string; path?: string; time?: string; label?: string };

/** Objects counted beside a set's metrics, on the same groups and period (2026-12-03, Fulfilment Ops Command: each
 *  centre's orders shipped beside its rates) — each an entity, how it is counted, and the moment it is counted on. */
function CountsBeside({ connectionId, schema, args, put }: { connectionId: string; schema?: string; args: Args; put: (c: Args) => void }) {
  const counts = (Array.isArray(args.counts) ? args.counts : []) as Count[];
  const entities = useEntities(connectionId);
  const setCounts = (next: Count[]) => put({ counts: next.length ? next : null });
  const fresh = (entity: string) => {
    const base = `${words(entity).toLowerCase().replace(/\s+/g, "_")}_count`;
    let name = base;
    for (let n = 2; counts.some(c => c.name === name); n++) name = `${base}_${n}`;
    return name;
  };
  return (
    <Row label="Counted beside it" testid="metric-counts"
      hint={counts.length ? "Counted on the same groups and period as the metrics, each group's path followed to its objects." : "Objects counted in the same rows: each centre's orders shipped beside its rates."}>
      {counts.map((c, i) => (
        <CountItem key={`${c.name}-${i}`} c={c} connectionId={connectionId} schema={schema}
          set={next => setCounts(counts.map((x, j) => (j === i ? next : x)))} gone={() => setCounts(counts.filter((_, j) => j !== i))} />
      ))}
      <Pick label="Count objects beside it" value="" none="+ Objects counted beside it" options={entities}
        onPick={v => { if (v) setCounts([...counts, { name: fresh(v), object_type: v, agg: "count" }]); }} />
    </Row>
  );
}

function CountItem({ c, connectionId, schema, set, gone }: {
  c: Count; connectionId: string; schema?: string; set: (c: Count) => void; gone: () => void;
}) {
  const ef = useEntityFields(c.object_type, connectionId, schema);
  const fields = ef && "fields" in ef ? ef : null;
  const times = fields ? fieldsFor(fields, [c.time ?? ""]).filter(isTime) : [];
  return (
    <div data-testid="metric-count" style={{ display: "flex", flexDirection: "column", gap: 4, padding: "4px 0" }}>
      <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
        <span className="aug-fs-sm" style={{ flex: 1, minWidth: 0 }}>{words(c.object_type)} · {words(c.name)}</span>
        <Button size="icon-xs" variant="ghost" aria-label={`Take ${words(c.name)} off`} onClick={gone}><Icon name="close" size={12} /></Button>
      </div>
      {fields && (
        <MeasureRows p={{ agg: c.agg, path: c.path ?? null }} ef={fields} aggs={FIGURE_AGGS} note=""
          set={patch => set({ ...c, agg: String(patch.agg ?? c.agg), ...(patch.path !== undefined ? { path: patch.path ? String(patch.path) : undefined } : {}) })} />
      )}
      {fields && (
        <Pick label="Counted on" value={c.time ?? ""} none="Any time — the period does not cut it" options={keeping(asOptions(times), c.time ?? "")}
          onPick={v => set({ ...c, time: v || undefined })} />
      )}
    </div>
  );
}

/** What a query's period is compared with: nothing, the period just before, or the same days a year earlier — a metric's
 *  and an object query's alike (2026-12-03: orders placed in a month, against the month before). */
function CompareRow({ args, put, testid, what }: { args: Args; put: (c: Args) => void; testid: string; what: string }) {
  return (
    <Row label="Compared with" testid={testid}
      hint={args.compare === "prior" ? `${what} over the period just before, of the same length: its value then, and how far it moved — in points for a rate.`
        : args.compare === "year" ? `${what} over the same days 52 weeks earlier: a Sunday against a Sunday.`
          : "Nothing. A comparison needs the period's both ends."}>
      <Segmented label="Compared with" value={String(args.compare ?? "")}
        options={[{ value: "", label: "Nothing" }, { value: "prior", label: "The period before" }, { value: "year", label: "A year before" }]}
        onChange={v => put({ compare: v || null })} />
    </Row>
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
  const beside = (Array.isArray(args.metrics) ? (args.metrics as unknown[]).map(String) : []).filter(m => m !== metric);
  const setBeside = (next: string[]) => put({ metrics: next.length ? [metric, ...next] : null });
  // a split the reader chooses: a value of the canvas holding a property's path (Categories or Brands)
  const spec = useContext(WithSpec);
  const words_ = Object.entries(spec.values ?? {}).filter(([, v]) => v.kind === "text")
    .map(([n, v]) => ({ value: n, label: `The value ${v.label}${v.from?.by === "reader" ? " · the reader's" : ""}` }));
  const splitFrom = isValueRef(args.by) ? args.by.value_from : "";
  const options = d ? d.dimensions.map(x => ({ value: x.path, label: x.via ? `${x.label} via ${x.via}` : x.label })) : [];
  const fields: EntityField[] = d ? d.dimensions.map(x => ({ path: x.path, label: x.label, via: x.via || undefined, role: "", type: x.type, unit: "" })) : [];
  // and what its entity reaches through many — a condition's only (an order's centres, through its lines)
  const ef = useEntityFields(d?.entity || undefined, connectionId, schema);
  const members = ef && "fields" in ef ? ef.members : undefined;
  return (
    <>
      <Row label="Metric" hint="A governed metric, read as the catalogue defines it.">
        <Pick label="Metric" value={metric} options={keeping(metrics, metric)} onPick={v => put({ metric: v, by: [], metrics: beside.length ? [v, ...beside] : null })} />
      </Row>
      {/* governed metrics side by side, on the groups they share (2026-12-03, `pramanyx/apps/metric_set.py`) */}
      <Row label="Beside it" testid="metric-beside" hint={beside.length ? "Each read as the catalogue defines it, by the same groups and period, side by side." : "Other metrics in the same rows: units sold beside revenue."}>
        {beside.map((m, i) => (
          <div key={m} data-testid="metric-beside-item" style={{ display: "flex", gap: 4, alignItems: "center" }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <Pick label={`Beside it ${i + 1}`} value={m} options={keeping(metrics.filter(x => x.value === m || (x.value !== metric && !beside.includes(x.value))), m)}
                onPick={v => setBeside(beside.map((y, j) => (j === i ? v : y)))} />
            </div>
            <Button size="icon-xs" variant="ghost" aria-label={`Take ${words(m)} off`} onClick={() => setBeside(beside.filter((_, j) => j !== i))}>
              <Icon name="close" size={12} />
            </Button>
          </div>
        ))}
        <Pick label="Add a metric beside it" value="" none="+ A metric beside it"
          options={metrics.filter(x => x.value !== metric && !beside.includes(x.value))} onPick={v => { if (v) setBeside([...beside, v]); }} />
      </Row>
      <Row label="Grouped by" hint={splitFrom ? "The property the value names — the reader chooses it on the page." : d && !d.groupable ? d.why : undefined}>
        <Pick label="Grouped by" value={splitFrom ? `${VALUE_SPLIT}${splitFrom}` : by[0] ?? ""} none="Nothing — its one figure"
          options={[...keeping(options, by[0]), ...words_.map(w => ({ ...w, value: `${VALUE_SPLIT}${w.value}` }))]}
          onPick={v => (v.startsWith(VALUE_SPLIT) ? put({ by: { value_from: v.slice(VALUE_SPLIT.length) } }) : put({ by: v ? [v, ...by.slice(1)] : by.slice(1) }))} />
        {/* and by more of the same thing — a centre's name, its latitude and its longitude, for a map (2026-12-03) */}
        {!splitFrom && by.slice(1).map((b, i) => (
          <div key={`${b}-${i}`} data-testid="metric-by-more" style={{ display: "flex", gap: 4 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <Pick label={`And by ${i + 1}`} value={b} options={keeping(options, b)} onPick={v => put({ by: by.map((x, j) => (j === i + 1 ? v : x)) })} />
            </div>
            <Button size="icon-xs" variant="ghost" aria-label={`Stop grouping by ${words(b)}`}
              onClick={() => put({ by: by.filter((_, j) => j !== i + 1) })}><Icon name="close" size={12} /></Button>
          </div>
        ))}
        {!splitFrom && by.length > 0 && by.length < 3 && (
          <Pick label="And by" value="" none="+ And by" options={options.filter(o => !by.includes(o.value))}
            onPick={v => { if (v) put({ by: [...by, v] }); }} />
        )}
      </Row>
      <CountsBeside connectionId={connectionId} schema={schema} args={args} put={put} />
      <Row label="Grain" hint={changed("grain") ? undefined : "Its figure for each day, week or month of the period."}>
        <Segmented label="Grain" value={String(args.grain ?? "")} options={GRAINS} onChange={v => put({ grain: v })} />
      </Row>
      <PeriodRow args={args} put={put} />
      <CompareRow args={args} put={put} testid="metric-compare" what="Each metric" />
      <Row label="Against the whole" testid="metric-whole" hint="Each metric over every group too: a rate's gap to it in points, an amount's share of it.">
        <Checkbox checked={!!args.with_whole} aria-label="Read each metric over the whole too" onChange={() => put({ with_whole: args.with_whole ? null : true })} />
      </Row>
      {fields.length > 0 && <Conditions fields={[...fields, ...(members ?? [])]} args={args} put={put} />}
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
      {fields && <Conditions fields={[...fields.fields, ...(fields.members ?? [])]} args={args} put={put} />}
      <LimitRow args={args} put={put} sortable={columns} />
    </>
  );
}

// ── a funnel: journeys through ordered steps (`pramanyx/semantic/journeys.py`) ─────────────────────────────────────

/** What makes one journey, or one member of a cohort: an object's own key, or a category or words it carries. */
const isWho = (f: EntityField) => !isTime(f) && (f.role === "key" || isCategory(f) || isText(f));

/** A property's values, the most common first — what a funnel's steps are chosen from. Asked through the door a page's
 *  `Pramanyx.values` goes through, as the reader. */
function useValues(connectionId: string, entity: string, path: string): string[] | null {
  const key = entity && path ? `${entity}.${path}` : "";
  const [got, setGot] = useState<{ key: string; values: string[] | null }>({ key: "", values: null });
  useEffect(() => {
    if (!key) return;
    let alive = true;
    appCall(connectionId, "values", { path: key }).then(a => {
      const r = (a.ok ? a.result : null) as { rows?: unknown[][] } | null;
      if (alive) setGot({ key, values: r?.rows ? r.rows.map(x => String(x[0] ?? "")).filter(Boolean) : [] });
    });
    return () => { alive = false; };
  }, [connectionId, key]);
  return got.key === key ? got.values : null;
}

function FunnelRows({ connectionId, schema, args, put }: {
  connectionId: string; schema?: string; args: Args; put: (c: Args) => void;
}) {
  const entity = String(args.object_type ?? "");
  const entities = useEntities(connectionId);
  const ef = useEntityFields(entity, connectionId, schema);
  const fields = ef && "fields" in ef ? ef : null;
  const step = String(args.step ?? "");
  const steps = (Array.isArray(args.steps) ? args.steps : []).map(String);
  // the steps a reader sets on the page, as a list value of the canvas — in the order it holds them (2026-12-03)
  const spec = useContext(WithSpec);
  const lists = Object.entries(spec.values ?? {}).filter(([, v]) => v.kind === "list")
    .map(([n, v]) => ({ value: n, label: `The value ${v.label}${v.from?.by === "reader" ? " · the reader's" : ""}` }));
  const stepsFrom = isValueRef(args.steps) ? args.steps.value_from : "";
  const words = Object.entries(spec.values ?? {}).filter(([, v]) => v.kind === "text")
    .map(([n, v]) => ({ value: n, label: `The value ${v.label}${v.from?.by === "reader" ? " · the reader's" : ""}` }));
  const splitFrom = isValueRef(args.by) ? args.by.value_from : "";
  const values = useValues(connectionId, entity, step);
  const offered = fields ? fieldsFor(fields, [String(args.journey ?? ""), step, isValueRef(args.by) ? "" : String(args.by ?? ""), String(args.time ?? "")]) : [];
  const within = args.within_hours == null ? "" : String(args.within_hours);
  const [hours, setHours] = useState(within);
  const [seenHours, setSeenHours] = useState(within);
  if (seenHours !== within) { setSeenHours(within); setHours(within); }
  const keepHours = () => {
    const n = Number(hours);
    if (hours.trim() === "") put({ within_hours: null });
    else if (Number.isInteger(n) && n >= 1 && n <= 24 * 90) put({ within_hours: n });
    else setHours(within);
  };
  const move = (i: number, d: number) => {
    const next = [...steps];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    put({ steps: next });
  };
  return (
    <>
      <Row label="Reads" hint="The rows that record what happened: an event, a visit, an order.">
        <Pick label="Reads" value={entity} options={keeping(entities, entity)}
          onPick={v => put({ object_type: v, journey: "", step: "", steps: [], by: "", time: "", filters: [] })} />
      </Row>
      {ef && "problem" in ef && <Said>{ef.problem}</Said>}
      {fields && (
        <>
          <Row label="One journey is" hint="The rows sharing this value are one journey through the steps: a session, a customer.">
            <Pick label="One journey is" value={String(args.journey ?? "")} options={keeping(asOptions(offered.filter(isWho)), String(args.journey ?? ""))}
              onPick={v => put({ journey: v })} />
          </Row>
          <Row label="Steps are" hint="The property whose values are the steps: an event's type.">
            <Pick label="Steps are" value={step} options={keeping(asOptions(offered.filter(f => isCategory(f) || isText(f))), step)}
              onPick={v => put({ step: v, steps: [] })} />
          </Row>
          {step && lists.length > 0 && (
            <Row label="Steps from" hint={stepsFrom ? "The value's list, in the order it holds: the reader sets the steps on the page." : "Picked here, or read from a list value a reader sets."}>
              <Pick label="Steps from" value={stepsFrom} none="Picked here" options={lists}
                onPick={v => put({ steps: v ? { value_from: v } : [] })} />
            </Row>
          )}
          {step && !stepsFrom && (
            <Row label="Steps, in order" testid="funnel-steps"
              hint={steps.length < 2 ? "Two steps or more. A journey reaches each one after the step before." : "A journey reaches each step after the one before it."}>
              {steps.map((v, i) => (
                <div key={`${v}-${i}`} data-testid="funnel-step" style={{ display: "flex", gap: 4, alignItems: "center" }}>
                  <span className="aug-fs-xs" style={{ color: "var(--t3)", width: 16 }}>{i + 1}</span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <Pick label={`Step ${i + 1}`} value={v} options={keeping((values ?? []).map(x => ({ value: x, label: x })), v)}
                      onPick={x => put({ steps: steps.map((y, j) => (j === i ? x : y)) })} />
                  </div>
                  <Button size="icon-xs" variant="ghost" aria-label={`Move step ${i + 1} earlier`} disabled={i === 0} onClick={() => move(i, -1)}>
                    <Icon name="chevu" size={12} />
                  </Button>
                  <Button size="icon-xs" variant="ghost" aria-label={`Move step ${i + 1} later`} disabled={i === steps.length - 1} onClick={() => move(i, 1)}>
                    <Icon name="chevd" size={12} />
                  </Button>
                  <Button size="icon-xs" variant="ghost" aria-label={`Take step ${i + 1} off`} onClick={() => put({ steps: steps.filter((_, j) => j !== i) })}>
                    <Icon name="close" size={12} />
                  </Button>
                </div>
              ))}
              {steps.length < 8 && (
                <Pick label="Add a step" value="" none={values === null ? "Reading its values…" : "+ A step"}
                  options={(values ?? []).filter(x => !steps.includes(x)).map(x => ({ value: x, label: x }))}
                  onPick={x => { if (x) put({ steps: [...steps, x] }); }} />
              )}
            </Row>
          )}
          <Row label="In the order of" hint="The moment that orders a journey's steps. Left empty, the entity's own time.">
            <Pick label="In the order of" value={String(args.time ?? "")} none="Its own time" options={keeping(asOptions(offered.filter(isTime)), String(args.time ?? ""))}
              onPick={v => put({ time: v })} />
          </Row>
          <Row label="Split by" hint={splitFrom ? "The property the value names — the reader chooses the split on the page."
            : "One property, read on the row each journey entered at — a traffic source, a device — or the day, week or month it entered."}>
            <Pick label="Split by" value={splitFrom ? `${VALUE_SPLIT}${splitFrom}` : args.grain ? `${GRAIN_SPLIT}${String(args.grain)}` : String(args.by ?? "")} none="Not split"
              options={[...keeping(asOptions(offered.filter(isCategory)), isValueRef(args.by) ? "" : String(args.by ?? "")),
                ...(["day", "week", "month"] as const).map(g => ({ value: `${GRAIN_SPLIT}${g}`, label: `The ${g} it entered` })),
                // a split the reader chooses: a value of the canvas holding a property's name (its choices, the properties)
                ...words.map(w => ({ ...w, value: `${VALUE_SPLIT}${w.value}` }))]}
              onPick={v => (v.startsWith(GRAIN_SPLIT) ? put({ by: "", grain: v.slice(GRAIN_SPLIT.length) })
                : v.startsWith(VALUE_SPLIT) ? put({ by: { value_from: v.slice(VALUE_SPLIT.length) }, grain: null }) : put({ by: v, grain: null }))} />
          </Row>
          <Row label="Converts within" hint="Hours from entering. Left empty, any step reached before the period ends counts.">
            <Input aria-label="Converts within, in hours" inputMode="numeric" value={hours} placeholder="Any time in the period"
              onChange={e => setHours(e.target.value)} onBlur={keepHours} onKeyDown={e => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
          </Row>
          <FunnelPeriod args={args} put={put} />
          <Conditions fields={fields.fields} args={args} put={put} />
        </>
      )}
    </>
  );
}

/** What a funnel's split by the period entered is offered as, beside its properties. */
const GRAIN_SPLIT = "@entered:";
/** …and a split read from a canvas value. */
const VALUE_SPLIT = "@value:";
const LAST_DAYS = [7, 14, 30, 60, 90, 180, 365];

/** A funnel's period: the last days up to today — the same days an "in the last" condition keeps, so a canvas never goes
 *  stale (2026-12-03, Funnel Studio on a canvas) — or between two days. */
function FunnelPeriod({ args, put }: { args: Args; put: (c: Args) => void }) {
  const last = args.in_last != null;
  // the days a reader chooses on the page, as a value of the canvas holding days or a number
  const spec = useContext(WithSpec);
  const counts = Object.entries(spec.values ?? {}).filter(([, v]) => v.kind === "days" || v.kind === "number")
    .map(([n, v]) => ({ value: n, label: `The value ${v.label}${v.from?.by === "reader" ? " · the reader's" : ""}` }));
  const daysFrom = isValueRef(args.in_last) ? args.in_last.value_from : "";
  return (
    <>
      <Row label="Period" hint={last ? "The last days up to today, today included (UTC): the same days whenever it is read." : undefined}>
        <Segmented label="Period" value={last ? "last" : "between"}
          options={[{ value: "last", label: "The last days" }, { value: "between", label: "Between two days" }]}
          onChange={v => (v === "last" ? put({ in_last: 30, start: "", end: "" }) : put({ in_last: null }))} />
        {last && counts.length > 0 && (
          <Pick label="Days from" value={daysFrom} none="Chosen here" options={counts}
            onPick={v => put({ in_last: v ? { value_from: v } : 30 })} />
        )}
        {last && !daysFrom && (
          <Pick label="How many days" value={String(args.in_last)}
            options={keeping(LAST_DAYS.map(n => ({ value: String(n), label: `The last ${n} days` })), String(args.in_last))}
            onPick={v => put({ in_last: Number(v) })} />
        )}
      </Row>
      {!last && <PeriodRow args={args} put={put} />}
    </>
  );
}

// ── a cohort table: members followed from the period of their first row ────────────────────────────────────────────

const COHORT_GRAINS = GRAINS.filter(g => g.value);
const COHORT_AGGS = ["count", "sum"] as const;

function CohortRows({ connectionId, schema, args, put }: {
  connectionId: string; schema?: string; args: Args; put: (c: Args) => void;
}) {
  const entity = String(args.object_type ?? "");
  const entities = useEntities(connectionId);
  const ef = useEntityFields(entity, connectionId, schema);
  const fields = ef && "fields" in ef ? ef : null;
  const measures = (Array.isArray(args.measures) ? args.measures : []) as Measure[];
  const offered = fields ? fieldsFor(fields, [String(args.key ?? ""), String(args.time ?? "")]) : [];
  // a measure is named for what it adds up, once that is chosen: its columns read "revenue_per_member", never
  // "measure_2_per_member" — a name a person set is kept
  const setMeasure = (i: number, m: Partial<Measure>) => put({ measures: measures.map((x, j) => {
    if (j !== i) return x;
    const next = { ...x, ...m };
    if (m.path && /^measure(_\d+)?$/.test(x.name)) {
      const stem = (m.path.split(".").pop() || "measure").replace(/[^a-z0-9_]/gi, "_").toLowerCase();
      const taken = measures.filter((_, k) => k !== i).map(y => y.name);
      next.name = taken.includes(stem) ? freshName(taken, stem) : stem;
    }
    return next;
  }) });
  const cohorts = Number(args.cohorts ?? 12);
  const periods = Number(args.periods ?? 12);
  const spec = useContext(WithSpec);
  const cell = args.members && typeof args.members === "object" && !Array.isArray(args.members) ? args.members as Cell : null;
  return (
    <>
      <Row label="Reads" hint="The rows its members are followed through: orders, visits.">
        <Pick label="Reads" value={entity} options={keeping(entities, entity)}
          onPick={v => put({ object_type: v, key: "", time: "", measures: [], filters: [] })} />
      </Row>
      {ef && "problem" in ef && <Said>{ef.problem}</Said>}
      {fields && (
        <>
          <Row label="Follows each" hint="Whose rows are followed: a customer's id on their orders. Each is in the cohort of its first row.">
            <Pick label="Follows each" value={String(args.key ?? "")} options={keeping(asOptions(offered.filter(isWho)), String(args.key ?? ""))}
              onPick={v => put({ key: v })} />
          </Row>
          <Row label="First by" hint="The moment that says when a member began. Left empty, the entity's own time.">
            <Pick label="First by" value={String(args.time ?? "")} none="Its own time" options={keeping(asOptions(offered.filter(isTime)), String(args.time ?? ""))}
              onPick={v => put({ time: v })} />
          </Row>
          <Row label="Cohorts by" hint="Members who began in the same period are one cohort, followed period by period after.">
            <Segmented label="Cohorts by" value={String(args.grain ?? "month")} options={COHORT_GRAINS} onChange={v => put({ grain: v })} />
          </Row>
          <Row label="How many" hint={`${cohorts} cohorts, each followed ${periods} periods after its first — at most 480 cells.`}>
            <div style={{ display: "flex", gap: 6 }}>
              <Pick label="Cohorts" value={String(cohorts)} options={[3, 6, 9, 12, 18, 24].map(n => ({ value: String(n), label: `${n} cohorts` }))}
                onPick={v => put({ cohorts: Number(v) })} />
              <Pick label="Periods after" value={String(periods)} options={[3, 6, 9, 12, 18, 24].map(n => ({ value: String(n), label: `${n} after` }))}
                onPick={v => put({ periods: Number(v) })} />
            </div>
          </Row>
          <Row label="Shows" hint={cell ? "The members of one cell, each with what they added up there — the cell picked here, or by a click on the cohort's heatmap." : "Every cohort, period by period."}>
            <Segmented label="Shows" value={cell ? "cell" : "table"}
              options={[{ value: "table", label: "The table" }, { value: "cell", label: "Who is in one cell" }]}
              onChange={v => put({ members: v === "cell" ? firstCell(spec) : null })} />
          </Row>
          {cell && <CellRows cell={cell} periods={periods} grain={String(args.grain ?? "month")} put={next => put({ members: next })} />}
          {measures.map((m, i) => (
            <div key={`${m.name}-${i}`} data-testid="cohort-measure">
              <Row label={`Adds up · ${words(m.name)}`} right={(
                <Button size="icon-xs" variant="ghost" aria-label={`Take ${words(m.name)} off`}
                  onClick={() => put({ measures: measures.filter((_, j) => j !== i) })}><Icon name="close" size={12} /></Button>
              )} hint={i === 0 ? (cell ? "Added up for each member of the cell, in that period; the largest first."
                : "Added up across each cohort's members, period by period; per member and to date beside it.") : undefined}>
                <span />
              </Row>
              <MeasureRows p={{ agg: m.agg, path: m.path ?? null }} ef={fields} aggs={COHORT_AGGS} note=""
                set={patch => setMeasure(i, { agg: String(patch.agg ?? m.agg), ...(patch.path !== undefined ? { path: patch.path ? String(patch.path) : undefined } : {}) })} />
            </div>
          ))}
          {measures.length < 4 && (
            <div style={{ padding: "0 14px 6px" }}>
              <Button size="xs" variant="outline" data-testid="cohort-add-measure"
                onClick={() => put({ measures: [...measures, { name: freshName(measures.map(x => x.name), "measure"), agg: "sum" }] })}>
                Add something to add up
              </Button>
            </div>
          )}
          <Conditions fields={fields.fields} args={args} put={put} />
        </>
      )}
    </>
  );
}

type Cell = { cohort?: string | ValueRef; period_index?: number | ValueRef };
const COHORT_FROM = (k: string) => k === "date" || k === "text";

/** A cell first asked: read from the canvas's values when it holds a day and a number a click can set, else picked here. */
function firstCell(spec: DashboardSpec): Cell {
  const values = Object.entries(spec.values ?? {});
  const day = values.find(([, v]) => COHORT_FROM(v.kind));
  const n = values.find(([, v]) => v.kind === "number");
  return { cohort: day ? { value_from: day[0] } : "", period_index: n ? { value_from: n[0] } : 0 };
}

/** One cell of a cohort table: its cohort and its periods after, each fixed here or read from a canvas value — so a click
 *  on the heatmap (which sets those two values) lists who is in the cell clicked. */
function CellRows({ cell, periods, grain, put }: { cell: Cell; periods: number; grain: string; put: (next: Cell) => void }) {
  const spec = useContext(WithSpec);
  const values = Object.entries(spec.values ?? {});
  const fromValue = (kinds: (k: string) => boolean) => values.filter(([, v]) => kinds(v.kind))
    .map(([n, v]) => ({ value: n, label: `The value ${v.label}${v.from?.by === "reader" ? " · the reader's" : ""}` }));
  const cohort = cell.cohort;
  const at = cell.period_index;
  const steps = Array.from({ length: Math.max(1, periods) }, (_, i) => ({ value: String(i), label: i === 0 ? `Its first ${grain}` : `${i} ${grain}${i === 1 ? "" : "s"} after` }));
  return (
    <>
      <Row label="Cohort" hint={`Members whose first ${grain} began on this day.`} testid="cohort-cell-cohort">
        {fromValue(COHORT_FROM).length > 0 && (
          <Pick label="Cohort from" value={isValueRef(cohort) ? cohort.value_from : ""} none="A day picked here"
            options={fromValue(COHORT_FROM)} onPick={v => put({ ...cell, cohort: v ? { value_from: v } : "" })} />
        )}
        {!isValueRef(cohort) && (
          <Input type="date" aria-label="The cohort's first day" value={String(cohort ?? "").slice(0, 10)}
            onChange={e => put({ ...cell, cohort: e.target.value })} />
        )}
      </Row>
      <Row label="Period" hint="How many periods after its first the members are listed in." testid="cohort-cell-period">
        {fromValue(k => k === "number").length > 0 && (
          <Pick label="Period from" value={isValueRef(at) ? at.value_from : ""} none="A period picked here"
            options={fromValue(k => k === "number")} onPick={v => put({ ...cell, period_index: v ? { value_from: v } : 0 })} />
        )}
        {!isValueRef(at) && (
          <Pick label="The cell's period" value={String(at ?? 0)} options={keeping(steps, String(at ?? 0))}
            onPick={v => put({ ...cell, period_index: Number(v) })} />
        )}
      </Row>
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
  return (
    <Row label="Period" hint="From the first day, up to the last (not including it) — each a day, or a day a value of the canvas holds, moved some days (the review week's Sunday, and seven days after it).">
      <PeriodEnd label="From" at="start" args={args} put={put} />
      <PeriodEnd label="Up to" at="end" args={args} put={put} />
    </Row>
  );
}

/** One end of a period: a day typed, or a day read from a value of the canvas holding one, moved some days. */
function PeriodEnd({ label, at, args, put }: { label: string; at: "start" | "end"; args: Args; put: (c: Args) => void }) {
  const spec = useContext(WithSpec);
  const days = Object.entries(spec.values ?? {}).filter(([, v]) => v.kind === "date")
    .map(([n, v]) => ({ value: n, label: `The value ${v.label}${v.from?.by === "reader" ? " · the reader's" : ""}` }));
  const got = args[at];
  const ref = isValueRef(got) ? got : null;
  const offset = ref?.offset_days ?? 0;
  const [text, setText] = useState(String(offset));
  const [seen, setSeen] = useState(offset);
  if (seen !== offset) { setSeen(offset); setText(String(offset)); }
  const keepOffset = () => {
    const n = Number(text);
    if (!ref || !Number.isInteger(n) || Math.abs(n) > 3660) { setText(String(offset)); return; }
    put({ [at]: { value_from: ref.value_from, ...(n ? { offset_days: n } : {}) } });
  };
  return (
    <div data-testid={`period-${at}`} style={{ display: "flex", gap: 6, alignItems: "center" }}>
      <span className="aug-fs-xs" style={{ color: "var(--t3)", width: 36, flexShrink: 0 }}>{label}</span>
      {days.length > 0 && (
        // its words are cut to its room, never drawn over the days beside it (2026-12-03: "The value Through · the
        // reader's" covered the box, and a person could not click into it)
        <div style={{ flex: 1, minWidth: 0, overflow: "hidden" }}>
          <Pick label={`${label}: from`} value={ref?.value_from ?? ""} none="A day" options={days}
            onPick={v => put({ [at]: v ? { value_from: v } : "" })} />
        </div>
      )}
      {ref ? (
        <div style={{ width: 64, flexShrink: 0 }}>
          <Input aria-label={`${label}: days from it`} inputMode="numeric" value={text}
            title="Days after the value's day; before it, less than nothing (−7)" onChange={e => setText(e.target.value)} onBlur={keepOffset}
            onKeyDown={e => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
        </div>
      ) : (
        <Input type="date" aria-label={label} value={String(got ?? "").slice(0, 10)} onChange={e => put({ [at]: e.target.value })} />
      )}
    </div>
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

/** A measure's name, kept when the person leaves the field: words become its column's snake name, never one another
 *  measure of the query has. */
function MeasureName({ value, taken, onName }: { value: string; taken: string[]; onName: (v: string) => void }) {
  const [text, setText] = useState(value);
  const [seen, setSeen] = useState(value);
  if (seen !== value) { setSeen(value); setText(value); }
  const keep = () => {
    const name = text.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
    if (!name || /^\d/.test(name) || taken.includes(name)) { setText(value); return; }
    if (name !== value) onName(name);
  };
  return <Input aria-label="The measure's name" value={text} onChange={e => setText(e.target.value)} onBlur={keep}
    onKeyDown={e => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />;
}

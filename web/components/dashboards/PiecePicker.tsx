"use client";

/**
 * What a box set down on the canvas is (the user, 2026-11-19: place a box first, "then I choose what kind of chart, filter or
 * text or picture" — no static list in the panel): one dropdown of every piece the box's kind may be, by what it is for,
 * then "Place it here". Before, this was a list a person chose from first (Arc AP-4; design-mockups/cockpit-builder.html
 * screen 5); every piece it offered is still offered, now in the dropdown of the box it suits.
 *
 * A piece is placed in the section a person chose — the empty one whose "Add a piece" they pressed, or the one chosen in
 * the builder — reading the entity or the set named above the list, with what the ontology offers as its first setup:
 * a table's first properties, a chart across the entity's date, a figure's count. Every placement is a spec the rules
 * accept; a piece that cannot be placed here says why, and is not offered as if it could. The setup changes the rest.
 */
import { useEffect, useMemo, useRef, useState } from "react";

import {
  entityFields, isCategory, isNumber, isText, isTime, nameField, placesOf, ranked, timesOf, type EntityFields,
} from "@/components/dashboards/PieceSetup";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { SelectField } from "@/components/ui/select";
import { FILTER_TYPES, propsOfType } from "@/lib/dashboards/globalFilters";
import { CHART_DAYS, MAX_FILTERS, MAX_LABEL, MAX_TABLE_COLUMNS } from "@/lib/dashboards/catalog";
import {
  addDrawer, addGlobalFilter, freshWireName, nameByPiece, placeFilterColumn, placeGlobalFilterIn, placePiece, putQuery, putSet, sectionsOf, type DashboardSpec,
} from "@/lib/dashboards/edit";
import { choicesOf, isRefused, readSet } from "@/lib/dashboards/sets";
import { withUniqueKeys } from "@/lib/listKeys";
import { cachedObjectCatalog, getDeclaredActions, type DeclaredAction } from "@/lib/objects";
import { getProcesses } from "@/lib/objectTypes";
import { getMetrics, listDashboards, standingApps } from "@/lib/api";
import { SheetChoice } from "@/components/apps/BindingSetup";
import { FIRST_SHOWN, firstQuery } from "@/components/dashboards/CanvasQueries";

/** A piece the page places with its own composer — a card from the store, a note in the person's words, an image they
 *  upload, a recorded finding — in the section the picker was opened for. */
export type HandOff = "card" | "note" | "image" | "finding" | "query" | "question" | "ontology";
const HANDED: readonly string[] = ["card", "note", "image", "finding", "query", "question", "ontology"];

type Placed = "AddRow" | "ObjectTable" | "ObjectDetail" | "ObjectFigure" | "ObjectChart" | "ObjectBreakdown" | "MetricBreakdown" | "CustomApp" | "QueryView" | "ProcessBoard"
  | "ActionButtons" | "ObjectList" | "ObjectMap" | "ObjectTimeline" | "ChooseOne" | "ObjectSearch" | "Period" | "ScenarioInputs" | "ScenarioCompare" | "MetricsLedger" | "ReportView";
/** "Linked" places two things: a set of what the chosen object links to, and a table of it; a drawer is the dashboard's own,
 *  holding a detail of the object it opens on. */
type Kind = Placed | "ObjectFilters" | "GlobalFilter" | "Linked" | "Drawer" | HandOff;
interface Entry { kind: Kind; label: string; says: string; type?: string }
const GROUPS: { group: string; pieces: Entry[] }[] = [
  { group: "Show objects", pieces: [
    { kind: "ObjectTable", label: "Objects table", says: "Rows of a set; a click chooses, a tick collects." },
    { kind: "ObjectList", label: "Object list", says: "A queue as cards: a name, a number, a mark." },
    { kind: "ObjectMap", label: "Map", says: "Each placed by its coordinates; a click chooses one." },
    { kind: "ObjectTimeline", label: "Timeline", says: "Each a bar from one moment to the next." },
    { kind: "ObjectDetail", label: "Object detail", says: "The chosen object's properties and its actions." },
    { kind: "Linked", label: "Linked objects", says: "What the chosen one links to — an order's lines." },
    { kind: "Drawer", label: "Drawer", says: "The chosen one, opened beside the page." },
    { kind: "ontology", label: "From the ontology, by id", says: "A process board, a table, a detail or a button, named by its id." },
  ] },
  { group: "Measure", pieces: [
    { kind: "ObjectFigure", label: "Figure", says: "One number of a set, beside the whole." },
    { kind: "ObjectChart", label: "Chart", says: "Bars across the days, split by a property if you like." },
    { kind: "ObjectBreakdown", label: "Breakdown", says: "Groups by a property, each with its count; they add up to the whole." },
    { kind: "MetricBreakdown", label: "Metric by a dimension", says: "A governed metric grouped by any dimension its source reaches." },
    { kind: "ReportView", label: "Report", says: "Write a lead, show key figures or build a chart or table from a saved answer or edition." },
    { kind: "MetricsLedger", label: "Metrics ledger", says: "The approved metrics for a period, a row each: the figure, its trend, against the period before and a year earlier, and what it means." },
    { kind: "QueryView", label: "View of a query", says: "A table, chart, figure with usual range or comparison from a named query; a click on it may filter the canvas, set a value or several (a heatmap cell's cohort and period), or open a page." },
    { kind: "ProcessBoard", label: "Process board", says: "A process's stages, its promises and what is overdue." },
    { kind: "card", label: "Card", says: "A measured card from the card store." },
    { kind: "query", label: "Your own query", says: "SQL over any table, shown as a table, a figure or a chart." },
    { kind: "finding", label: "Finding", says: "A recorded finding, with its evidence." },
    { kind: "question", label: "Question", says: "Asked in words, answered by the agent on a rhythm." },
  ] },
  // Arc CA, one canvas — a page a model wrote, placed as a piece (the user, 2026-12-02: "Yes, one canvas")
  { group: "Apps", pieces: [
    { kind: "AddRow", label: "Live records", says: "Edit a linked sheet with a review before saving. The sheet controls access." },
    { kind: "CustomApp", label: "Custom app", says: "A page a model wrote and tested, placed here: moved and sized as any module, the canvas's filters reaching its queries." },
  ] },
  { group: "Filter", pieces: [
    { kind: "GlobalFilter", label: "Global filter", says: "Values, a date, a date range, text or a range of numbers, for every card." },
    { kind: "ObjectFilters", label: "Filter column", says: "Values with how many hold each; a reader ticks." },
    { kind: "ObjectSearch", label: "Search", says: "Words that narrow every module over the same objects." },
    { kind: "ChooseOne", label: "Choose one", says: "One object found by name, for the modules that follow it." },
    { kind: "ScenarioInputs", label: "Sliders", says: "The canvas's values on a slider, each moved by hand — or played, a step a second, as a day's hours replay." },
    { kind: "ScenarioCompare", label: "Scenario comparison", says: "Each scenario a reader saved on the sliders, worked out on a view and compared, Better or Worse by its rules." },
  ] },
  { group: "Act", pieces: [
    { kind: "ActionButtons", label: "Action buttons", says: "Declared actions, run on what is chosen or ticked." },
  ] },
  { group: "Words & media", pieces: [
    { kind: "note", label: "Note", says: "Your own words." },
    { kind: "image", label: "Image", says: "A picture you upload." },
  ] },
];

/** Every piece a canvas may hold, grouped — what the palette drags from and the picker offers, one list. */
export const PIECE_GROUPS: readonly { group: string; pieces: readonly { kind: string; label: string; says: string }[] }[] = GROUPS;

const words = (id: string) => id.replace(/[_-]+/g, " ");
const plural = (w: string) => (/s$/i.test(w) ? w : `${w}s`);
/** Words kept to `max` characters, cut between words — "Products of the chosen distribution center" never ends "…cent";
 *  past the limit "the chosen" gives way first, it being what every linked set is of. */
function upTo(text: string, max: number): string {
  const t = text.length > max ? text.replace(" of the chosen ", " of the ") : text;
  if (t.length <= max) return t;
  const cut = t.slice(0, max + 1);
  return cut.slice(0, Math.max(cut.lastIndexOf(" "), 1)).trim();
}

/** The entity a dashboard already reads first — its filter column's, a piece's, a set's — for the picker to start on. */
function firstEntity(spec: DashboardSpec): string {
  for (const el of Object.values(spec.elements)) if (typeof el.props?.entity === "string" && el.props.entity) return el.props.entity;
  for (const name of Object.keys(spec.sets ?? {})) { const r = readSet(spec, name); if (!isRefused(r)) return r.entity; }
  return "";
}

/** Which of the groups a box offers: a chart's (what measures, and what shows objects), a filter's, or every one. */
const ONLY: Record<"chart" | "filter", string[]> = { chart: ["Measure", "Show objects", "Apps"], filter: ["Filter"] };

/** A global filter, offered by its type — single value, multiple values, a date, a range… — as a filter box is set up. */
const BY_TYPE: Entry[] = FILTER_TYPES.map(t => ({ kind: "GlobalFilter" as const, type: t.value, label: t.label,
  says: "Cuts every card it can reach. Its field is chosen next, in its own setup." }));
const idOf = (e: Entry) => (e.type ? `${e.kind}:${e.type}` : e.kind);

export function PiecePicker({ spec, section, connectionId, schema, onPlace, onHandOff, onClose, only, start }: {
  spec: DashboardSpec;
  /** The piece it opens on: the one dragged in from the palette. */
  start?: string;
  /** The canvas toolbar's ask (2026-11-18): only the pieces for a chart, or for a filter; every piece without one. */
  only?: "chart" | "filter" | "all" | null;
  /** The section a piece goes in; the first that holds pieces when none is named. */
  section: string | null;
  connectionId: string;
  schema?: string;
  onPlace: (next: DashboardSpec, note: string) => void;
  onHandOff: (kind: HandOff, section: string | null) => void;
  onClose: () => void;
}) {
  const target = section ?? sectionsOf(spec)[0]?.key ?? null;
  const groups = only && only !== "all" ? ONLY[only] : null;
  const [entities, setEntities] = useState<{ value: string; label: string }[]>([]);
  const [entity, setEntity] = useState(() => firstEntity(spec));
  const [reads, setReads] = useState("");                       // "" — every object of the entity; else a set's name
  const [fields, setFields] = useState<{ entity: string; f: EntityFields } | null>(null);
  const [actions, setActions] = useState<DeclaredAction[] | null>(null);
  const [processes, setProcesses] = useState<{ id: string; entity: string }[] | null>(null);
  // the metric-views plan's M2 — the connection's metrics written as parts, which a metric breakdown may group
  const [groupable, setGroupable] = useState<{ name: string; label: string }[] | null>(null);
  // the person's custom apps on this connection, standing — each one a piece a canvas may place
  const [apps, setApps] = useState<{ id: string; title: string }[] | null>(null);
  const [sheet, setSheet] = useState("");
  const [app, setApp] = useState("");
  useEffect(() => {
    let alive = true;
    cachedObjectCatalog(connectionId).then(c => {
      if (!alive || !c) return;
      const list = c.object_types.map(t => ({ value: t.object_type, label: t.display_name || words(t.object_type) }));
      setEntities(list);
      setEntity(e => e || list[0]?.value || "");
    }).catch(() => { /* the entity the dashboard reads stays offered */ });
    getDeclaredActions(connectionId, schema).then(a => { if (alive) setActions(Object.values(a)); }).catch(() => { if (alive) setActions([]); });
    getProcesses(connectionId, schema).then(p => { if (alive) setProcesses((p?.processes ?? []).map(x => ({ id: x.id, entity: x.entity }))); })
      .catch(() => { if (alive) setProcesses([]); });
    getMetrics(connectionId).then(ms => { if (alive) setGroupable(ms.filter(m => m.groupable && m.connection === connectionId)
      .map(m => ({ name: m.name, label: m.label || words(m.name) }))); }).catch(() => { if (alive) setGroupable([]); });
    listDashboards(connectionId).then(l => { if (alive) setApps(standingApps(l)); }).catch(() => { if (alive) setApps([]); });
    return () => { alive = false; };
  }, [connectionId, schema]);
  // what the piece reads: a set's entity when one is chosen, else the entity chosen
  const set = reads ? readSet(spec, reads) : null;
  const of = set && !isRefused(set) ? set.entity : entity;
  useEffect(() => {
    if (!of) return;
    let alive = true;
    entityFields(of, connectionId, schema).then(f => { if (alive) setFields({ entity: of, f }); }).catch(() => { /* none offered */ });
    return () => { alive = false; };
  }, [of, connectionId, schema]);
  const ef = fields && fields.entity === of ? fields.f : null;
  const noun = entities.find(e => e.value === of)?.label ?? words(of);
  // the sets of the entity chosen — a set of the customers a set of orders reaches is offered under Customer (Arc AP-8b)
  const sets = Object.keys(spec.sets ?? {}).map(n => ({ n, r: readSet(spec, n) }))
    .filter(x => !isRefused(x.r) && (!entity || (x.r as { entity: string }).entity === entity));
  // the pieces a click chooses in, by their keys — a choose-one always names its choice, so it is followed by that
  const tables = Object.entries(spec.elements).filter(([, el]) => ["ObjectTable", "ObjectList", "ObjectMap", "ObjectTimeline"].includes(el.type));
  const chosen = [...choicesOf(spec).values()].filter(c => c.kind === "chosen");
  const hasFilters = Object.values(spec.elements).some(el => el.type === "ObjectFilters");
  const label = (reads ? spec.sets?.[reads]?.label : undefined) ?? plural(noun);

  /** Why a piece cannot be placed here, or "" — and the props it is placed with when it can. */
  const plan = (kind: Kind): { why: string; props?: Record<string, unknown> } => {
    if (kind === "GlobalFilter") return { why: "", props: {} };
    if (!target && kind !== "ObjectFilters" && kind !== "Drawer") return { why: "There is no section to place it in. Add a section first." };
    const scope = reads ? { set: reads } : { entity: of };
    switch (kind) {
      case "ObjectTable": {
        if (!of) return { why: "Choose what it lists above." };
        if (!ef) return { why: "Reading what the ontology offers…" };
        const fs = ef.fields.filter(f => !f.via);
        const columns = [...fs.filter(isTime).slice(0, 1), ...fs.filter(isCategory).slice(0, 2)].map(f => f.path).slice(0, MAX_TABLE_COLUMNS);
        return { why: "", props: { ...scope, ...(columns.length ? { columns } : {}) } };
      }
      case "ObjectDetail":
        if (!tables.length && !chosen.length) return { why: "A detail follows a table, a list, a map or a timeline. Place one first." };
        return { why: "", props: { follows: chosen[0]?.name ?? tables[0][0] } };
      case "ObjectList": {
        if (!of) return { why: "Choose what it lists above." };
        if (!ef) return { why: "Reading what the ontology offers…" };
        const own = ef.fields.filter(f => !f.via);
        const title = nameField(ef);
        const figure = ranked(own.filter(isNumber))[0];
        const mark = own.find(f => isCategory(f) && f.path !== title?.path);
        const time = own.find(isTime);
        // the newest first; a queue read oldest first is one choice away in its setup
        return { why: "", props: { ...scope, title: title?.path, figure: figure?.path, mark: mark?.path, sort: time?.path, descending: time ? true : undefined } };
      }
      case "ObjectMap": {
        if (!of) return { why: "Choose what it places above." };
        if (!ef) return { why: "Reading what the ontology offers…" };
        const at = placesOf(ef);
        if (!at) return { why: `${noun} holds no latitude and longitude to place it by.` };
        return { why: "", props: { ...scope, lat: at.lat.path, lng: at.lng.path, label: nameField(ef)?.path } };
      }
      case "ObjectTimeline": {
        if (!of) return { why: "Choose what it draws above." };
        if (!ef) return { why: "Reading what the ontology offers…" };
        const t = timesOf(ef);
        if (!t) return { why: `${noun} holds fewer than two moments to draw a bar between.` };
        return { why: "", props: { ...scope, start: t.start.path, end: t.end.path, label: nameField(ef)?.path } };
      }
      case "ChooseOne": {
        if (!of) return { why: "Choose what it chooses from above." };
        if (!ef) return { why: "Reading what the ontology offers…" };
        const name = nameField(ef);
        if (!name) return { why: `${noun} holds no name to find one by. A click in a table or a list chooses one.` };
        return { why: "", props: { ...scope, chooses: freshWireName(spec, `chosen ${noun}`), label: name.path } };
      }
      case "ScenarioInputs": {
        // the canvas's values a reader moves on a slider (a value made one in its setup: "On a slider")
        const sliders = Object.entries(spec.values ?? {})
          .filter(([, v]) => v.from?.by === "reader" && !!(v.from as { slider?: unknown }).slider).map(([n]) => n);
        if (!sliders.length) return { why: "No value moves on a slider yet. In Variables, make a number the reader sets, on a slider." };
        return { why: "", props: { values: sliders.slice(0, 6) } };
      }
      case "ScenarioCompare": {
        // the first view that works a formula out from the canvas's values: what each saved scenario is read again on
        const views = Object.entries(spec.elements).filter(([, el]) => el.type === "QueryView"
          && ((el.props as { shown?: { worked?: { op: string }[] } }).shown?.worked ?? []).some(w => w.op === "formula"));
        if (!views.length) return { why: "No view works a formula out from the canvas's values yet. In a view's setup, + under Worked out adds one." };
        const [view, el] = views[0];
        const formulas = ((el.props as { shown: { worked: { op: string; name: string }[] } }).shown.worked).filter(w => w.op === "formula");
        const sliders = Object.entries(spec.values ?? {})
          .filter(([, v]) => v.from?.by === "reader" && !!(v.from as { slider?: unknown }).slider).map(([n]) => n);
        return { why: "", props: { label: "Saved scenarios", view, inputs: sliders.slice(0, 6),
          compare: [{ column: formulas[formulas.length - 1].name, label: words(formulas[formulas.length - 1].name) }] } };
      }
      case "ReportView": return { why: "", props: { label: "Report" } };
      case "MetricsLedger":
        // every approved metric, its own period picker opened on the last whole month — as the Metrics page opens
        return { why: "", props: { label: "Metrics" } };
      case "Period":
        // v15 — the dashboard's one period, placed as a piece; it reads no entity
        if (Object.values(spec.elements).some(el => el.type === "Period")) return { why: "The dashboard holds its period already." };
        return { why: "", props: {} };
      case "ObjectSearch": {
        if (!of) return { why: "Choose what it searches above." };
        if (!ef) return { why: "Reading what the ontology offers…" };
        const text = nameField(ef) ?? ef.fields.find(f => !f.via && isText(f));
        if (!text) return { why: `${noun} holds no words to look for.` };
        return { why: "", props: { entity: of, path: text.path, label: upTo(`Find ${plural(noun).toLowerCase()}`, MAX_LABEL) } };
      }
      case "Drawer": {
        if (target && spec.elements[target]?.type === "Drawer") return { why: "A drawer opens beside the page. It holds modules, not a drawer." };
        if (!chosen.length) return { why: "Nothing names the object a click chooses yet. Name it in the setup of a table, a list, a map or a timeline." };
        const free = chosen.find(c => !Object.values(spec.elements).some(el => el.type === "Drawer" && el.props.opens_on === c.name));
        if (!free) return { why: "Each chosen object opens its drawer already." };
        return { why: "", props: { opens_on: free.name } };
      }
      case "Linked": {
        if (!chosen.length) return { why: "Nothing names the object a click chooses yet. Name it in the setup of a table, a list, a map or a timeline." };
        if (!of) return { why: "Choose what it lists above — an order's lines, say." };
        if (!ef) return { why: "Reading what the ontology offers…" };
        // what names the chosen object's key: an order line's `order_id` names its order
        for (const c of chosen) {
          const one = words(c.entity).toLowerCase().replace(/s$/, "").replace(/ /g, "_");
          const path = ef.fields.find(f => !f.via && f.path.toLowerCase() === `${one}_id`)?.path;
          if (path && c.entity.toLowerCase() !== of.toLowerCase()) return { why: "", props: { choice: c.name, path, entity: of } };
        }
        return { why: `${noun} names none of the objects a click chooses here.` };
      }
      case "ObjectFigure":
        if (!of) return { why: "Choose what it counts above." };
        return { why: "", props: { ...scope, label: upTo(label, MAX_LABEL), agg: "count" } };
      case "ObjectChart": {
        if (!of) return { why: "Choose what it draws above." };
        if (!ef) return { why: "Reading what the ontology offers…" };
        const time = ef.fields.find(f => !f.via && isTime(f));
        if (!time) return { why: `${noun} holds no date to draw across.` };
        return { why: "", props: { ...scope, label: upTo(`${label}, by ${time.label.toLowerCase()}`, MAX_LABEL), time: time.path, days: CHART_DAYS[1] ?? 14 } };
      }
      case "ObjectBreakdown": {
        if (!of) return { why: "Choose what it groups above." };
        if (!ef) return { why: "Reading what the ontology offers…" };
        const group = ef.fields.find(isCategory);
        if (!group) return { why: `${noun} has no property to group by.` };
        return { why: "", props: { ...scope, label: upTo(`${label} by ${group.label.toLowerCase()}`, MAX_LABEL), by: group.path,
          measures: [{ agg: "count" }] } };
      }
      case "MetricBreakdown": {
        if (groupable === null) return { why: "Reading the metrics…" };
        const m = groupable[0];
        if (!m) return { why: "No metric here can be grouped yet — write one as parts in the Semantic Layer (Metrics ▸ Write as parts)." };
        return { why: "", props: { metric: m.name, label: upTo(m.label, MAX_LABEL) } };
      }
      case "QueryView": {
        // the canvas's first query, or a first one made for it on placing (`place`)
        const first = Object.entries(spec.queries ?? {})[0];
        if (first) return { why: "", props: { query: first[0], label: upTo(first[1].label, MAX_LABEL), shown: FIRST_SHOWN } };
        if (groupable === null) return { why: "Reading the metrics…" };
        return { why: "", props: { query: "", label: "Query", shown: FIRST_SHOWN } };
      }
      case "AddRow": return sheet ? { why:"", props:{ sheet, h:6 } } : { why:"Choose a sheet to link." };
      case "CustomApp": {
        if (apps === null) return { why: "Reading your apps…" };
        const a = apps.find(x => x.id === app) ?? apps[0];
        if (!a) return { why: "You have no custom app on this connection yet. Make one with New app in the Apps area, then place it here." };
        return { why: "", props: { app: a.id, label: upTo(a.title, MAX_LABEL) } };
      }
      case "ProcessBoard": {
        if (processes === null) return { why: "Reading the declared processes…" };
        const p = processes.find(x => !of || words(x.entity).toLowerCase() === words(of).toLowerCase()) ?? processes[0];
        if (!p) return { why: "This connection declares no process. Declare one in Ontology ▸ Processes." };
        return { why: "", props: { process: p.id } };
      }
      case "ObjectFilters": {
        if (hasFilters) return { why: "The dashboard has its filter column. It holds one." };
        if (!entity) return { why: "Choose what it filters above." };
        if (!ef || fields?.entity !== entity) return { why: "Reading what the ontology offers…" };
        const props = ef.fields.filter(isCategory).slice(0, Math.min(3, MAX_FILTERS))
          .map(f => ({ path: f.path, label: upTo(f.label, MAX_LABEL), ...(f.via ? { via: upTo(f.via, MAX_LABEL) } : {}) }));
        if (!props.length) return { why: `${noun} has no property to filter by.` };
        return { why: "", props: { entity, properties: props, ...(reads ? { set: reads } : {}) } };
      }
      case "ActionButtons": {
        if (actions === null) return { why: "Reading the declared actions…" };
        if (!actions.length) return { why: "No action is declared here. Declare one in Ontology ▸ Actions." };
        const on = actions.find(a => words(a.entity || a.object_type).toLowerCase() === words(of).toLowerCase()) ?? actions[0];
        return { why: "", props: { buttons: [{ action: on.id }] } };
      }
      default:
        return { why: "" };
    }
  };

  const place = (e: Entry) => {
    if (HANDED.includes(e.kind)) { onHandOff(e.kind as HandOff, target); return; }
    const p = plan(e.kind);
    if (p.why || !p.props) return;
    let next: DashboardSpec | null = null;
    // a filter box's global filter is placed in the box's section, of the type chosen; one asked for nowhere goes to the column
    if (e.kind === "GlobalFilter") {
      next = target ? placeGlobalFilterIn(spec, target, { ...propsOfType(e.type ?? "multi"), title: "Filter" }).spec : addGlobalFilter(spec).spec;
    }
    else if (e.kind === "ObjectFilters") next = placeFilterColumn(spec, p.props).spec;
    else if (e.kind === "Drawer") {
      const on = String(p.props.opens_on);
      next = addDrawer(spec, upTo(`The ${words(on).replace(/^chosen /, "")}`, MAX_LABEL), on).spec;
    } else if (e.kind === "Linked") {
      // a set of what the chosen object links to, named for it, and a table of the set — "Order items of the chosen order"
      const choice = String(p.props.choice);
      const said = upTo(`${plural(noun)} of the ${words(choice)}`, MAX_LABEL);
      const name = freshWireName(spec, said);
      const withSet = putSet(spec, name, { label: said, entity: String(p.props.entity), linked_to: { choice, path: String(p.props.path) } });
      const placed = placePiece(withSet, "ObjectTable", { set: name }, target ?? undefined);
      if (!placed.key) return;
      next = target ? nameByPiece(placed.spec, target, said) : placed.spec;
    } else if (e.kind === "QueryView" && !p.props.query) {
      // a canvas with no query yet: its first is made for the view — the connection's first governed metric, by week
      void (async () => {
        const def = await firstQuery(connectionId);
        if (!def) return;
        const name = freshWireName(spec, def.label);
        const placed = placePiece(putQuery(spec, name, def), "QueryView", { query: name, label: upTo(def.label, MAX_LABEL), shown: FIRST_SHOWN }, target ?? undefined);
        if (!placed.key) return;
        onPlace(target ? nameByPiece(placed.spec, target, def.label) : placed.spec, "a view of a query placed by hand");
        onClose();
      })();
      return;
    } else {
      const placed = placePiece(spec, e.kind as Placed, p.props, target ?? undefined);
      if (!placed.key) return;
      // a new section is called by what its first piece reads — "Shipped late", never a chart's whole label — a detail by
      // what it shows ("The chosen order"), a row of buttons by what they do
      const name = e.kind === "ObjectDetail" ? (chosen.length ? `The ${words(String(p.props.follows))}` : "The chosen one")
        : e.kind === "AddRow" ? "Live records" : e.kind === "ActionButtons" ? "Actions" : e.kind === "ProcessBoard" ? words(String(p.props.process)).replace(/^./, c => c.toUpperCase())
          : e.kind === "ObjectSearch" ? "Search" : e.kind === "Period" ? "Period" : e.kind === "MetricBreakdown" || e.kind === "CustomApp" || e.kind === "QueryView" ? String(p.props.label) : e.kind === "ChooseOne" ? `Choose ${/^[aeiou]/i.test(noun) ? "an" : "a"} ${noun.toLowerCase()}` : label;
      next = target ? nameByPiece(placed.spec, target, name) : placed.spec;
    }
    onPlace(next, `${e.label.toLowerCase()} placed by hand`);
    onClose();
  };

  // every piece the box may be, in the order asked (a chart's opens on what measures, then what shows objects); a filter's
  // global filter by each of its types
  const entries = useMemo(() => (groups ? groups.flatMap(name => GROUPS.filter(g => g.group === name)) : GROUPS)
    .flatMap(g => g.pieces.flatMap(p => (p.kind === "GlobalFilter" ? BY_TYPE : [p])).map(p => ({ ...p, group: g.group }))), [groups]);
  const [pick, setPick] = useState(() => (start && entries.some(e => idOf(e) === start) ? start
    : start && entries.find(e => e.kind === start) ? idOf(entries.find(e => e.kind === start)!) : idOf(entries[0] ?? GROUPS[0].pieces[0])));
  const chosenEntry = entries.find(e => idOf(e) === pick) ?? entries[0];
  const why = !chosenEntry ? "" : HANDED.includes(chosenEntry.kind) ? (target ? "" : "There is no section to place it in.")
    : plan(chosenEntry.kind as Placed | "ObjectFilters" | "GlobalFilter" | "Linked" | "Drawer").why;
  // what the piece reads is asked only of a piece that reads objects
  const readsObjects = !!chosenEntry && !HANDED.includes(chosenEntry.kind) && !["AddRow", "GlobalFilter", "ProcessBoard", "ActionButtons", "ObjectDetail", "Drawer", "MetricBreakdown", "CustomApp", "QueryView",
    // nor what reads the canvas's values or the governed metrics, never an entity (2026-12-03: placing a Metrics ledger asked
    // which entity it read, and offered "Case")
    "ScenarioInputs", "ScenarioCompare", "MetricsLedger", "ReportView"].includes(chosenEntry.kind);
  // a box opened on a piece already known — dragged in from the palette, or a filter from the toolbar's — that asks nothing
  // more is placed at once, set up from there: never a second click on "Place it here" (2026-12-03). One that asks what
  // it reads, or which app, waits for that choice here.
  const placedOnce = useRef(false);
  const ready = !!chosenEntry && (!!start || only === "filter") && !readsObjects && !HANDED.includes(chosenEntry.kind)
    && chosenEntry.kind !== "CustomApp" && chosenEntry.kind !== "AddRow" && !why;
  useEffect(() => {
    if (!ready || placedOnce.current || !chosenEntry) return;
    placedOnce.current = true;
    place(chosenEntry);
  });
  return (
    <div data-testid="piece-picker" role="region" aria-label="What this box is"
      style={{ display: "flex", flexDirection: "column", gap: 10, padding: "12px 14px" }}>
      <SelectField aria-label="What it is" data-testid="piece-picker-kind" value={pick} onChange={e => setPick(e.target.value)}>
        {withUniqueKeys(entries, idOf).map(([k, e]) => <option key={k} value={idOf(e)}>{groups && groups.length === 1 ? e.label : `${e.group} · ${e.label}`}</option>)}
      </SelectField>
      {readsObjects && (
        <div style={{ display: "grid", gridTemplateColumns: "1fr", gap: 8 }}>
          <SelectField aria-label="What it reads" value={entity} onChange={e => { setEntity(e.target.value); setReads(""); }}>
            {!entity && <option value="">Choose an entity</option>}
            {withUniqueKeys([...entities, ...(entity && !entities.some(x => x.value === entity) ? [{ value: entity, label: words(entity) }] : [])], x => x.value)
              .map(([k, x]) => <option key={k} value={x.value}>{x.label}</option>)}
          </SelectField>
          {sets.length > 0 && (
            <SelectField aria-label="Which of them" value={reads} onChange={e => setReads(e.target.value)}>
              <option value="">Every one</option>
              {withUniqueKeys(sets, x => x.n).map(([k, x]) => <option key={k} value={x.n}>{spec.sets?.[x.n]?.label ?? x.n}</option>)}
            </SelectField>
          )}
        </div>
      )}
      {chosenEntry?.kind === "AddRow" && <SheetChoice value={sheet} onPick={setSheet} />}
      {chosenEntry?.kind === "CustomApp" && apps && apps.length > 0 && (
        <SelectField aria-label="Which app" data-testid="piece-picker-app" value={app || apps[0].id} onChange={e => setApp(e.target.value)}>
          {withUniqueKeys(apps, x => x.id).map(([k, x]) => <option key={k} value={x.id}>{x.title}</option>)}
        </SelectField>
      )}
      {chosenEntry && (
        <div className="aug-fs-sm" data-testid="piece-picker-says" style={{ color: why ? "var(--amb4)" : "var(--t2)", lineHeight: 1.45 }}>
          {why || chosenEntry.says}
        </div>
      )}
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <Button size="sm" data-testid="piece-picker-place" disabled={!chosenEntry || !!why} onClick={() => chosenEntry && place(chosenEntry)}>
          <Icon name="check" size={14} /> {chosenEntry && HANDED.includes(chosenEntry.kind) ? "Set it up" : "Place it here"}
        </Button>
        <Button size="sm" variant="ghost" data-testid="piece-picker-close" onClick={onClose}>Cancel</Button>
      </div>
    </div>
  );
}

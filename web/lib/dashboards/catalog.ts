/**
 * The dashboard's catalog — the ONE home of what a composed dashboard may contain (Arc CT, CT-2;
 * ROADMAP §3.50; the canvas,
 * docs/COCKPIT_CANVAS_2026-10-08.md).
 *
 * Seven components, no actions. The law of the arc is in the `Card`: it holds a card's id and
 * nothing about what that card measures. Its SQL, its limits, its history and its provenance
 * stay in the card store, and it is drawn by `DashboardTile`.
 *
 * Two of the seven are a person's own and measure nothing (the canvas, 2026-10-08). A `Note`
 * is their words, typed by them; an `Image` is a file they uploaded, by its object id. Both say
 * who placed them and when — stamped by the server, never by the browser — and neither is a
 * source: the narrator does not read a note, no claim cites it, a model never writes one. A
 * model may move either or take it off, because that is arrangement.
 *
 * Every element in a section has a `size`, from a closed set (the user, 2026-10-08: "make each
 * component size adjustable… without losing the elegance and robustness"): a column span of 1
 * to 3 and a row span of 1 or 2, six names, never free pixels. Left out, an element is small.
 *
 * A section a person has resized is on the GRID instead (Arc AP, the user 2026-10-10: "they become
 * either too large or small.. The size needs to be adjusted one grade point at a time"): twelve
 * columns and rows of one grade, each element placed by `w` columns and `h` rows, within what its
 * kind may take (`LIMITS`). Still never pixels — the spec says grid units, and the screen draws them.
 *
 * What the library's own `catalog.validate` checks, measured in CT-1: component NAMES and the
 * shape of an element. It does not check a prop against its schema — a tone outside the list,
 * a number where a card id belongs and a prop nobody declared all pass. `rules.ts` checks
 * those; this file only declares them.
 *
 * The server reads this vocabulary through the validator bundle (`pramanyx/dashboards/validate.py`)
 * rather than holding a second copy.
 */
import { reportConfig } from "@/lib/reportElement";
import { DATE_PRESETS } from "@/lib/dashboards/datePresets";
import { defineCatalog } from "@json-render/core";
import { schema } from "@json-render/react/schema";
import { z } from "zod";

/** Raised when a component or a prop is added, renamed or removed. 2: Note, Image and `size`. 3: the ontology's
 *  pieces — ProcessBoard, ObjectTable, ObjectDetail and ActionButton (Arc OC-4). 4: a dashboard started from an object —
 *  ObjectFilters, ObjectFigure and ObjectChart (2026-10-10). 5: a dashboard built in place (Arc AP-1, 2026-10-10) — sizes
 *  one grade at a time (a section's `grid`, each placed element's `w` and `h`, the filter column's `w`) and a chart's
 *  measure and split (`agg`, `path`, `format`, `split`, `top`). 6: a dashboard wired as an App (Arc AP-2, AP-3, 2026-10-11) —
 *  named `sets` and `values` the pieces read, the objects a reader chooses and ticks named and read by others
 *  (`chooses`, `ticks`, `shows`, `set_from`, `of`), and ActionButtons whose parameters come from them. 7: a structure of
 *  pieces (Arc AP-4, 2026-10-11) — a section laid out in columns, rows or tabs of sections of its own (`layout`, a child's
 *  `w` in twelfths), a section that holds nothing yet, and one that goes untitled. 8: variables (Arc AP-8, 2026-10-11) — a
 *  value of a day, a value that comes from the reader, a set's count or the object a reader chose (`from`), and a set's
 *  condition comparing any value as its kind allows. 9: a set's linked objects (`traverse`) and a set combined with
 *  another — either, both, but not (`combine`; Arc AP-8b, 2026-10-11). 10: a value of yes or no and a list, and a value
 *  summed from a set or read from a query of the dashboard's own (`sum`, `query`; Arc AP-8c, 2026-10-12). 11: a Question —
 *  asked by the agent on a rhythm and shown as the Data Canvas shows an answer (PENDING 54, 2026-10-23). 12: a breakdown —
 *  an entity's objects grouped by one property, a measure or three per group, always adding up to the whole, a click on
 *  a group the filter column's click (ObjectBreakdown), and the rows of a table or a list a declared rule or segment
 *  admits, marked in a tone (`marked`, 2026-10-28). 13: a dashboard made from a file: a filter column over
 *  a table, the sliders of a scenario, and adding a row to its sheet (2026-11-03). 14: free placement on a section's grid —
 *  an element's column and row (`x`, `y`), gaps allowed, never two on one cell (2026-11-18). 15: the period as a piece on
 *  the dashboard (`Period`), one per dashboard, saying what it opens on (2026-11-18). 16: a placed card's own look —
 *  its title (the card's when unset) and whether it shows, a description, and how its numbers are written: decimals,
 *  compact or whole, negatives in parentheses (`title`, `show_title`, `description`, `number`; 2026-11-18). 17: a bar
 *  or a colour scale on a table's number column (`columns_look`, on a placed card and an objects table), and one colour
 *  for a value on every card of the dashboard (`colors` on the root: a field's value to one of the six series colours;
 *  2026-11-18). 18: a placed card the dashboard's filters do not cut (`not_filtered`), and a page kept from its readers
 *  (`hidden` on a tab; 2026-11-18). 19: global filters. 20: filters that link, open on a value, name a date that moves, wait for
 *  Apply, hold to one page, match words exactly and feed a value; a card's fixed filters and the filters it ignores (2026-11-19).
 *  21: the datasets a dashboard's charts are built on (`datasets` on the spec), and the one a placed card is built on
 *  (`dataset`); whether the filters panel is put away as a reader first sees it (`filters_shut` on the root; 2026-11-19). */
export const DASHBOARD_VOCABULARY_VERSION = 26;
/** v21 — a dataset's name, as the spec holds it and a placed card names it. */
export const DATASET_NAME = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
/** v19 — how a global filter is chosen from (the user, 2026-11-18). */
export const GLOBAL_FILTER_KINDS = ["multi", "single", "date", "date_range", "text", "range"] as const;
export type GlobalFilterKind = (typeof GLOBAL_FILTER_KINDS)[number];
/** How a filter of multiple values is offered: a list of every value, or a dropdown. A list unless said. */
export const MULTI_SHOWS = ["list", "dropdown"] as const;
export const MAX_GLOBAL_FILTERS = 12;
export const MAX_FILTER_DESCRIPTION = 200;

/** The five tones an answer part may carry (`pramanyx/agent/present_tool.py`); parity is tested. */
export const TONES = ["good", "warn", "bad", "info", "neutral"] as const;
export type Tone = (typeof TONES)[number];

export const MAX_TITLE = 120;
export const MAX_LABEL = 40;
export const MAX_COLUMNS = 4;
/** A note is a reminder, not a document: a Markdown subset, this long at most. */
export const MAX_NOTE = 2000;
/** An image's caption, which also stands for it when the reader may not see it. */
export const MAX_CAPTION = 120;
/** A placed card's own description (v16): a line or two under its title. */
export const MAX_CARD_DESCRIPTION = 400;

/** The sizes an element may take: columns across × rows down. A section never draws more
 *  columns than it has, so a span is cut to the section's columns when it is drawn. */
export const SIZES = ["small", "wide", "tall", "large", "full", "hero"] as const;
export type Size = (typeof SIZES)[number];
export const SPAN: Record<Size, { w: 1 | 2 | 3; h: 1 | 2 }> = {
  small: { w: 1, h: 1 }, wide: { w: 2, h: 1 }, tall: { w: 1, h: 2 },
  large: { w: 2, h: 2 }, full: { w: 3, h: 1 }, hero: { w: 3, h: 2 },
};
/** The size whose span this is, when one has it. */
export function sizeOf(w: number, h: number): Size | null {
  return SIZES.find(s => SPAN[s].w === w && SPAN[s].h === h) ?? null;
}

/** The grid a resized section is laid on (Arc AP-1): twelve columns, and rows whose GRADE — a row and the gap under
 *  it — is 40 px, so one step of height is always 40 px and one step of width one column. The gap is thin, 8 px (the
 *  user, 2026-11-19, beside a peer product's board: "the margin between two components very thin.. ours is big and looks
 *  tacky" — then, at 6 px, "increase only slightly": two cards' resize handles overlapped); the row took what the gap
 *  gave up, so every card kept its place and its height. */
export const GRID = { columns: 12, row: 32, gap: 8 } as const;

/** Arc AP-4 — how a section splits into sections of its own: side by side (each taking a width in twelfths), one under
 *  another, or one at a time as tabs. A section that holds pieces says none. */
export const LAYOUTS = ["columns", "rows", "tabs"] as const;
export type Layout = (typeof LAYOUTS)[number];
/** How deep sections sit inside sections — past three, a reader loses the page's shape. */
export const MAX_DEPTH = 3;
export const GRADE = GRID.row + GRID.gap;
/** How tall `h` rows are drawn: the rows and the gaps between them. */
export const rowsTall = (h: number): number => h * GRID.row + Math.max(0, h - 1) * GRID.gap;
/** The most rows anything may take. */
export const MAX_ROWS = 30;
/** The furthest row an element may start on in a section: room for gaps a person leaves, and never a runaway. */
export const MAX_GRID_ROW = 400;

/** What each kind may take on the grid — columns and rows, least and most — so nothing becomes too small to read or
 *  too large for what it holds (the user, 2026-10-10). A card may be a figure or a chart, so it takes either's room. */
export const LIMITS = {
  Card: { w: [2, 12], h: [2, 16] },
  Note: { w: [2, 12], h: [2, 16] },
  Image: { w: [2, 12], h: [3, 16] },
  ProcessBoard: { w: [3, 12], h: [4, 14] },
  ObjectTable: { w: [4, 12], h: [4, 20] },
  ObjectDetail: { w: [2, 12], h: [3, 16] },
  ObjectFigure: { w: [2, 6], h: [2, 4] },
  ObjectChart: { w: [3, 12], h: [4, 14] },
  ObjectBreakdown: { w: [3, 12], h: [4, 16] },
  MetricBreakdown: { w: [3, 12], h: [4, 16] },
  CustomApp: { w: [3, 12], h: [6, 60] },
  QueryView: { w: [2, 12], h: [2, 30] },
  ActionButtons: { w: [2, 12], h: [2, 6] },
  ObjectList: { w: [3, 12], h: [4, 20] },
  ObjectMap: { w: [3, 12], h: [5, 20] },
  ObjectTimeline: { w: [4, 12], h: [4, 20] },
  ChooseOne: { w: [2, 12], h: [4, 14] },
  GlobalFilter: { w: [2, 12], h: [2, 8] },
  ObjectSearch: { w: [2, 12], h: [3, 4] },
  Question: { w: [4, 12], h: [6, 30] },
  ScenarioInputs: { w: [4, 12], h: [3, 10] },
  ScenarioCompare: { w: [4, 12], h: [3, 20] },
  ReportView: { w: [3, 12], h: [3, 40] },
  MetricsLedger: { w: [6, 12], h: [6, 40] },
  AddRow: { w: [3, 12], h: [2, 10] },
  Period: { w: [3, 12], h: [2, 3] },
} as const satisfies Record<string, { w: readonly [number, number]; h: readonly [number, number] }>;
export type GridKind = keyof typeof LIMITS;

/** The filter column's width, in grades of 40 px: 200 to 400 px. Left out, it is 218 px (the user, 2026-11-19: a fifth narrower, the room to the dashboard). */
export const FILTER_WIDTH = { least: 5, most: 10 } as const;
export const FILTER_DEFAULT_PX = 218;

/** A card id as the card store writes it: eight hex characters, or an id its caller chose. */
const CARD_ID = /^[A-Za-z0-9_-]{1,64}$/;
/** An uploaded object's id, as the volume store writes it. */
const OBJECT_ID = /^[A-Za-z0-9_-]{1,64}$/;
/** A tab's name is an identifier the state holds, never text a reader sees. */
const TAB_NAME = /^[a-z][a-z0-9_-]{0,31}$/;
/** An id the ontology declares — an entity, a segment, a process, an action — by its own spelling. */
const ONTOLOGY_ID = /^[A-Za-z_][A-Za-z0-9_ .-]{0,127}$/;
/** A property path through to-one links (`status`, `user.country`). */
const PROPERTY_PATH = /^[A-Za-z_][A-Za-z0-9_.]{0,127}$/;
/** An element key in the same spec. */
const ELEMENT_KEY = /^[A-Za-z0-9_-]{1,64}$/;
/** A set's, a value's or a choice's name (Arc AP-2) — an identifier the spec holds, never text a reader sees. */
export const WIRE_NAME = /^[a-z][a-z0-9_-]{0,39}$/;
/** A declared action's parameter, by its own spelling. */
const PARAM_NAME = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
export const MAX_SETS = 12;
export const MAX_VALUES = 8;
/** Arc CA, queries and events (the user, 2026-12-02, after Appsmith: "Queries and events first") — a canvas's named
 *  queries: each a governed metric or an object query, asked through the door a custom app's call goes through, read by
 *  any query view; a condition of one may read a value by name (`value_from`), so a reader's choice runs it again. */
export const MAX_QUERIES = 16;
/** A governed metric; an entity's objects measured; journeys through ordered steps; members followed from their first
 *  period (`pramanyx/semantic/journeys.py`) — each worked out where the rows live; (2026-12-03) the objects themselves,
 *  each a row — the oldest orders waiting to ship; and (2026-12-03) a statement of one's own, `{"sql"}`, reading the
 *  canvas's values as `{{name}}`, written in the Data tab or asked for in words. */
export const QUERY_OPS = ["metric", "query", "funnel", "cohort", "rows", "sql"] as const;
export const dashboardQuery = z.object({
  label: z.string().min(1).max(MAX_LABEL),
  op: z.enum(QUERY_OPS),
  args: z.record(z.string(), z.unknown()),
}).strict();
export type DashboardQueryDef = z.infer<typeof dashboardQuery>;
/** What a click on a query view does (its event): cut the canvas by what was clicked, set a value to it, open a page
 *  of the canvas filtered to it, or (2026-12-03) set several values, each to a column of what was clicked — a heatmap's
 *  cell is a cohort and a period, both set by one click. */
export const ON_CLICK = ["filter", "value", "page", "values"] as const;
/** The values one click may set. */
export const MAX_CLICK_VALUES = 4;
/** The conditions a set keeps of its own, beside the set it starts from. */
export const MAX_WHERE = 6;
export const MAX_BUTTONS = 6;
/** The most ticked objects one press runs an action on — each run its own, through the executor (the user's call 5). */
export const MAX_TICKED_RUNS = 50;
/** Arc AP-8b — how a set is combined with another: in either, in both, or in this one but not that. */
export const SET_COMBINES = ["either", "both", "but_not"] as const;
export type SetCombine = (typeof SET_COMBINES)[number];
/** Arc AP-8b — how many sets deep a set may read sets — the object door's own bound (`MAX_SET_DEPTH`). */
export const MAX_SET_DEPTH = 4;
/** What a set's condition may say: the object door's own operators, and `in_last` — the last N days, today included. */
export const SET_OPS = ["=", "!=", ">", ">=", "<", "<=", "in", "not_in", "is_null", "not_null", "in_last"] as const;
export type SetOp = (typeof SET_OPS)[number];
/** What a value is: a number of days a condition counts back, a number, a word — or a day (Arc AP-8, "2026-10-11"); and
 *  (Arc AP-8c) yes or no, or a list of words or numbers a set keeps objects among. */
export const VALUE_KINDS = ["days", "number", "text", "date", "yesno", "list"] as const;
/** Arc AP-8 — where a value comes from: the author, who sets it once; the reader, on the page, from the choices the
 *  author offers or as they type; how many objects a set holds; or a property of the object a reader chose. Arc AP-8c —
 *  a property summed over a set's objects; or the first value of a query of the dashboard's own (each row's, for a list). */
export const VALUE_SOURCES = ["author", "reader", "count", "chosen", "sum", "query"] as const;
/** Arc AP-8c — the most items a list holds: as many as a set's condition lists. */
export const MAX_LIST = 30;
/** The most choices a reader's value offers. */
export const MAX_VALUE_OPTIONS = 12;
/** What a set's condition may compare with a value: an equality for a word, any comparison for a number or a day, and
 *  the last days for a number of days. */
export const VALUE_OPS = ["=", "!=", ">", ">=", "<", "<=", "in_last", "in", "not_in"] as const;
/** A day, as a value holds it. */
export const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

const literal = z.union([z.string().max(120), z.number().finite(), z.boolean()]);

/** One condition a set keeps (Arc AP-2): a property, an operator and what it compares with — a literal, a list, or a
 *  value the author set once (`value_from`). */
export const setCondition = z.object({
  path: z.string().regex(PROPERTY_PATH),
  op: z.enum(SET_OPS),
  value: literal.nullable().optional(),
  values: z.array(z.union([z.string().max(120), z.number().finite()])).max(30).nullable().optional(),
  value_from: z.string().regex(WIRE_NAME).nullable().optional(),
  /** A day read from the value, moved this many days — orders placed before the day after a period's last (2026-12-03). */
  offset_days: z.number().int().min(-3660).max(3660).nullable().optional(),
}).strict();

/** A named set of objects pieces read (Arc AP-2): an entity, or another set it starts from, kept to one segment and
 *  the author's conditions, and — for a set of what an object links to — to the objects whose `path` is the key of the
 *  object a reader chose (`linked_to`). The reader's filter column narrows it too. */
export const dashboardSet = z.object({
  label: z.string().min(1).max(MAX_LABEL),
  entity: z.string().regex(ONTOLOGY_ID).nullable().optional(),
  from: z.string().regex(WIRE_NAME).nullable().optional(),
  segment: z.string().regex(ONTOLOGY_ID).nullable().optional(),
  where: z.array(setCondition).max(MAX_WHERE).nullable().optional(),
  linked_to: z.object({ choice: z.string().regex(WIRE_NAME), path: z.string().regex(PROPERTY_PATH) }).strict().nullable().optional(),
  /** Arc AP-8b — after its own start, segment and conditions: the objects of `entity` its objects reach through `link`
   *  — the customers of the waiting orders. The set is then a set of that entity. */
  traverse: z.object({ link: z.string().regex(ONTOLOGY_ID), entity: z.string().regex(ONTOLOGY_ID) }).strict().nullable().optional(),
  /** Arc AP-8b — last: combined with another set of the same entity — in either, in both, or in this one but not that. */
  combine: z.object({ op: z.enum(SET_COMBINES), set: z.string().regex(WIRE_NAME) }).strict().nullable().optional(),
}).strict();
export type DashboardSetDef = z.infer<typeof dashboardSet>;

/** Arc AP-8 — where a value comes from; none, the author. */
export const valueSource = z.union([
  z.object({ by: z.literal("author") }).strict(),
  z.object({ by: z.literal("reader"), options: z.array(z.union([z.number().finite(), z.string().max(120)])).max(MAX_VALUE_OPTIONS).nullable().optional(),
    /** A number the reader moves on a slider, in a What if tab rather than the bar of values (`ScenarioInputs`). */
    slider: z.object({ min: z.number().finite(), max: z.number().finite(), step: z.number().positive().finite(), unit: z.enum(["percent", "number"]),
      /** It plays: a step a second at 1×, from where it is to its end — a day replayed hour by hour (2026-12-03). */
      play: z.boolean().nullable().optional() }).strict().nullable().optional(),
    /** A list held in the order its reader picks, each choice numbered — a funnel's steps (2026-12-03) — rather than in
     *  the order offered. */
    ordered: z.boolean().nullable().optional() }).strict(),
  z.object({ by: z.literal("count"), set: z.string().regex(WIRE_NAME) }).strict(),
  z.object({ by: z.literal("chosen"), choice: z.string().regex(WIRE_NAME), path: z.string().regex(/^[A-Za-z_][A-Za-z0-9_]{0,127}$/) }).strict(),
  z.object({ by: z.literal("sum"), set: z.string().regex(WIRE_NAME), path: z.string().regex(PROPERTY_PATH) }).strict(),
  z.object({ by: z.literal("query"), card: z.string().min(1).max(64), column: z.string().min(1).max(128).nullable().optional() }).strict(),
]);
export type ValueSource = z.infer<typeof valueSource>;

/** A value sets and queries read (Arc AP-2): "Window · 14 days" — set once by the author, or (Arc AP-8) by the reader on
 *  the page, counted from a set, or read from the object a reader chose. A value counted or read has no value of its own. */
export const dashboardValue = z.object({
  label: z.string().min(1).max(MAX_LABEL),
  kind: z.enum(VALUE_KINDS),
  value: z.union([z.number().finite(), z.string().max(120), z.boolean(),
    z.array(z.union([z.number().finite(), z.string().max(120)])).max(MAX_LIST)]).nullable().optional(),
  from: valueSource.nullable().optional(),
}).strict();
export type DashboardValueDef = z.infer<typeof dashboardValue>;

/** Where one parameter of a button's action comes from (Arc AP-3): the object a reader chose or the ones they ticked
 *  (`from` a choice), every object of a set (`set` — asks first), the form (`ask`), or the same value every time. */
export const paramSource = z.union([
  z.object({ from: z.string().regex(WIRE_NAME) }).strict(),
  z.object({ set: z.string().regex(WIRE_NAME) }).strict(),
  z.object({ ask: z.literal(true) }).strict(),
  z.object({ value: z.union([z.string().max(200), z.number().finite(), z.boolean()]) }).strict(),
]);
export type ParamSource = z.infer<typeof paramSource>;

/** One button (Arc AP-3): a declared action, each of its parameters from one source, whether it asks first, what it
 *  does when it cannot run, and the sets read again after it runs. The declaration owns who may press it, its
 *  criteria, its risk and its approval; nothing here loosens them. */
export const actionButton = z.object({
  action: z.string().regex(ONTOLOGY_ID),
  label: z.string().min(1).max(MAX_LABEL).nullable().optional(),
  primary: z.boolean().nullable().optional(),
  params: z.record(z.string().regex(PARAM_NAME), paramSource).nullable().optional(),
  ask: z.enum(["form", "run"]).nullable().optional(),
  blocked: z.enum(["disable", "hide"]).nullable().optional(),
  after: z.object({ read: z.array(z.string().regex(WIRE_NAME)).max(MAX_SETS) }).strict().nullable().optional(),
}).strict();
export type ActionButtonDef = z.infer<typeof actionButton>;
/** The most columns an objects table lists beside each object's key. */
export const MAX_TABLE_COLUMNS = 8;
/** The most properties a filter column offers. */
export const MAX_FILTERS = 6;
/** The aggregates a figure may take — the object door's own (`AggName` in `pramanyx/semantic/object_query.py`). */
export const FIGURE_AGGS = ["count", "count_distinct", "sum", "avg", "min", "max"] as const;
/** How a figure's value is written. */
export const FIGURE_FORMATS = ["number", "money"] as const;
/** The days a chart of objects per day may span (the `days` prop's literals, below). */
export const CHART_DAYS = [7, 14, 30, 60, 90] as const;
/** How many of a split's values a chart draws, most first; the rest are folded into Other (Arc AP-1). Six at most: a
 *  chart has six series colours, and a seventh value is never a generated hue — it folds into Other. */
export const CHART_TOPS = [3, 4, 5, 6] as const;
/** The measures a chart may split: a split stacks its bars, so what they measure must add up. */
export const SPLIT_AGGS = ["count", "sum"] as const;
/** How many groups a breakdown shows, most first; the rest are one Other row, so the column still adds to the whole. */
export const BREAKDOWN_TOPS = [5, 8, 10, 12] as const;
/** How a breakdown is shown: a table with share bars, or bars alone. */
export const BREAKDOWN_SHOWS = ["table", "bars"] as const;
/** The periods a dashboard may open on (v15): as written, the current or the last day, week, month or year — the
 *  PeriodPicker's choices less a custom range, which a reader chooses on the page. */
/** The columns a metrics ledger may leave out (2026-12-03): its trend, each comparison, its target, what is expected next and
 *  its readout. The metric and its figure always show. */
export const LEDGER_COLUMNS = ["trend", "previous", "year", "target", "expected", "readout"] as const;
export type LedgerColumn = (typeof LEDGER_COLUMNS)[number];
export const PERIOD_OPENS = ["standing", "current_day", "current_week", "current_month", "current_year",
  "previous_week", "previous_month", "previous_year"] as const;
export type PeriodOpens = (typeof PERIOD_OPENS)[number];
/** A breakdown's measures per group: one to three. */
export const MAX_BREAKDOWN_MEASURES = 3;

/** v20 — one filter an author fixes on a placed card. */
const filterValue = z.union([z.string().max(200), z.number(), z.boolean()]);
export const MAX_FIXED_FILTERS = 5;
const fixedFilter = z.object({
  table: z.string().min(1).max(200),
  column: z.string().regex(/^[A-Za-z_][A-Za-z0-9_]*$/).max(200),
  op: z.enum(["eq", "in", "between", "dates", "contains"]),
  value: filterValue.nullable().optional(),
  values: z.array(filterValue).max(200).nullable().optional(),
  low: z.union([z.string().max(40), z.number()]).nullable().optional(),
  high: z.union([z.string().max(40), z.number()]).nullable().optional(),
}).strict();

const size = z.enum(SIZES).nullable().optional();
/** An element's room on a section's grid: columns across and rows down (Arc AP-1). */
const w = z.number().int().min(1).max(GRID.columns).nullable().optional();
const h = z.number().int().min(1).max(MAX_ROWS).nullable().optional();
/** Where an element sits on its section's grid (v14, 2026-11-18, the user: "Allow free placement"): the column its left
 *  edge is in and the row its top is in, each from 1. An element without them flows into the first room that fits. */
const x = z.number().int().min(1).max(GRID.columns).nullable().optional();
const y = z.number().int().min(1).max(MAX_GRID_ROW).nullable().optional();
// Arc AP-4 — what the pieces the picker adds name: an entity or a set, a choice, a property
const entityRef = z.string().regex(ONTOLOGY_ID).nullable().optional();
const wireRef = z.string().regex(WIRE_NAME).nullable().optional();
const pathRef = z.string().regex(PROPERTY_PATH);
/** The rows a declared rule or segment admits, marked in one of the tones: never a formula of the
 *  dashboard's own — the segment is the ontology's, read through the door as `in_set`. */
const marked = z.object({
  segment: z.string().regex(ONTOLOGY_ID),
  tone: z.enum(TONES),
  label: z.string().min(1).max(MAX_LABEL).nullable().optional(),
}).strict().nullable().optional();

/** v17 — how a table draws a number column: a bar the length of its value, or a colour scale from its lowest to its
 *  highest. Colours are the series' and the tones', never a hex a person types. */
export const COLUMN_LOOKS = ["bar", "scale"] as const;
export type ColumnLook = (typeof COLUMN_LOOKS)[number];
export const MAX_COLUMN_LOOKS = 12;
const columnsLook = z.record(z.string().min(1).max(200), z.enum(COLUMN_LOOKS))
  .refine(r => Object.keys(r).length <= MAX_COLUMN_LOOKS, `At most ${MAX_COLUMN_LOOKS} columns may be drawn so.`)
  .nullable().optional();
/** v17 — a value's colour on every card of the dashboard: a field's value to one of the six series colours. */
import { MAX_COLOR_FIELDS, MAX_COLOR_VALUES, SERIES_SLOTS } from "@/lib/dashboards/seriesSlots";
export { MAX_COLOR_FIELDS, MAX_COLOR_VALUES, SERIES_SLOTS };
const valueColors = z.record(z.string().min(1).max(200),
  z.record(z.string().max(200), z.number().int().min(1).max(SERIES_SLOTS))
    .refine(r => Object.keys(r).length <= MAX_COLOR_VALUES, `At most ${MAX_COLOR_VALUES} values of one field keep a colour.`))
  .refine(r => Object.keys(r).length <= MAX_COLOR_FIELDS, `At most ${MAX_COLOR_FIELDS} fields keep colours.`)
  .nullable().optional();

// Only the local reference and initial filter travel with a native report.
const portableKey = z.string().regex(/^[a-z][a-z0-9_]{0,47}$/);
export const portableReport = z.object({
  kind: z.literal("portable"),
  connection: z.string().min(1).max(256),
  workspace: z.string().min(1).max(256),
  id: portableKey,
  revision: z.number().int().min(1).max(1_000_000),
  metric: portableKey,
  defaults: z.object({ start: z.iso.date(), end: z.iso.date(), as_of: z.iso.date() }).strict()
    .refine(d => d.start <= d.end && d.end <= d.as_of),
}).strict();
export type PortableReportConfig = z.infer<typeof portableReport>;

export const dashboardCatalog = defineCatalog(schema, {
  components: {
    Cockpit: {
      // v21 — whether the filters panel is put away: what a reader first sees, as the author left it
      props: z.object({ title: z.string().min(1).max(MAX_TITLE), colors: valueColors, filters_shut: z.boolean().nullable().optional() }),
      slots: ["default"],
      description: "The root. Holds one Tabs, or one or more Section. Its title names the dashboard; it is not drawn as a header.",
    },
    Tabs: {
      props: z.object({ value: z.string() }),
      slots: ["default"],
      description: "Holds Tab elements. Its value is always { \"$bindState\": \"/tab\" }.",
    },
    Tab: {
      props: z.object({
        name: z.string().regex(TAB_NAME),
        label: z.string().min(1).max(MAX_LABEL),
        hidden: z.boolean().nullable().optional(),
      }),
      slots: ["default"],
      description: "One tab. Holds Section elements. `name` is its identifier; `label` is what a reader sees. A hidden tab is the builder's alone.",
    },
    Section: {
      props: z.object({
        /** Said above what it holds. Arc AP-4: a section split into sections may go untitled; the rules hold the rest. */
        title: z.string().min(1).max(MAX_TITLE).nullable().optional(),
        columns: z.number().int().min(1).max(MAX_COLUMNS).nullable().optional(),
        /** On the grid: twelve columns and rows of one grade, each element placed by `w` and `h`. */
        grid: z.literal(GRID.columns).nullable().optional(),
        /** Arc AP-4 — split into sections of its own: in columns, in rows, or as tabs. */
        layout: z.enum(LAYOUTS).nullable().optional(),
        /** Arc AP-4 — its width in a section laid out in columns, in twelfths of that section. */
        w: z.number().int().min(1).max(GRID.columns).nullable().optional(),
      }),
      slots: ["default"],
      description: "A titled group of cards, notes and images. May be shown by a condition. On the grid (grid: 12), each element it holds says its w and h.",
    },
    Card: {
      props: z.object({
        card: z.string().regex(CARD_ID),
        tone: z.enum(TONES).nullable().optional(),
        // v16 — this placement's own look: a title in place of the card's, hidden or shown, a description under it, and
        // how its numbers are written. Display only: what the card measures, and its unit, stay the card's.
        title: z.string().min(1).max(MAX_TITLE).nullable().optional(),
        show_title: z.boolean().nullable().optional(),
        description: z.string().min(1).max(MAX_CARD_DESCRIPTION).nullable().optional(),
        number: z.object({
          decimals: z.union([z.literal(0), z.literal(1), z.literal(2)]).nullable().optional(),
          compact: z.boolean().nullable().optional(),
          negatives: z.enum(["minus", "parens"]).nullable().optional(),
        }).strict().nullable().optional(),
        columns_look: columnsLook,
        // v18 — this placement keeps its own rows whatever a reader clicks or ticks, and says so
        not_filtered: z.boolean().nullable().optional(),
        // v20 — filters the author sets on this placement, which no reader changes, and the dashboard's filters it does not follow
        fixed_filters: z.array(fixedFilter).max(MAX_FIXED_FILTERS).nullable().optional(),
        ignores_filters: z.array(z.string().min(1).max(80)).max(MAX_GLOBAL_FILTERS).nullable().optional(),
        // v21 — the dashboard's dataset this chart is built on: a change to the dataset's statement is kept on it too
        dataset: z.string().regex(DATASET_NAME).nullable().optional(),
        size, w, h, x, y,
      }),
      description: "One card from the card store, by its id. Never a figure, never SQL. May be shown by a condition. "
        + "May carry its own title, a description, and how its numbers are written.",
    },
    Note: {
      props: z.object({
        text: z.string().min(1).max(MAX_NOTE),
        size, w, h, x, y,
        // Stamped by the server when the note is kept; whatever a client sends here is replaced.
        author: z.string().max(120).optional(),
        written_at: z.string().max(40).optional(),
      }),
      description: "A person's own words, typed by them. Never written by a model, never measured, cited by nothing.",
    },
    Image: {
      props: z.object({
        object: z.string().regex(OBJECT_ID),
        caption: z.string().min(1).max(MAX_CAPTION),
        size, w, h, x, y,
      }),
      description: "An image a person uploaded, by its object id, with a caption. Never chosen by a model, never measured.",
    },
    ProcessBoard: {
      props: z.object({ process: z.string().regex(ONTOLOGY_ID), size, w, h, x, y }),
      description: "A declared process, by its id: each stage and how many objects reach it, each promise with how often it is broken and how many objects are open and already past it.",
    },
    ObjectTable: {
      props: z.object({
        entity: z.string().regex(ONTOLOGY_ID).nullable().optional(),
        /** Arc AP-2 — a named set in place of an entity, the set a figure shows in its stead, and the choices it makes. */
        set: z.string().regex(WIRE_NAME).nullable().optional(),
        set_from: z.string().regex(WIRE_NAME).nullable().optional(),
        chooses: z.string().regex(WIRE_NAME).nullable().optional(),
        ticks: z.string().regex(WIRE_NAME).nullable().optional(),
        segment: z.string().regex(ONTOLOGY_ID).nullable().optional(),
        columns: z.array(z.string().regex(PROPERTY_PATH)).max(MAX_TABLE_COLUMNS).nullable().optional(),
        sort: z.string().regex(PROPERTY_PATH).nullable().optional(),
        descending: z.boolean().nullable().optional(),
        marked,
        columns_look: columnsLook,
        size, w, h, x, y,
      }),
      description: "The objects of an entity, or of a segment of it, a page at a time: each object's key and the columns named, read through the object door.",
    },
    ObjectDetail: {
      props: z.object({ follows: z.string().regex(ELEMENT_KEY), size, w, h, x, y }),
      description: "The object chosen in the objects table it follows, by that table's element key: its properties, edits marked, and the declared actions it holds.",
    },
    ActionButton: {
      props: z.object({ action: z.string().regex(ONTOLOGY_ID) }),
      description: "A declared action, by its id, run on the object its detail shows — or proposed for approval when running it needs one.",
    },
    ObjectFilters: {
      props: z.object({
        entity: z.string().regex(ONTOLOGY_ID),
        properties: z.array(z.object({
          path: z.string().regex(PROPERTY_PATH),
          label: z.string().min(1).max(MAX_LABEL),
          /** The object a property is read through, when it is not the entity's own ("via Customer"). */
          via: z.string().max(MAX_LABEL).nullable().optional(),
        }).strict()).min(1).max(MAX_FILTERS),
        /** Its width in grades of 40 px (Arc AP-1); left out, `FILTER_DEFAULT_PX`. */
        w: z.number().int().min(FILTER_WIDTH.least).max(FILTER_WIDTH.most).nullable().optional(),
        /** Arc AP-2 — the named set its counts are taken within ("China 480" of the orders waiting, not of every order
         *  ever); left out, every object of its entity. A reader's ticks still narrow every set of its entity. */
        set: z.string().regex(WIRE_NAME).nullable().optional(),
      }),
      description: "The dashboard's filter column: each property's values with how many objects hold each. A reader's click narrows every piece over the same entity, for that reader only. The dashboard's first child, at most one.",
    },
    ObjectFigure: {
      props: z.object({
        entity: z.string().regex(ONTOLOGY_ID).nullable().optional(),
        /** Arc AP-2 — a named set in place of an entity, the set it is said beside, and the choice a click shows it in. */
        set: z.string().regex(WIRE_NAME).nullable().optional(),
        of: z.string().regex(WIRE_NAME).nullable().optional(),
        shows: z.string().regex(WIRE_NAME).nullable().optional(),
        label: z.string().min(1).max(MAX_LABEL),
        agg: z.enum(FIGURE_AGGS),
        path: z.string().regex(PROPERTY_PATH).nullable().optional(),
        format: z.enum(FIGURE_FORMATS).nullable().optional(),
        size, w, h, x, y,
      }),
      description: "One figure over an entity's objects — a count, or an aggregate of a property — read through the object door, narrowed by the reader's filters and said beside the whole.",
    },
    ObjectChart: {
      props: z.object({
        entity: z.string().regex(ONTOLOGY_ID).nullable().optional(),
        /** Arc AP-2 — a named set in place of an entity. */
        set: z.string().regex(WIRE_NAME).nullable().optional(),
        label: z.string().min(1).max(MAX_LABEL),
        time: z.string().regex(PROPERTY_PATH),
        days: z.union([z.literal(7), z.literal(14), z.literal(30), z.literal(60), z.literal(90)]).nullable().optional(),
        /** What a bar measures (Arc AP-1): left out, how many objects; else an aggregate of a property, as a figure's. */
        agg: z.enum(FIGURE_AGGS).nullable().optional(),
        path: z.string().regex(PROPERTY_PATH).nullable().optional(),
        format: z.enum(FIGURE_FORMATS).nullable().optional(),
        /** A property each bar is split by: its `top` most common values, the rest folded into Other. */
        split: z.string().regex(PROPERTY_PATH).nullable().optional(),
        top: z.union([z.literal(3), z.literal(4), z.literal(5), z.literal(6)]).nullable().optional(),
        size, w, h, x, y,
      }),
      description: "An entity's objects per day over its last days — the reader's filtered objects as bars, all of them as a line behind. A bar may measure a property's aggregate, and be split by a property's most common values.",
    },
    ObjectBreakdown: {
      props: z.object({
        entity: z.string().regex(ONTOLOGY_ID).nullable().optional(),
        /** a named set in place of an entity */
        set: z.string().regex(WIRE_NAME).nullable().optional(),
        label: z.string().min(1).max(MAX_LABEL),
        /** The property the objects are grouped by — their own, or reached through to-one links. */
        by: pathRef,
        /** One to three measures per group: how many objects, or an aggregate of a property, as a figure's. */
        measures: z.array(z.object({
          agg: z.enum(FIGURE_AGGS),
          path: z.string().regex(PROPERTY_PATH).nullable().optional(),
          label: z.string().min(1).max(MAX_LABEL).nullable().optional(),
          format: z.enum(FIGURE_FORMATS).nullable().optional(),
        }).strict()).min(1).max(MAX_BREAKDOWN_MEASURES),
        top: z.union([z.literal(5), z.literal(8), z.literal(10), z.literal(12)]).nullable().optional(),
        show: z.enum(BREAKDOWN_SHOWS).nullable().optional(),
        size, w, h, x, y,
      }),
      description: "An entity's objects grouped by one property, the largest groups first and the rest as one Other row, those with no value as their own row — so the groups always add up to the whole, said beneath. A click on a group narrows the dashboard as the filter column's does.",
    },
    // the metric-views plan's M2 — a governed metric grouped by any dimension its source reaches through the ontology's links
    MetricBreakdown: {
      props: z.object({
        /** the metric's name, as the Semantic Layer keeps it */
        metric: z.string().regex(/^[a-z][a-z0-9_]{0,79}$/),
        label: z.string().min(1).max(MAX_LABEL),
        /** The dimension it is grouped by — its source's own, or reached through to-one links (`order.status`). */
        by: pathRef.nullable().optional(),
        /** By time: the metric over its own date, one figure a period (audit 2026-12-08, R7a) — none, its groups alone. */
        grain: z.enum(["day", "week", "month", "quarter", "year"]).nullable().optional(),
        top: z.union([z.literal(5), z.literal(8), z.literal(10), z.literal(12)]).nullable().optional(),
        size, w, h, x, y,
      }),
      description: "A governed metric grouped by one dimension, by a period of its own date (grain: day, week, month, quarter or year), or both — its source's own or one a to-one link reaches — the largest groups first, how many more beneath, and the links it joined through. A metric written as one whole query cannot be grouped, and says so.",
    },
    ActionButtons: {
      props: z.object({ buttons: z.array(actionButton).min(1).max(MAX_BUTTONS), size, w, h, x, y }),
      description: "A row of buttons, each a declared action run on what a reader chose or ticked, on a set, or with what they fill in — the declaration's own criteria, risk and approval holding every run.",
    },
    // ── Arc AP-4 — the pieces the picker adds: each reads an entity or a set, as a table does ──
    ObjectList: {
      props: z.object({
        entity: entityRef, set: wireRef, set_from: wireRef, chooses: wireRef, ticks: wireRef,
        /** What each card is called by, big — its key when it names none; a number beside it; a mark — a category, as a
         *  chip — under it. */
        title: pathRef.nullable().optional(), figure: pathRef.nullable().optional(), mark: pathRef.nullable().optional(),
        sort: pathRef.nullable().optional(), descending: z.boolean().nullable().optional(),
        marked,
        size, w, h, x, y,
      }),
      description: "A queue of objects as cards: each called by a property, with a number and a mark beside it. A click chooses, a tick collects.",
    },
    ObjectMap: {
      props: z.object({
        entity: entityRef, set: wireRef, set_from: wireRef, chooses: wireRef,
        /** Where each object is: its latitude and longitude — its own, or one link away. */
        lat: pathRef, lng: pathRef, label: pathRef.nullable().optional(),
        size, w, h, x, y,
      }),
      description: "A set placed by its coordinates. A click on a place chooses it.",
    },
    ObjectTimeline: {
      props: z.object({
        entity: entityRef, set: wireRef, set_from: wireRef, chooses: wireRef,
        /** Each object a bar from one moment to the next — placed to shipped — called by a property, or its key. */
        start: pathRef, end: pathRef, label: pathRef.nullable().optional(),
        size, w, h, x, y,
      }),
      description: "Objects between two moments, each a bar on one line of days. A click chooses.",
    },
    ChooseOne: {
      props: z.object({
        entity: entityRef, set: wireRef,
        /** The choice it makes — what the pieces that follow it read — and what each object is called in the list. */
        chooses: z.string().regex(WIRE_NAME), label: pathRef,
        size, w, h, x, y,
      }),
      description: "One object picked from a set by its name: the object the pieces that follow the choice read.",
    },
    ObjectSearch: {
      props: z.object({
        entity: z.string().regex(ONTOLOGY_ID),
        /** The property a reader's words are looked for in, and what the box is called. */
        path: pathRef, label: z.string().min(1).max(MAX_LABEL),
        size, w, h, x, y,
      }),
      description: "Words a reader types, narrowing every set of an entity to the objects whose property holds them — for that reader only.",
    },
    // Arc AP-4 — what opens beside the page: a drawer beside it, a form in front of it
    Drawer: {
      props: z.object({
        title: z.string().min(1).max(MAX_TITLE),
        /** The choice it opens on: a click that chooses opens it beside the page; closing it lets go of the choice. */
        opens_on: z.string().regex(WIRE_NAME),
      }),
      slots: ["default"],
      description: "Pieces opened beside the page when a reader chooses an object, and closed by letting go of it. The dashboard's own.",
    },
    // PENDING 54 — a question a person keeps: the agent answers it on its rhythm, and the dashboard shows the answers kept.
    Question: {
      props: z.object({
        /** The automation that asks it — its words, its rhythm and its session live there (`pramanyx/dashboards/questions.py`). */
        automation: z.string().regex(/^[A-Za-z0-9-]{8,64}$/),
        /** The Data Canvas answer it was kept from, when it was: its first answer. */
        first: z.string().regex(/^[A-Za-z0-9]{6,64}$/).optional(),
        size, w, h, x, y,
      }),
      description: "A question the agent answers on its rhythm, and every answer it gave. A person keeps one; reading it asks nothing.",
    },
    // A dashboard made from a file and a sentence (pramanyx/sheets/dashboard_draft.py): written by code, never by a model.
    QueryFilters: {
      props: z.object({
        /** The table the dashboard's query cards read: a reader's click narrows every card that reads it. */
        table: z.string().min(1).max(128),
        columns: z.array(z.object({
          column: z.string().min(1).max(128),
          label: z.string().min(1).max(MAX_LABEL),
          /** A date column, narrowed by its month. */
          grain: z.literal("month").nullable().optional(),
        }).strict()).min(1).max(MAX_FILTERS),
        w: z.number().int().min(FILTER_WIDTH.least).max(FILTER_WIDTH.most).nullable().optional(),
      }),
      description: "The dashboard's filter column over a table: each column's values with how many rows hold each. A click narrows every query card that reads the table.",
    },
    ScenarioInputs: {
      props: z.object({
        /** The dashboard's values, each a number a reader moves on a slider. */
        values: z.array(z.string().regex(WIRE_NAME)).min(1).max(6),
        /** Named settings of those values. "As it is" is always there, from each value's start. */
        presets: z.array(z.object({
          label: z.string().min(1).max(MAX_LABEL),
          values: z.record(z.string(), z.number().finite()),
        }).strict()).max(6).nullable().optional(),
        /** How many scenarios a reader may save of their own, in their browser, to compare (2026-12-03); none, 0. */
        saves: z.number().int().min(0).max(4).nullable().optional(),
        size, w, h, x, y,
      }),
      description: "The sliders of a what-if: what the reader changes, and what each is in the file. It is a scenario, and says so.",
    },
    AddRow: {
      props: z.object({
        /** The sheet the row goes in. What a reader may do to it is the sheet's own sharing. */
        sheet: z.string().min(1).max(64),
        size, w, h, x, y,
      }),
      description: "Add a row to the sheet the dashboard's cards read, and every card reads it straight away.",
    },
    // v15 (the user, 2026-11-18: "Lets have date/range picker this way.. so that we can remove period bar"): the period
    // every card is cut to, placed on the dashboard as a piece of its own rather than held in a bar above it.
    Period: {
      props: z.object({
        /** What it is called on the dashboard; left out, "Period". */
        label: z.string().min(1).max(MAX_LABEL).nullable().optional(),
        /** The period the dashboard opens on; left out, last month. A reader chooses another, a custom range too. */
        opens_on: z.enum(PERIOD_OPENS).nullable().optional(),
        size, w, h, x, y,
      }),
      description: "The dashboard's period, on the dashboard: every card is cut to it by its own date, and a reader chooses another. One per dashboard.",
    },
    GlobalFilters: {
      props: z.object({
        /** v20 — what a reader chooses waits for Apply, so several choices run the cards once. */
        apply_button: z.boolean().nullable().optional(),
      }),
      description: "The dashboard's global filters, drawn beside its pages: each filter cuts every card it can reach.",
    },
    GlobalFilter: {
      props: z.object({
        /** What it is called; shown unless `show_title` is false. */
        title: z.string().max(MAX_LABEL).nullable().optional(),
        show_title: z.boolean().nullable().optional(),
        /** A line under its title; none, none is drawn. */
        description: z.string().max(MAX_FILTER_DESCRIPTION).nullable().optional(),
        kind: z.enum(GLOBAL_FILTER_KINDS),
        /** The table and column it filters; until they are chosen a reader is not shown it. */
        table: z.string().min(1).max(200).nullable().optional(),
        column: z.string().regex(/^[A-Za-z_][A-Za-z0-9_]*$/).max(200).nullable().optional(),
        /** A single value offers All unless this is false. */
        allow_all: z.boolean().nullable().optional(),
        /** v20 — offers only what the other filters leave, unless this is false. */
        linked: z.boolean().nullable().optional(),
        /** v20 — what it holds when the dashboard first opens. */
        opens_with: z.object({
          values: z.array(filterValue).max(200).nullable().optional(),
          value: filterValue.nullable().optional(),
          low: z.union([z.string().max(40), z.number()]).nullable().optional(),
          high: z.union([z.string().max(40), z.number()]).nullable().optional(),
          words: z.string().max(200).nullable().optional(),
          preset: z.enum(DATE_PRESETS).nullable().optional(),
        }).strict().nullable().optional(),
        /** v20 — how text entry matches. */
        match: z.enum(["contains", "exact", "starts_with"]).nullable().optional(),
        case_sensitive: z.boolean().nullable().optional(),
        /** v20 — the page it holds to, by the page's element; none, every page. */
        page: z.string().min(1).max(80).nullable().optional(),
        /** v20 — the dashboard value a query reads as {{name}} that takes what this filter holds. */
        parameter: z.string().regex(WIRE_NAME).nullable().optional(),
        /** v20 — how multiple values are offered: a list, or a dropdown that takes one line (the user, 2026-11-19). */
        show: z.enum(MULTI_SHOWS).nullable().optional(),
        /** Placed on the canvas as a box of its own (the user, 2026-11-19, of a peer product's editor): its room and place. */
        size, w, h, x, y,
      }),
      description: "One global filter: multiple values, a single value, a date, a date range, text or a range of numbers, on one column. In the filters column, or placed on the canvas in a section.",
    },
    // Arc CA, one canvas (the user, 2026-12-02: "Yes, one canvas") — a custom app (a page a model wrote, with what a
    // person changed of it by hand) placed on the canvas as a piece: moved and sized as any piece is, read as its owner's
    CustomApp: {
      props: z.object({
        /** the custom app's id, as the Apps area keeps it */
        app: z.string().regex(/^[a-z0-9][a-z0-9-]{0,47}$/),
        label: z.string().min(1).max(MAX_LABEL),
        size, w, h, x, y,
      }),
      description: "A custom app — a whole page a model wrote and tested, with what a person changed of it by hand — placed on the canvas, its newest kept version drawn in its own frame. Its parts are changed in the app's own Edit.",
    },
    // Arc CA, queries and events — one of the canvas's named queries, drawn as the one chart editor sets it up (a table,
    // a figure, a bar, a line, an area, a scatter), and what a click on it does
    QueryView: {
      props: z.object({
        /** the canvas's query it draws, by name */
        query: z.string().regex(WIRE_NAME),
        label: z.string().min(1).max(MAX_LABEL),
        /** the one chart editor's setup over the query's rows, and its chart settings */
        shown: z.object({ as: z.enum(["table", "figure", "bar", "line", "area", "scatter"]) }).passthrough(),
        viz: z.record(z.string(), z.unknown()).nullable().optional(),
        /** its event: what a click on one of its marks or rows does */
        on_click: z.union([
          z.object({ do: z.literal("filter") }).strict(),
          z.object({ do: z.literal("value"), value: z.string().regex(WIRE_NAME) }).strict(),
          z.object({ do: z.literal("page"), page: z.string().min(1).max(64) }).strict(),
          // each value, by name, set to the column of what was clicked it names
          z.object({ do: z.literal("values"), set: z.record(z.string().regex(WIRE_NAME), z.string().min(1).max(128))
            .refine(m => Object.keys(m).length >= 1 && Object.keys(m).length <= MAX_CLICK_VALUES,
              `sets one value or more, at most ${MAX_CLICK_VALUES}`) }).strict(),
        ]).nullable().optional(),
        size, w, h, x, y,
      }),
      description: "One of the canvas's named queries, drawn as a table, a figure or a chart set up in the one chart editor; a click on it may cut the canvas by what was clicked, set a value, or open a page filtered to it.",
    },
    // 2026-12-03, Pricing What-if on a canvas: "save up to four scenarios and compare them in a table with signals"
    ScenarioCompare: {
      props: z.object({
        /** What it is called on the canvas. */
        label: z.string().min(1).max(MAX_LABEL),
        /** The view whose rows each saved scenario is worked out on — its formulas, its conditions, added up as it says. */
        view: z.string().min(1).max(64),
        /** The sliders whose values each scenario row says. */
        inputs: z.array(z.string().regex(WIRE_NAME)).max(6).nullable().optional(),
        /** Each column compared, added up over the view's rows, beside the one it is read against. */
        compare: z.array(z.object({
          column: z.string().min(1).max(128),
          against: z.string().min(1).max(128).nullable().optional(),
          label: z.string().min(1).max(MAX_LABEL),
          format: z.enum(["money", "number", "percent"]).nullable().optional(),
        }).strict()).min(1).max(6),
        /** Its signals, as a table's: a scenario Better, Worse or Mixed by rules over its changes. */
        viz: z.record(z.string(), z.unknown()).nullable().optional(),
        size, w, h, x, y,
      }),
      description: "Each scenario a reader saved, worked out on a view's rows and compared: its values, each compared figure and its change.",
    },
    // 2026-12-03, the Metrics page rebuilt as an app by hand ("a structure similar to what we had"): its ledger as a module —
    // one row per approved metric, its figure for a period, its trend, against the period before and a year earlier, what is
    // expected next and its readout; a metric's name opens it in its own row
    MetricsLedger: {
      props: z.object({
        /** What it is called on the canvas. */
        label: z.string().min(1).max(MAX_LABEL),
        /** The governed metrics it lists, by their names; left out, every approved metric of the connection. */
        metrics: z.array(z.string().regex(/^[a-z][a-z0-9_]{0,79}$/)).min(1).max(60).nullable().optional(),
        /** The period its own picker opens on; left out, the last whole month. */
        opens_on: z.enum(PERIOD_OPENS).nullable().optional(),
        /** Or its period read from two of the canvas's days: the first day, and the day after the last. */
        from: z.string().regex(WIRE_NAME).nullable().optional(),
        up_to: z.string().regex(WIRE_NAME).nullable().optional(),
        /** Metrics held at the top, in this order, whatever it is sorted by. */
        pinned: z.array(z.string().regex(/^[a-z][a-z0-9_]{0,79}$/)).max(20).nullable().optional(),
        /** The columns it leaves out; left out, every one it can fill. */
        hidden: z.array(z.enum(LEDGER_COLUMNS)).max(LEDGER_COLUMNS.length).nullable().optional(),
        /** Its rows under the areas of the map they read on, each folding away. */
        grouped: z.boolean().nullable().optional(),
        /** How it opens: a row each, or a tile each; a reader switches. */
        view: z.enum(["ledger", "tiles"]).nullable().optional(),
        /** What an open row offers beyond how it reads: the groups that drove its move, and a monitor set on it. */
        drivers: z.boolean().nullable().optional(),
        watch: z.boolean().nullable().optional(),
        /** Who owns each metric and who approved it, said under its name. */
        trust: z.boolean().nullable().optional(),
        /** A metric chosen sets one of the canvas's words to its name, so the modules reading that word follow it. */
        on_click: z.object({ value: z.string().regex(WIRE_NAME) }).strict().nullable().optional(),
        size, w, h, x, y,
      }),
      description: "The governed metrics measured for a period, a row each: the figure, its trend, against the period before and a year earlier, what is expected next and what it means; a metric opens in its own row.",
    },
    ReportView: {
      props: z.object({ label: z.string().min(1).max(MAX_LABEL),
        report: z.union([reportConfig, portableReport]).optional(), size, w, h, x, y }).strict(),
      description: "A story, set of key figures, chart or table. Data is read with the viewer’s permissions.",
    },
  },
  actions: {},
});

/** Arc OC-4 — the pieces bound to the ontology. A person places them by hand; a model may arrange one and is never
 *  told how to write one (`grammar.ts` teaches `WRITTEN`). */
export type PieceName = "ProcessBoard" | "ObjectTable" | "ObjectDetail" | "ActionButton" | "ObjectFilters" | "ObjectFigure"
  | "ObjectChart" | "ObjectBreakdown" | "MetricBreakdown" | "CustomApp" | "QueryView" | "ActionButtons" | "ObjectList" | "ObjectMap" | "ObjectTimeline"
  | "ChooseOne" | "ObjectSearch" | "Drawer" | "Question" | "QueryFilters" | "ScenarioInputs" | "ScenarioCompare" | "AddRow" | "Period" | "GlobalFilters"
  | "GlobalFilter" | "MetricsLedger" | "ReportView";
export const PIECE_NAMES: readonly PieceName[] = [
  "ProcessBoard", "ObjectTable", "ObjectDetail", "ActionButton", "ObjectFilters", "ObjectFigure", "ObjectChart",
  "ObjectBreakdown", "MetricBreakdown", "ActionButtons", "ObjectList", "ObjectMap", "ObjectTimeline", "ChooseOne", "ObjectSearch",
  "Drawer", "Question", "QueryFilters", "ScenarioInputs", "AddRow", "Period", "GlobalFilters", "GlobalFilter", "CustomApp", "QueryView",
  "ScenarioCompare", "MetricsLedger", "ReportView",
];
/** Arc AP-4 — what the picker adds — its pieces and the drawer — each placed by hand and held to the structure's flag on
 *  the server. */
export const AP4_PIECES: readonly PieceName[] = ["ObjectList", "ObjectMap", "ObjectTimeline", "ChooseOne", "ObjectSearch", "Drawer"];
/** The pieces that read an entity or a named set (Arc AP-2, AP-4). */
export const SET_READERS: readonly PieceName[] = ["ObjectTable", "ObjectFigure", "ObjectChart", "ObjectBreakdown", "ObjectList",
  "ObjectMap", "ObjectTimeline", "ChooseOne"];
/** The pieces a reader's click chooses an object in, and the ones whose ticks collect objects. */
export const CHOOSERS: readonly PieceName[] = ["ObjectTable", "ObjectList", "ObjectMap", "ObjectTimeline", "ChooseOne"];
export const TICKERS: readonly PieceName[] = ["ObjectTable", "ObjectList"];
/** The pieces a figure's click may switch to the set it shows. */
export const SWITCHED: readonly PieceName[] = ["ObjectTable", "ObjectList", "ObjectMap", "ObjectTimeline"];

export type WrittenName = "Cockpit" | "Tabs" | "Tab" | "Section" | "Card" | "Note" | "Image";
/** The components a writer of a dashboard is told about — every one but the ontology's pieces. */
export const WRITTEN: readonly WrittenName[] = ["Cockpit", "Tabs", "Tab", "Section", "Card", "Note", "Image"];

export type ComponentName = WrittenName | PieceName;
export const COMPONENT_NAMES: readonly ComponentName[] = [...WRITTEN, ...PIECE_NAMES];

/** The components a section holds — each sized, each in its place. */
export const PLACED: readonly ComponentName[] = [
  "Card", "Note", "Image", "ProcessBoard", "ObjectTable", "ObjectDetail", "ObjectFigure", "ObjectChart", "ObjectBreakdown",
  "MetricBreakdown", "ActionButtons", "ObjectList", "ObjectMap", "ObjectTimeline", "ChooseOne", "ObjectSearch", "Question", "ScenarioInputs", "ScenarioCompare",
  "AddRow", "Period", "CustomApp", "QueryView", "MetricsLedger", "ReportView",
];
/** The two that are a person's own: a model arranges them and never makes one. */
export const STATIC: readonly ComponentName[] = ["Note", "Image"];

/** What each component may hold. A dashboard's shape is fixed so that a reader can predict it. */
export const MAY_HOLD: Record<ComponentName, readonly ComponentName[]> = {
  Cockpit: ["Tabs", "Section", "ObjectFilters", "QueryFilters", "GlobalFilters", "Drawer"],
  Tabs: ["Tab"],
  Tab: ["Section"],
  // Arc AP-4 — or sections of its own, when it is laid out (the rules hold a section to one or the other)
  // and a global filter placed on the canvas as a box of its own (2026-11-19), as well as in the filters column
  Section: [...PLACED, "GlobalFilter", "Section"],
  Card: [],
  Note: [],
  Image: [],
  ProcessBoard: [],
  ObjectTable: [],
  ObjectDetail: ["ActionButton"],
  ActionButton: [],
  ObjectFilters: [],
  ObjectFigure: [],
  ObjectChart: [],
  ObjectBreakdown: [],
  MetricBreakdown: [],
  CustomApp: [],
  QueryView: [],
  ActionButtons: [],
  ObjectList: [],
  ObjectMap: [],
  ObjectTimeline: [],
  ChooseOne: [],
  ObjectSearch: [],
  Question: [],
  QueryFilters: [],
  GlobalFilters: ["GlobalFilter"],
  GlobalFilter: [],
  ScenarioInputs: [],
  ScenarioCompare: [],
  MetricsLedger: [], ReportView: [],
  AddRow: [],
  Period: [],
  // the pieces a section holds, stacked one under another beside the page
  Drawer: PLACED,
};

/** The components a condition may show or hide. A tab is never conditional. */
export const MAY_BE_CONDITIONAL: readonly ComponentName[] = ["Section", "Card", "Note", "Image"];

/** The props a reader sees as text that a MODEL may have written. The server holds these to the
 *  numerals law. A note's text and an image's caption are a person's own words and are not here:
 *  a figure in a note is the person's, and it grounds nothing. */
export const READER_TEXT: Partial<Record<ComponentName, readonly string[]>> = {
  Cockpit: ["title"],
  Tab: ["label"],
  Section: ["title"],
  Card: ["title", "description"],
  GlobalFilter: ["title", "description"],
};

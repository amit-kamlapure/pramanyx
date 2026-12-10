/**
 * What the writer of a dashboard is told (Arc CT, CT-5).
 *
 * The library can write this itself: `catalog.prompt()`. Measured in CT-1, that text is 15,783
 * characters for five components, and most of it teaches what this arc refuses — actions,
 * `watch`, `repeat`, expressions in props. A model told how to do a thing will try it.
 *
 * So the grammar is written here, from the SAME constants the rules read. A component, a tone,
 * a status or a limit that changes in the catalog changes in this text with it, and the
 * example below is checked by the rules in a test: a grammar that taught a spec the rules
 * refuse would cost a model call every time it was followed.
 *
 * The server reads it through the validator bundle; it keeps no copy.
 */
import {
  BREAKDOWN_SHOWS, BREAKDOWN_TOPS, CHART_DAYS, CHART_TOPS, FIGURE_AGGS, FIGURE_FORMATS, GLOBAL_FILTER_KINDS, MAX_BREAKDOWN_MEASURES,
  MAX_TABLE_COLUMNS, MULTI_SHOWS, SPLIT_AGGS,
  GRID, LAYOUTS, MAX_DEPTH,
  MAX_CAPTION, MAX_COLUMNS, MAX_LABEL, MAX_NOTE, MAX_TITLE, MAY_BE_CONDITIONAL, MAY_HOLD, SIZES, SPAN,
  STATIC, TONES, WRITTEN, type WrittenName, MAX_QUERIES, QUERY_OPS, ON_CLICK,
} from "@/lib/dashboards/catalog";
import { CARD_STATUSES, RANGE_STATUSES, RANGE_STATUS_PATH, TAB_PATH } from "@/lib/dashboards/hostState";
import { MAX_PATCHES } from "@/lib/dashboards/patch";
import { MAX_CARDS, MAX_ELEMENTS, MAX_TABS } from "@/lib/dashboards/rules";

/** A small dashboard the rules accept. Its card ids are the names a draft gives its new cards. */
export const GRAMMAR_EXAMPLE = {
  root: "cockpit",
  state: { tab: "overview" },
  elements: {
    cockpit: { type: "Cockpit", props: { title: "Returns" }, children: ["tabs"] },
    tabs: { type: "Tabs", props: { value: { $bindState: TAB_PATH } }, children: ["tab-overview", "tab-detail"] },
    "tab-overview": { type: "Tab", props: { name: "overview", label: "Overview" }, children: ["sec-alerts", "sec-headline"] },
    "sec-alerts": {
      type: "Section", props: { title: "Needs a look", columns: 1 }, children: ["alert-rate"],
      visible: { $state: "/cards/return-rate/status", eq: "over" },
    },
    "alert-rate": { type: "Card", props: { card: "return-rate", tone: "bad" }, children: [] },
    "sec-headline": { type: "Section", props: { title: "Headline", columns: 2 }, children: ["card-rate", "card-revenue"] },
    "card-rate": { type: "Card", props: { card: "return-rate" }, children: [] },
    "card-revenue": {
      type: "Card", props: { card: "net-revenue" }, children: [],
      visible: { $state: RANGE_STATUS_PATH, neq: "to_date" },
    },
    "tab-detail": { type: "Tab", props: { name: "detail", label: "Detail" }, children: ["sec-detail"] },
    "sec-detail": { type: "Section", props: { title: "By category" }, children: ["card-by-category"] },
    "card-by-category": { type: "Card", props: { card: "returns-by-category" }, children: [] },
  },
} as const;

const HOLDS: Record<WrittenName, string> = {
  Cockpit: "the root, one in a spec",
  Tabs: "the row of tabs",
  Tab: "one tab",
  Section: "a titled group of cards, notes and images",
  Card: "one card, by its id",
  Note: "a person's own words, which they typed",
  Image: "an image a person uploaded, by its object id",
};

const SIZE = `size (optional, one of: ${SIZES.join(", ")}; small when left out)`;

const PROPS: Record<WrittenName, string> = {
  Cockpit: `title (text, up to ${MAX_TITLE} characters)`,
  Tabs: `value, always {"$bindState": "${TAB_PATH}"}`,
  Tab: `name (an identifier: lower-case letters, digits, "-" and "_", beginning with a letter), `
    + `label (text, up to ${MAX_LABEL} characters)`,
  Section: `title (text, up to ${MAX_TITLE} characters), columns (1 to ${MAX_COLUMNS}, optional)`,
  Card: `card (a card id), tone (optional, one of: ${TONES.join(", ")}), ${SIZE}`,
  Note: `text (the person's words, up to ${MAX_NOTE} characters), ${SIZE}; author and written_at are the server's`,
  Image: `object (an uploaded object's id), caption (text, up to ${MAX_CAPTION} characters), ${SIZE}`,
};

/** A section's props told while dashboards are built in place (Arc AP-1): the grid besides the columns. */
const GRID_SECTION = `, grid (optional: ${GRID.columns})`;
/** A section's props told while a dashboard may be split into sections (Arc AP-4). */
const LAYOUT_SECTION = `, layout (optional, one of: ${LAYOUTS.join(", ")} — the section then holds sections, and may go untitled), `
  + `w (1 to ${GRID.columns}, said by a section that sits in one laid out in columns)`;

function component(name: WrittenName, grid: boolean, structure: boolean): string {
  // The ontology's pieces are placed by a person and never taught here (Arc OC-4), so what a component may hold is
  // told as far as the writer may write it — a section holding sections only while the structure is told (Arc AP-4).
  const may = MAY_HOLD[name].filter(c => (WRITTEN as readonly string[]).includes(c) && (structure || !(name === "Section" && c === "Section")));
  const holds = name === "Cockpit"
    ? "Holds ONE Tabs, or one or more Section, never both."
    : name === "Section" && structure
      ? `Holds ${may.filter(c => c !== "Section").join(", ")}; or, laid out, Section — at most ${MAX_DEPTH} deep. It may hold nothing yet.`
      : may.length ? `Holds ${may.join(", ")}, at least one.` : "Holds nothing.";
  const props = name === "Section" ? PROPS[name] + (grid ? GRID_SECTION : "") + (structure ? LAYOUT_SECTION : "") : PROPS[name];
  return `- ${name}: ${HOLDS[name]}. props: ${props}. ${holds}`;
}

/** The grammar. `grid` tells the writer of a dashboard about a section's grid (Arc AP-1), and `structure` about sections
 *  split into sections (Arc AP-4); the server asks for both (`pramanyx/dashboards/validate.py`). Without them the text is as
 *  it was before Arc AP. */
/** The pieces a composer may place (Arc CA, CP-2, 2026-12-02 — the user chose apps composed from the platform's own components,
 *  each editable in the builder): what each reads and shows, its props, from the same constants the rules read. */
const PIECES = [
  "- ObjectFigure: one figure over an entity's objects, narrowed by the reader's filters. props: entity (an entity id), label "
    + `(text), agg (one of: ${FIGURE_AGGS.join(", ")}), path (the property it aggregates; left out for a count), format (optional, `
    + `one of: ${FIGURE_FORMATS.join(", ")}), and size or w/h.`,
  "- MetricBreakdown: a GOVERNED metric, grouped by one dimension or, with no by, as one figure. props: metric (its name), label, "
    + `by (optional: a property path of its source, or through to-one links, e.g. "order_item_to_product.category"), grain (optional: `
    + `day, week, month, quarter or year — the metric over its own date, one figure a period, a governed trend), top (optional, `
    + `one of: ${BREAKDOWN_TOPS.join(", ")}), and size or w/h. Prefer it whenever a governed metric measures what is asked.`,
  "- ObjectBreakdown: an entity's objects grouped by one property, largest first, the rest as Other; a click on a group filters "
    + `the dashboard. props: entity, label, by (a property path), measures (1 to ${MAX_BREAKDOWN_MEASURES} of {agg, path?, label?, `
    + `format?}), top (optional, one of: ${BREAKDOWN_TOPS.join(", ")}), show (optional, one of: ${BREAKDOWN_SHOWS.join(", ")}), and size or w/h.`,
  "- ObjectChart: an entity's objects per day over its last days, as bars, all of them as a line behind. props: entity, label, "
    + `time (its timestamp property), days (optional, one of: ${CHART_DAYS.join(", ")}), agg (optional; one of: ${FIGURE_AGGS.join(", ")}) `
    + `and path, format, split (optional: a property each bar is split by; only with agg ${SPLIT_AGGS.join(" or ")}), top (optional, `
    + `one of: ${CHART_TOPS.join(", ")}), and size or w/h.`,
  "- ObjectTable: an entity's objects (or a segment's) a page at a time: each object's key and the columns named. props: entity, "
    + `segment (optional), columns (up to ${MAX_TABLE_COLUMNS} property paths), sort (optional path), descending (optional), and size or w/h.`,
  `- GlobalFilter: a filter every card and piece over its table follows. props: title, kind (one of: ${GLOBAL_FILTER_KINDS.join(", ")}), `
    + `table and column (the table and column it filters, as the catalog names them), show (optional for multi, one of: `
    + `${MULTI_SHOWS.join(", ")}), and size or w/h. Placed in a section like a piece, or held by the root's GlobalFilters.`,
];

/** Arc CA, the model composes (the user, 2026-12-02: "Model composes") — named queries, views of them and what a click on
 *  one does; and a custom app placed as a piece. From the same constants the rules read. */
const QUERIES = [
  `Queries. A dashboard may hold up to ${MAX_QUERIES} named queries beside its elements: "queries": {<name>: {"label", "op", "args"}}. `
    + "A name is lower-case letters, digits, \"-\" and \"_\", beginning with a letter.",
  `- op ${QUERY_OPS[0]}: a GOVERNED metric. args: metric (its name, as the catalog lists it), by (optional: a list of one property path `
    + `of its source or through to-one links, e.g. ["order_item_to_product.category"]), grain (optional: day, week, month, quarter, year — the `
    + `rows then carry a "period" column), start and end (optional ISO days; end not included), limit (optional). Prefer it whenever a governed metric measures what is asked.`,
  `- op ${QUERY_OPS[1]}: an entity's objects measured. args: object_type (an entity, as the catalog names it), measures (a list of `
    + `{"name", "agg": one of ${FIGURE_AGGS.join(", ")}, "path" (left out for a count)}), by (optional list of property paths), time and `
    + `grain (optional: a timestamp property, and day, week or month), filters (optional: [{"path", "op", "value"}]), order_by, descending, limit (optional).`,
  `- op ${QUERY_OPS[2]}: a funnel — journeys through ordered steps, counted over every row. args: object_type, journey (the property `
    + `whose value is one journey: a session, a customer), step (the property whose values are the steps), steps (2 to 8 of its values, `
    + `in order), start and end (ISO days) or in_last (days up to today), by (optional: one property to split by) or grain (day, week or month: by `
    + `the period entered), within_hours (optional). Rows: step_index, step, journeys, of_entered, of_previous, entered, lost_from_previous, final `
    + `(true on the last step's row); split, the split's value first and share_of_step, vs_all (against the whole funnel), standing. Every funnel is one; never assemble one from an object query.`,
  `- op ${QUERY_OPS[3]}: a cohort table — each key's objects in the cohort of their FIRST period, followed after it. args: object_type, `
    + `key (whose objects are followed: a customer's id), time, grain (month by default), cohorts and periods (how many; at most 480 cells), `
    + `measures (optional: counts and sums only), filters. Rows: cohort, period_index, period, cohort_members, members, share, each measure `
    + `and its _per_member and _per_member_to_date, young (a period not yet reached: no value). Every retention table is one.`,
  `- op ${QUERY_OPS[4]}: the objects themselves, each a row. args: entity, columns (property paths), filters (a value read `
    + `with value_from may be moved offset_days), order_by, descending, limit. Rows: the key first, then each column.`,
  "A query's rows carry one column per thing it groups by — named by the LAST part of its path (\"category\" for "
    + "\"order_item_to_product.category\") — a \"period\" column when it has a grain, and one per measure: a metric's named by the "
    + "metric, an object query's by each measure's name. Every query is run when the draft is checked; a column a view names "
    + "that the query does not return is refused, with the columns it does return.",
  "- QueryView: one named query drawn. props: query (its name), label (text), shown, on_click (optional), and size or w/h. "
    + "shown is {\"as\": one of table, figure, bar, line, area, scatter, \"x\": the column along the bottom, \"series\": "
    + "[{\"column\": a number column, \"agg\": \"sum\"}], \"split\": a column that colours it (optional, \"\" for none), "
    + "\"summed\": false}. A table needs only {\"as\": \"table\"}; a figure is its first row's first series.",
  `- on_click: what a click on a view's bar, point or row does: {"do": "${ON_CLICK[0]}"} cuts the whole dashboard — every view, `
    + "card and custom app — by what was clicked, when the view's x is the column its query is grouped by; "
    + `{"do": "${ON_CLICK[1]}", "value": <a value the dashboard holds>}; {"do": "${ON_CLICK[3]}", "set": {<a value>: <a column of the query>, …}} `
    + "sets each value to that column of the cell or row clicked (a cohort heatmap's cohort and period, read by a cohort query listing "
    + `who is in that cell); {"do": "${ON_CLICK[2]}", "page": <a Tab's element key>} `
    + "opens that page cut by it. Give the view a reader picks from a filter click; leave the rest without one.",
  "- CustomApp: a custom app the person has (\"custom_apps\" lists them), placed as a piece in its own frame; the dashboard's "
    + "filters reach its queries. props: app (its id), label (its title), and size or w/h. Place one only when the person names "
    + "it or what it does.",
];

export function grammar({ grid = false, structure = false, pieces = false, queries = false }:
  { grid?: boolean; structure?: boolean; pieces?: boolean; queries?: boolean } = {}): string {
  return [
    "A dashboard is one JSON object: {\"root\": <element key>, \"state\": {\"tab\": <tab name>}, \"elements\": {<key>: <element>}}.",
    "An element is {\"type\", \"props\", \"children\"} and, where allowed, \"visible\". \"children\" is a list of element keys, "
      + "and [] when the element holds none. An element carries nothing else, and a prop is written, never computed.",
    "",
    "The components:",
    ...WRITTEN.map(name => component(name, grid, structure)),
    "",
    ...(pieces ? [
      "",
      "Pieces. A Section also holds these, each read through the object door as the reader may see it, and each a person can "
        + "move, resize, re-set or take off in the builder afterwards. Every entity, path, metric, table and column must be one "
        + "the catalog names.",
      ...PIECES,
      "A piece holds nothing (children []). Compose the dashboard from pieces: figures across the top, breakdowns and charts "
        + "beneath, a table of the objects at the bottom, filters where a reader narrows it.",
    ] : []),
    ...(queries ? ["", ...QUERIES,
      "A view and a custom app hold nothing (children []). Compose a dashboard of views where no card fits: figures across "
        + "the top, the view a reader picks from beside them with a filter click, the rest beneath. On a grid, a figure takes "
        + "h 3 or more, a chart or a table h 8 or more, a custom app h 20 or more — a smaller box cuts what it draws."] : []),
    "",
    "Every element but the root is held by exactly one other. \"state\" may seed \"tab\" with the name of the tab to open on, "
      + "and nothing else; it is left out when the dashboard has no tabs.",
    "",
    `Conditions. Only these may carry "visible": ${MAY_BE_CONDITIONAL.join(", ")}. A condition compares a status the host publishes, `
      + "with \"eq\" or \"neq\":",
    `  {"$state": "/cards/<card id>/status", "eq": "over"}   one of: ${CARD_STATUSES.join(", ")}`,
    `  {"$state": "${RANGE_STATUS_PATH}", "neq": "final"}   one of: ${RANGE_STATUSES.join(", ")}`,
    "Add \"not\": true to turn one round. A list of conditions means all of them; {\"$or\": [...]} means any of them. "
      + "A condition reads nothing else: no figure, no tab.",
    "A card is \"over\" when its figure has crossed the limit the card carries, and \"unmeasured\" when it carries no limit. "
      + "The range is \"standing\" when the reader chose none.",
    "",
    "Text. A title or a label names a thing. It never states a figure: no amount, no percentage. "
      + "A figure appears inside a card, where it is measured.",
    "",
    `Sizes. Every Card, Note and Image in a section has a size: ${SIZES.map(s => `${s} (${SPAN[s].w}×${SPAN[s].h})`).join(", ")} — `
      + "columns across by rows down. A bigger size gives the same thing more room; it measures nothing new."
      + (grid ? ` In a section with "grid": ${GRID.columns}, each element says w (1 to ${GRID.columns} columns) and h (rows) instead, and keeps them when moved.` : ""),
    "",
    `A ${STATIC.join(" and an ")} are the person's own. You may move one, resize it or take it off, because that is arrangement. `
      + "You may not add one, change a note's text or choose an image: an edit that does is refused. A new dashboard holds none.",
    "",
    `Size. At most ${MAX_ELEMENTS} elements, ${MAX_TABS} tabs, and ${MAX_CARDS} cards placed.`,
    "",
    "An example, which places three cards by the names its draft gave them:",
    JSON.stringify(GRAMMAR_EXAMPLE),
    "",
    "An edit is a list of RFC 6902 operations against the dashboard as it stands: add, remove, replace, move, copy, test. "
      + "Each has a \"path\" such as \"/elements/sec-headline/props/title\", or \"/elements/sec-headline/children/-\" for the end of a list. "
      + "An operation applies exactly or the whole edit is refused: replacing or removing what is not there is a refusal. "
      + `An edit holds at most ${MAX_PATCHES} operations.`,
  ].join("\n");
}

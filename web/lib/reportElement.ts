import { z } from "zod";

// Store a recipe, never rendered HTML, SQL, evidence, numbers or an answer transcript.
// A written block is bound to a specific edition. A rebuilt view reads the selected fields.
const field = z.string().min(1).max(256);
export const views = {
  original: "As written", metrics: "Key figures", targets: "Targets", figure: "Figure with usual range",
  compare: "Comparison", bridge: "Waterfall", line: "Line", progress: "Bars", multiples: "Small multiples",
  heat: "Heatmap", map: "Map", table: "Table", control: "Filter and table", context: "Finding",
  chart: "Chart editor",
} as const;
// The chart editor emits display settings only. Data is resolved on every open.
const viz = z.object({
  view:z.enum(["chart","table","pivot"]).optional(),
  shown:z.object({as:z.enum(["table","figure","bar","line","area","scatter"]),
    series:z.array(z.object({column:z.string(),agg:z.string()}).passthrough()),
    columns:z.array(z.string())}).passthrough().optional(),
}).passthrough();
const view = z.object({
  viz:viz.optional(),
  view: z.enum(Object.keys(views) as [keyof typeof views, ...(keyof typeof views)[]]),
  label: field.optional(), value: field.optional(), compare: field.optional(), series: field.optional(),
  column: field.optional(), x: field.optional(), columns: z.array(field).max(120).optional(),
  link: field.optional(), mark: z.object({ at: field, text: field }).strict().optional(),
});
const base = { connection: field, workspace: field, schema: field.optional(), canvas: field.optional() };
export const recipe = z.discriminatedUnion("kind", [
  z.object({...base,kind:z.literal("story"),view:z.enum(["lead","quiet"]),text:z.string().trim().min(1).max(4000)}).strict(),
  view.extend({ ...base, kind: z.literal("brief"), reader: z.string().max(256),
    range: z.object({preset:z.enum(["yesterday","last_week","last_month","last_year","custom"]),
      start:field.optional(), end:field.optional()}).strict(),
    item: field, stamp: field, source: field.optional() }).strict(),
  view.extend({ ...base, kind: z.literal("answer"), run: field, message: field, chat: z.boolean(), finding:field.optional() }).strict(),
  z.object({ ...base, kind: z.literal("app"), app: field, item: field, type: field }).strict(),
]);
export type Recipe = z.infer<typeof recipe>;
export type DataRecipe = Exclude<Recipe, {kind:"app"|"story"}>;
export type View = keyof typeof views;

// Apps store the configuration inside the module. The underlying query and its rows
// stay with the source.
export const reportConfig = recipe.refine(r => r.kind !== "app" &&
  (r.kind === "story" || (!r.viz && r.view !== "chart")), "Choose a report source and a native display.");

// A display change must keep the exact source, even if the list was reordered.
export function sameSource(a:Recipe,b:Recipe):boolean{
  if(a.connection!==b.connection || a.workspace!==b.workspace || a.canvas!==b.canvas) return false;
  if(a.kind==="answer" && b.kind==="answer")
    return a.run===b.run && a.message===b.message && a.finding===b.finding && a.chat===b.chat;
  if(a.kind==="app" && b.kind==="app") return a.app===b.app && a.item===b.item && a.type===b.type;
  if(a.kind==="brief" && b.kind==="brief")
    return a.schema===b.schema && a.reader===b.reader && a.range.preset===b.range.preset &&
      a.range.start===b.range.start && a.range.end===b.range.end && a.item===b.item && a.source===b.source &&
      (a.stamp===b.stamp || !!a.source || a.view==="metrics" || a.view==="targets");
  return false;
}

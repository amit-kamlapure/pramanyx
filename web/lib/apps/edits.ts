/**
 * What a person changed in an app's Edit by hand, kept beside its page (`pramanyx/apps/edits.py`, which is the authority:
 * the server lays the edits over the page it holds and tests it before keeping). Here the same block is read from a kept
 * page and laid over it for Edit's preview, so what is previewed is what will be kept.
 */
import type { QueryShown } from "@/lib/api";
import type { VizConfig } from "@/components/charts/vizConfig";

export type AppQueryOp = "query" | "metric" | "rows" | "funnel" | "cohort";

/** A part drawn by the platform: its query, and the one chart editor's setup and settings over that query's rows. */
export interface AppPartSetup { query: string; shown: QueryShown; viz: VizConfig }

/** A part placed on a board in Edit, reading a query of its own. */
export interface AppAddedPart {
  id: string;
  into: string;
  label: string;
  query: { name: string; op: AppQueryOp; args: Record<string, unknown> };
  shown: QueryShown;
  viz: VizConfig;
}

export interface AppBinding {
  sheet: string;
  fields: string[];
  settings: Record<string, string>;
  action: string;
}

export function validBinding(b?: AppBinding): b is AppBinding {
  return !!b && Object.keys(b).length === 4 && typeof b.sheet === "string" && typeof b.action === "string" && !!(b.sheet || b.action)
    && (!b.sheet || /^[a-zA-Z0-9_-]{1,64}$/.test(b.sheet)) && (!b.action || /^[a-zA-Z0-9_.:-]{1,80}$/.test(b.action))
    && Array.isArray(b.fields) && b.fields.length <= 32 && !!b.sheet === !!b.fields.length
    && b.fields.every(c => typeof c === "string" && /^c[0-9]{1,9}$/.test(c)) && new Set(b.fields).size === b.fields.length
    && !!b.settings && typeof b.settings === "object" && !Array.isArray(b.settings) && Object.keys(b.settings).length <= 32
    && Object.entries(b.settings).every(([k,v]) => /^[a-zA-Z0-9_.:-]{1,80}$/.test(k)
      && !["__proto__", "constructor", "prototype"].includes(k) && b.fields.includes(v));
}

export interface AppEdits {
  binding?: AppBinding;
  queries: Record<string, Record<string, unknown>>;
  charts: Record<string, AppPartSetup>;
  settings: Record<string, number | string | boolean>;
  added: AppAddedPart[];
}

/** A value a page reads through `Pramanyx.setting`, as the page said it. */
export interface AppSetting {
  name: string;
  value: number | string | boolean;
  fallback: number | string | boolean;
  part: string;
  label: string;
  min?: number;
  max?: number;
  step?: number;
  options?: (string | number)[] | null;
  unit?: string;
}

export const EDITS_ID = "pramanyx-edits";
const BLOCK = new RegExp(`<script\\b[^>]*\\bid\\s*=\\s*["']${EDITS_ID}["'][^>]*>([\\s\\S]*?)</script\\s*>`, "i");

export const noEdits = (): AppEdits => ({ queries: {}, charts: {}, settings: {}, added: [] });

export function editsOf(html: string): AppEdits {
  const m = BLOCK.exec(html || "");
  if (!m) return noEdits();
  try {
    const got = JSON.parse(m[1]) as Partial<AppEdits>;
    return {
      queries: got.queries && typeof got.queries === "object" ? got.queries : {},
      charts: got.charts && typeof got.charts === "object" ? got.charts : {},
      settings: got.settings && typeof got.settings === "object" ? got.settings : {},
      ...(validBinding(got.binding) ? { binding: got.binding } : {}),
      added: Array.isArray(got.added) ? got.added : [],
    };
  } catch {
    return noEdits();
  }
}

export const isEmptyEdits = (e: AppEdits) =>
  !Object.keys(e.queries).length && !Object.keys(e.charts).length && !Object.keys(e.settings).length && !e.added.length && !e.binding;

export const sameEdits = (a: AppEdits, b: AppEdits) => JSON.stringify(a) === JSON.stringify(b);

/** The page with these edits as its own — the same placing as `apps/edits.py` `with_edits`. */
export function withEdits(html: string, edits: AppEdits): string {
  const page = (html || "").replace(new RegExp(BLOCK.source, "gi"), "");
  if (isEmptyEdits(edits)) return page;
  const text = JSON.stringify({ queries: edits.queries, charts: edits.charts, settings: edits.settings, added: edits.added, binding: edits.binding })
    .replace(/<\//g, "<\\/");
  const block = `<script type="application/json" id="${EDITS_ID}">${text}</script>`;
  const head = /<head\b[^>]*>/i.exec(page);
  return head ? page.slice(0, head.index + head[0].length) + block + page.slice(head.index + head[0].length) : block + page;
}

/** How many things differ between what is kept and the draft — what Edit says it holds unkept. */
export function changesBetween(kept: AppEdits, draft: AppEdits): number {
  const differ = (a: Record<string, unknown>, b: Record<string, unknown>) =>
    [...new Set([...Object.keys(a), ...Object.keys(b)])].filter(k => JSON.stringify(a[k]) !== JSON.stringify(b[k])).length;
  const added = (list: AppAddedPart[]) => Object.fromEntries(list.map(a => [a.id, a]));
  return differ(kept.queries, draft.queries) + differ(kept.charts, draft.charts) + differ(kept.settings, draft.settings)
    + differ(added(kept.added), added(draft.added)) + Number(JSON.stringify(kept.binding) !== JSON.stringify(draft.binding));
}

/** Only what Edit draws by reopening the page: a setting, and a part added, taken off or renamed. A query's arguments
 *  and a part's chart — an added part's included — are changed in the open page, which keeps where the reader is. */
export const reopenKey = (e: AppEdits) =>
  JSON.stringify({ settings: e.settings, added: e.added.map(a => ({ id: a.id, into: a.into, label: a.label })) });

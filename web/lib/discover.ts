/**
 * Discover — one page over everything a person may open, by the Area of the business it belongs to
 * (`pramanyx/discover/`, `docs/DISCOVER_PLAN_2026-11-23.md`). The three reads the page makes, and the words its rows say.
 *
 * Every read is the server's: what a person may open is decided there by each kind's own rule, and what they may not is
 * counted and said here, never left out. Nothing here fetches anything but the three doors.
 */
import type { IconName } from "@/components/ui/icon";
import { fastApiError } from "@/lib/api";
import type { AskSubject } from "@/lib/askSubject";
import { dashboardSubject } from "@/lib/askSubject";
import { getApiBase } from "@/lib/config";
import { formatCount, relTime } from "@/lib/format";
import { getActiveWorkspace } from "@/lib/workspace";

export const KINDS = ["metric", "table", "definition", "dashboard", "canvas", "agent", "schedule", "document", "sheet",
  "trusted_query", "saved_query"] as const;
export type DiscoverKind = (typeof KINDS)[number];

/** Each kind's name, one and many, as a row and a count say it. */
export const KIND_WORDS: Record<DiscoverKind, [string, string]> = {
  metric: ["metric", "metrics"], table: ["table", "tables"], definition: ["Definition", "Definitions"],
  dashboard: ["dashboard", "dashboards"], canvas: ["Data Canvas", "Data Canvases"], agent: ["agent", "agents"],
  schedule: ["schedule", "schedules"], document: ["page", "pages"], sheet: ["spreadsheet", "spreadsheets"],
  trusted_query: ["trusted query", "trusted queries"], saved_query: ["saved query", "saved queries"],
};

/** Each kind's section title, as the server names it (`discover/items.TITLES`). */
export const KIND_TITLES: Record<DiscoverKind, string> = {
  metric: "Metrics", table: "Tables", definition: "Definitions", dashboard: "Dashboards", canvas: "Data Canvases",
  agent: "Agents", schedule: "Schedules", document: "Pages", sheet: "Spreadsheets", trusted_query: "Trusted queries",
  saved_query: "Saved queries",
};

/** Each kind's glyph — the one its page has in the rail where it has one. */
export const KIND_ICON: Record<DiscoverKind, IconName> = {
  metric: "metric", table: "table", definition: "words", dashboard: "gauge", canvas: "canvas", agent: "agents",
  schedule: "clock", document: "folder", sheet: "viewgrid", trusted_query: "sql", saved_query: "builder",
};

export interface Certification { status: string; why?: string; by?: string; at?: string }

export interface DiscoverItem {
  kind: DiscoverKind;
  id: string;
  name: string;
  line: string;
  connection_id: string;
  connection_name: string;
  area: string;
  /** How it came to stand in its Area: "ana placed it here", "read from its tables", 'its name says "sales"'. */
  area_how: string;
  owner: string;
  updated_at: string;
  state: string;
  certification: Certification | null;
  href: string;
  detail: Record<string, unknown>;
  /** Search only: why it matched ("by meaning", "its name", "its column sale_price"), the other connections the same
   *  table stands on, and how near in meaning it was (0 when found by words alone). */
  matched?: string[];
  citation?: {
    kind: DiscoverKind; id: string; title: string; href: string; connection_id: string; updated_at: string;
    excerpt?: string; chunk_index?: number | null;
  };
  also_on?: string[];
  similarity?: number;
  /** Search across every workspace only (S1): the workspaces it lives in. */
  workspaces?: string[];
  /** A person placed it in its Area, so it can be taken out; one read from its tables or its name cannot. */
  placed?: boolean;
  /** Its use this month (D5): a table's audited reads, the opens of what a person opens; absent for a kind not
   *  measured, or not read yet. */
  use?: DiscoverUse | null;
}

/** Use read from what happened, never guessed: how many reads or opens in the last thirty days, by how many people —
 *  `people` null and `unattributed` above 0 when the log does not name who. */
export interface DiscoverUse {
  /** reads — a table's statements; opens — a page opened; uses — a trusted query that guided an answer. */
  measured: "reads" | "opens" | "uses";
  count: number;
  people: number | null;
  unattributed: number | null;
  last: string | null;
  /** The answers that drew on it this month (2026-11-25, A1): a Definition, document or trusted query picked for an
   *  answer's question, a metric whose formula its SQL used — beside its opens, never added into them. */
  answers?: number;
}

/** A thing's use this month in words, for its row: nothing when it was not used, or is not measured. */
export function usageLine(u: DiscoverUse | null | undefined): string {
  if (!u) return "";
  const answers = u.answers ? `used in ${u.answers === 1 ? "one answer" : `${formatCount(u.answers)} answers`}` : "";
  if (!u.count) return answers ? `${answers} this month` : "";
  const line = openedLine(u);
  return answers ? `${line} · ${answers}` : line;
}

function openedLine(u: DiscoverUse): string {
  const times = u.count === 1 ? "once" : `${formatCount(u.count)} times`;
  const did = u.measured === "reads" ? `read ${times} this month`
    : u.measured === "uses" ? `answered ${u.count === 1 ? "one question" : `${formatCount(u.count)} questions`} this month`
    : `opened ${times} this month`;
  if (u.people == null) return `${did} · who read it is not recorded`;
  const by = u.people ? ` by ${u.people === 1 ? "one person" : `${formatCount(u.people)} people`}` : "";
  const unnamed = u.unattributed ? ` (${formatCount(u.unattributed)} not recorded who)` : "";
  return `${did}${by}${unnamed}`;
}

export interface DiscoverArea {
  id: string;
  name: string;
  question: string;
  /** The glyph it is drawn with — its package's, or its owners' choice (`lib/areaIcons.ts`); "" for the default. */
  icon?: string;
  /** What its curators wrote for its page (D4); its question stays the line under its name. */
  description?: string;
  parent: string;
  business_owners: string[];
  technical_owners: string[];
  source: string;
  /** Display name of the package supplying this area, by visible connection. */
  packages?: Record<string, string>;
  connections: string[];
  counts: Partial<Record<DiscoverKind, number>>;
  total: number;
  deprecated: number;
}

export interface DiscoverKindView {
  kind: DiscoverKind;
  title: string;
  count: number;
  withheld: number;
  states: Record<string, number>;
  items: DiscoverItem[];
}

export interface SuggestedInView { id: string; label: string; tables: string[]; connection_id: string; connection_name: string }

export interface DiscoverHome {
  connections: { id: string; name: string }[];
  areas: DiscoverArea[];
  quiet_areas: { id: string; name: string; question: string }[];
  suggested: SuggestedInView[];
  certified: DiscoverItem[];
  certified_count: number;
  /** D5: the most opened this month (a person's opens), the tables most read (audited statements, most of them the
   *  platform's own — not one scale with opens, so apart), and what the person reading opened lately, newest first. */
  most_used?: DiscoverItem[];
  most_read?: DiscoverItem[];
  recent?: DiscoverItem[];
  /** What use could not be said yet, or is not measured. */
  use_said?: string[];
  kinds: DiscoverKindView[];
  withheld: Partial<Record<DiscoverKind, number>>;
  said: string[];
}

export interface DiscoverItems {
  items: DiscoverItem[];
  total: number;
  next_cursor: number | null;
  withheld: Partial<Record<DiscoverKind, number>>;
  said: string[];
  use_said?: string[];
}

export interface FeaturedRef { kind: DiscoverKind; ref: string }

export interface DiscoverAreaPage {
  area: DiscoverArea;
  children: DiscoverArea[];
  /** What its curators put first, in their order — those the person may open; `featured_refs` is the whole list. */
  featured: DiscoverItem[];
  featured_refs: FeaturedRef[];
  kinds: DiscoverKindView[];
  empty_kinds: DiscoverKind[];
  /** Whether the person curates it: one of its owners, or whoever administers the organisation (D4). */
  can_curate: boolean;
  /** The person, as an owner is written: what a thing's owner is compared with. */
  you: string;
  said: string[];
}

/** The Area of what no Area holds. */
export const OTHER = "other";

function url(path: string, params: Record<string, string | number | boolean | undefined>, workspaceId?: string): string {
  const q = new URLSearchParams();
  // the workspace the page stands in, as the Catalog is read: its connections and no others
  const ws = workspaceId || getActiveWorkspace();
  if (ws) q.set("workspace_id", ws);
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "" && v !== false) q.set(k, String(v));
  const s = q.toString();
  return `${getApiBase()}${path}${s ? `?${s}` : ""}`;
}

/** Reads under way, by address: a page that asks twice for the same read while the first is out (React's strict
 *  double effect, a tab resolving on load) waits on the one — each Discover read is every reader at once. A read that
 *  answered is kept a few seconds, so the page mounted again as the shell settles, or Back from an Area, shows it at
 *  once; `fresh` (after a change the person made) reads again. */
const underWay = new Map<string, Promise<unknown>>();
const kept = new Map<string, { at: number; value: unknown }>();
export const KEEP_MS = 20_000;

function once<T>(href: string, go: () => Promise<T>, fresh = false): Promise<T> {
  if (fresh) kept.delete(href);
  const k = kept.get(href);
  if (k && Date.now() - k.at < KEEP_MS) return Promise.resolve(k.value as T);
  const have = underWay.get(href) as Promise<T> | undefined;
  if (have) return have;
  const p = go().then(v => { kept.set(href, { at: Date.now(), value: v }); return v; }).finally(() => underWay.delete(href));
  underWay.set(href, p);
  return p;
}

async function readLive<T>(href: string, what: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(href, { cache: "no-store", signal });
  if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), `Reading ${what} failed (${res.status})`));
  return (await res.json()) as T;
}

function read<T>(href: string, what: string, fresh = false): Promise<T> {
  return once(href, () => readLive<T>(href, what), fresh);
}

/** One row waiting on a person (`knowledge/review.py`), on the connection it waits on (A5). */
export interface ReviewRow {
  id: string;
  /** Where it came from: framing_miss, unanswered, new_definition, definition_edit, rival_meanings, divergence, verdict,
   *  unhelpful, definition_draft, definition_suggestion, finding, usage, synonym, import, suggested_area. */
  source: string;
  kind: "gap" | "candidate" | "conflict";
  title: string;
  detail: string;
  /** The Areas it sits in, comma-separated; "" for none. */
  area: string;
  count: number | null;
  complaints: number;
  at: string;
  resolve: { href: string | null; action: string };
  owners?: string[];
  connection_id: string;
  connection_name: string;
}

/** What waits for review in an Area across the connections in view, its sub-Areas' rolled up (A5); "none" for what waits
 *  in no Area. From the Atlas's kept reading — as old as `read_at`. */
export interface AtlasReview {
  set_aside?: number;
  area: string;
  items: ReviewRow[];
  /** The sub-Areas rolled up into it. */
  within: string[];
  by_source: Record<string, number>;
  total: number;
  read_at: string | null;
  said: string[];
}

export function readAtlasReview(area: string, workspaceId?: string, fresh = false): Promise<AtlasReview> {
  return read(url("/discover/atlas/review", { area }, workspaceId), "what waits for review", fresh);
}

/** The Atlas, by Area (A4a, 2026-11-25): the organisation's map — `lib/areaMap.ts` says what it holds. */
export function readAtlas<T>(workspaceId?: string, fresh = false): Promise<T> {
  return read(url("/discover/atlas", {}, workspaceId), "the Areas", fresh);
}

export function readDiscover(connectionId = "", workspaceId?: string, fresh = false): Promise<DiscoverHome> {
  return read(url("/discover", { connection_id: connectionId }, workspaceId), "Discover", fresh);
}

export interface ItemsAsked {
  kind?: DiscoverKind | ""; area?: string; certified?: boolean; mine?: boolean; q?: string; connectionId?: string;
  cursor?: number; limit?: number; workspaceId?: string;
  /** Search only: every workspace of the organisation, not this one alone (S1). */
  across?: boolean;
  /** "use": the most used this month first (D5); "name": by name; "recent": the newest changed first. */
  sort?: "" | "use" | "name" | "recent";
}

export function readDiscoverItems(a: ItemsAsked, signal?: AbortSignal): Promise<DiscoverItems> {
  return readLive(url("/discover/items", { kind: a.kind, area: a.area, certified: a.certified, mine: a.mine, q: a.q?.trim(),
    connection_id: a.connectionId, cursor: a.cursor, limit: a.limit, sort: a.sort || undefined }, a.workspaceId), "what Discover holds", signal);
}

export interface DiscoverSearch {
  counts?: Partial<Record<DiscoverKind, number>>;
  items: DiscoverItem[];
  total: number;
  /** Whether the question was read for its meaning too, or by its words alone (the embedder could not be reached). */
  by_meaning: boolean;
  /** Per kind, plus `graph`: what the knowledge graph found that clearance withholds. */
  withheld: Partial<Record<DiscoverKind | "graph", number>>;
  said: string[];
}

/** Search by meaning and by words across every kind and connection in view (`GET /discover/search`, the plan's D3). */
export function readDiscoverSearch(a: ItemsAsked & { q: string; signal?: AbortSignal }): Promise<DiscoverSearch> {
  // Neither the completed nor the in-flight browser cache is an authority for sharing.
  return readLive(url("/discover/search", { q: a.q.trim(), kind: a.kind, area: a.area, certified: a.certified, mine: a.mine,
    connection_id: a.connectionId, limit: a.limit, across: a.across ? "workspaces" : undefined },
    a.across ? undefined : a.workspaceId), "the search", a.signal);
}

/** One Area's page; null when no connection in view has that Area (the server's 404). `byUse` (the Atlas, A4b): each
 *  thing carries its use this month and each kind lists the most used first. */
export function readDiscoverArea(areaId: string, connectionId = "", workspaceId?: string, fresh = false,
  byUse = false): Promise<DiscoverAreaPage | null> {
  const href = url(`/discover/areas/${encodeURIComponent(areaId)}`, { connection_id: connectionId, by_use: byUse || undefined }, workspaceId);
  return once(href, async () => {
    const res = await fetch(href);
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), `Reading the Area failed (${res.status})`));
    return (await res.json()) as DiscoverAreaPage;
  }, fresh);
}

// ── an Area's curation (D4) ──────────────────────────────────────────────────────────────────────────────────────

/** Every Discover read kept is stale once a person changes an Area or what stands in it. */
export function forgetDiscoverReads(): void {
  kept.clear();
}

export interface AreaChanges {
  name?: string; question?: string; description?: string; business_owners?: string[]; technical_owners?: string[];
  featured?: FeaturedRef[];
  icon?: string;
}

/** Said when an Area changed on its page — its words or owners saved, a thing placed in it or taken out — so what is
 *  drawn from it elsewhere (the Ontology's Areas) reads it again without a refresh. */
export const AREA_CHANGED_EVENT = "pramanyx:area-changed";

/** An Area's own page, in Discover; `edit` opens it with its editor open — where an Area is edited (the user,
 *  2026-11-26: not in the Ontology's narrow panel). */
export function areaPageHref(areaId: string, edit = false): string {
  const id = encodeURIComponent(areaId);
  return `/?view=discover&tab=discover&id=${id}${edit ? `&edit=${id}` : ""}`;
}

async function write(href: string, body: unknown, what: string): Promise<unknown> {
  const res = await fetch(href, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(fastApiError(out, `${what} failed (${res.status})`));
  forgetDiscoverReads();
  if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent(AREA_CHANGED_EVENT));
  return out;
}

/** An Area's curators change its words, its owners or what it puts first; what is left out stays as it is. */
export async function saveDiscoverArea(areaId: string, changes: AreaChanges, workspaceId?: string): Promise<void> {
  await write(url(`/discover/areas/${encodeURIComponent(areaId)}`, {}, workspaceId), changes, "Saving the Area");
}

/** Place a thing in an Area, or take it out (`area` empty): its owner, the Area's owners or an admin may. */
export async function placeInDiscoverArea(item: Pick<DiscoverItem, "kind" | "id">, area: string, workspaceId?: string): Promise<string> {
  const out = await write(url("/discover/placement", {}, workspaceId), { kind: item.kind, id: item.id, area }, "Placing it");
  return (out as { area: string }).area;
}

/** Whether the person may place this thing or take it out on this Area's page: they curate the Area, or it is theirs. */
export function mayPlace(page: Pick<DiscoverAreaPage, "can_curate" | "you">, item: DiscoverItem): boolean {
  if (item.kind === "definition") return false;
  const you = page.you.replace(/^user:/, "").toLowerCase();
  return page.can_curate || (!!you && item.owner.replace(/^user:/, "").toLowerCase() === you);
}

// ── what a row and a card say ────────────────────────────────────────────────────────────────────────────────────

/** What an Area holds, in words: "4 metrics · 3 tables · 2 dashboards". The kinds in Discover's order. */
export function holdsWords(counts: Partial<Record<DiscoverKind, number>>): string {
  return KINDS.filter((k) => (counts[k] ?? 0) > 0)
    .map((k) => `${formatCount(counts[k] ?? 0)} ${KIND_WORDS[k][(counts[k] ?? 0) === 1 ? 0 : 1]}`).join(" · ");
}

const person = (raw: string) => raw.replace(/^user:/, "");

/** An Area's contacts, in words (2026-11-25: Business and Technical contacts) — or that nobody is named, which is a fact
 *  worth saying. They are who curates it, with the organisation's admins. */
export function ownersLine(a: Pick<DiscoverArea, "business_owners" | "technical_owners">): string {
  const parts = [a.business_owners.length ? `Business contacts: ${a.business_owners.map(person).join(", ")}` : "",
    a.technical_owners.length ? `Technical contacts: ${a.technical_owners.map(person).join(", ")}` : ""].filter(Boolean);
  return parts.length ? parts.join(" · ") : "No contacts yet";
}

const rowsOf = (d: Record<string, unknown>): number | null => (typeof d.rows === "number" ? d.rows : null);
/** "2 say it is right" on a Definition's row (P2, 2026-11-25); nothing when no one has — a row is not a tally of zeros. */
const rightOf = (d: Record<string, unknown>): string =>
  typeof d.right === "number" && d.right > 0 ? `${d.right} ${d.right === 1 ? "says" : "say"} it is right` : "";

/** A row's second line: what the thing is, from what its kind knows — its description, its rows, who published it —
 *  with its connection when the page spans more than one. */
export function secondLine(i: DiscoverItem, manyConnections: boolean): string {
  const rows = rowsOf(i.detail);
  const own = i.kind === "table" ? [String(i.detail.schema ?? ""), rows != null ? `${formatCount(rows)} rows` : ""]
    : i.kind === "dashboard" ? [i.line, i.updated_at && relTime(i.updated_at) !== "—" ? `kept ${relTime(i.updated_at)} ago` : ""]
    : i.kind === "agent" ? [i.line || "No purpose written yet"]
    : i.kind === "definition" ? [i.line, rightOf(i.detail)]
    : [i.line];
  return [manyConnections ? i.connection_name : "", ...own, usageLine(i.use)].map((s) => (s ?? "").trim()).filter(Boolean).join(" · ");
}

export type MarkTone = "up" | "amber" | "plain";

/** The one mark a row carries: certified or deprecated first (the organisation's word), else its own standing where
 *  it says something — a draft, a schedule that is off. An approved metric or a running agent needs no mark. */
export function markOf(i: Pick<DiscoverItem, "certification" | "state" | "kind">): { word: string; tone: MarkTone } | null {
  const cert = i.certification?.status;
  if (cert === "certified") return { word: "Certified", tone: "up" };
  if (cert === "deprecated" || i.state === "deprecated") return { word: "Deprecated", tone: "amber" };
  if (i.state === "draft") return { word: "Draft", tone: "plain" };
  if (i.state === "proposed") return { word: "Proposed", tone: "plain" };
  if (i.state === "off") return { word: "Off", tone: "plain" };
  return null;
}

/** What the Ask panel can be opened on for this thing — the subjects it already knows (a table, a dashboard, a
 *  spreadsheet). Null for a kind it has none for: no "Ask about it" is offered there rather than one that asks nothing. */
export function askSubjectOf(i: DiscoverItem): AskSubject | null {
  if (i.kind === "table") {
    const schema = String(i.detail.schema ?? "");
    return { kind: "table", connectionId: i.connection_id, noun: ["row", "rows"], table: schema ? `${schema}.${i.name}` : i.name };
  }
  if (i.kind === "sheet") return { kind: "sheet", connectionId: "sheets", noun: ["row", "rows"], id: i.id, title: i.name };
  if (i.kind === "dashboard") {
    const named = new URL(i.href, "http://x").searchParams.get("dashboard") ?? "";
    const key = named.startsWith("shared:") ? named : `${i.connection_id}:${named}`;
    return named ? dashboardSubject(i.connection_id, key, i.name, null) : null;
  }
  return null;
}

/** What is withheld from a kind, in words: "2 not shared with you". */
export function withheldWords(kind: DiscoverKind | "graph", n: number): string {
  if (!n) return "";
  if (kind === "graph") return `${formatCount(n)} found by the knowledge graph withheld by data governance`;
  if (kind === "trusted_query") return `${formatCount(n)} beyond your clearance`;
  if (kind === "canvas" || kind === "sheet" || kind === "document") return `${formatCount(n)} not shared with you`;
  return `${formatCount(n)} outside your access`;
}

/** A page says a person opened a thing that has no read route of its own to record it — a metric (D5, 2026-11-24).
 *  Fire and forget: a page never waits on it, and one not kept is only one open fewer. */
export function noteOpened(kind: "metric", id: string, connectionId: string): void {
  if (!id || !connectionId) return;
  void fetch(`${getApiBase()}/discover/opened`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind, id, connection_id: connectionId }),
  }).catch(() => {});
}

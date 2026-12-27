"use client";

/**
 * Arc FA-2 — what a question is about, carried from a dashboard to the Data Canvas in memory, never in the address.
 *
 * A reader ticks objects in a table, or asks about the set a piece reads; the piece keeps the subject here and asks the
 * shell for the Data Canvas (`requestTab`, which carries the connection and nothing else). The canvas shows the subject
 * above its input, with a way to take it off, and sends it as the turn's `focus`; the server reads it again through the
 * object door under the reader's row policy and says what it read on the turn's receipt. No key rides a query string.
 */
import { useContext, useEffect, useRef, useSyncExternalStore } from "react";

import { partFocus } from "@/lib/briefingEdition";
import { plural, typeWord } from "@/lib/dashboards/objectView";
import { formatCount } from "@/lib/format";
import { openAskPanelOn, queueAsk } from "@/lib/askPanel";
import { LayerVisibleContext } from "@/lib/useVisiblePoll";

/** The most objects one subject names — the server's own bound, and a press's (`MAX_TICKED_RUNS`). */
export const MAX_SUBJECT = 50;

interface Common {
  /** The connection the subject was chosen on: a canvas on another one does not send it. */
  connectionId: string;
  /** How its objects are called, one and many: ["order", "orders"]. */
  noun: [string, string];
  /** What taking it off means, where that is not "ask without it": a Briefing part's × asks about the whole edition. */
  drop?: () => void;
}
export type AskSubject =
  | Common & { kind: "objects"; refs: string[]; label?: string }
  | Common & { kind: "set"; dashboard: string; owner?: string; set: string; label: string; total?: number | null;
      values: Record<string, unknown>; chosen: Record<string, string>; filters: Record<string, unknown>[]; narrowed: boolean }
  // a segment the ontology names, read by a piece directly — sent with the conditions the piece reads it under
  | Common & { kind: "segment"; entity: string; segment: string; label: string; total?: number | null;
      filters: Record<string, unknown>[]; narrowed: boolean }
  // a dashboard, or one card of it, held to the period on screen (the dashboards study's R20)
  | Common & { kind: "dashboard"; dashboard: string; owner?: string; title: string; card?: { id: string; title: string };
      period: { start: string; last_day: string; covers: string } | null }
  // the Ask panel's page (Stage 1, 2026-11-19): the spreadsheet open, the table open in the Catalog, the statement in the editor
  // a sheet, and the view of it on screen: an answer counts the rows the grid shows
  | Common & { kind: "sheet"; id: string; title: string; view?: string; viewName?: string }
  | Common & { kind: "table"; table: string }
  | Common & { kind: "query"; sql: string; title: string }
  // a Briefing on screen (2026-11-30: "Ask this briefing" was a conversation of its own, pinned to quick answers, beside
  // the one Ask panel): the edition the page drew, by its period, read again by the server from the entry it rendered
  | Common & { kind: "edition"; period: string; covers: string; schema?: string | null }
  // an object a row handed over by kind and id (the command palette's "Ask" on a held departure, an automation, a metric)
  | Common & { kind: "focus"; focus: { kind: string; id: string }; label: string }
  // one part of that edition the reader pointed at ("Ask about this")
  | Common & { kind: "editionPart"; period: string; id: string; source?: string; words: string; schema?: string | null };

let current: AskSubject | null = null;
/** The page on screen when the subject was handed over — null when it was handed where no page says what it shows. */
let handedOn: AskSubject | null = null;
const listeners = new Set<() => void>();

export function askSubject(): AskSubject | null {
  return current;
}

export function setAskSubject(next: AskSubject | null): void {
  current = next;
  handedOn = null;                  // `askAbout` says which page it was handed on
  for (const l of listeners) l();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function useAskSubject(): AskSubject | null {
  return useSyncExternalStore(subscribe, askSubject, () => null);
}

// ── The page's own subject (the Ask panel, Stage 1) ──
// What the page on screen is showing: the dashboard, the spreadsheet, the Catalog's table, the editor's statement. The Ask
// panel asks about it unless a person chose something else (`askAbout`) or took it off. A page sets it while it is open and
// takes it back as it closes.
let onPage: AskSubject | null = null;
const pageListeners = new Set<() => void>();

/** The page's subject is now `next`; `null` takes it back. Only the page that set a subject takes it back: a page closing
 *  after the next one opened leaves the next one's. */
export function setPageSubject(next: AskSubject | null, taking?: AskSubject | null): void {
  if (next === null && taking !== undefined && onPage !== taking) return;
  onPage = next;
  // A subject handed over on a page belongs to that page: once the page is left, it is let go (2026-12-10: a chart asked
  // about on an app stayed the subject on Ontology, Monitors, Business profile and Evidence — "Asking about “Orders (copy)”
  // on …" — so a question typed there was asked about the chart).
  // Decided a beat later: a page read again for another period takes its subject back and says it again in one commit.
  if (current && handedOn) queueMicrotask(letGoIfLeft);
  for (const l of pageListeners) l();
}

function letGoIfLeft(): void {
  if (current && handedOn && !(onPage && samePlace(onPage, handedOn))) setAskSubject(null);
}

/** Whether two page subjects are the same page — the same dashboard, table, sheet or editor — whatever its period or view. */
function samePlace(a: AskSubject, b: AskSubject): boolean {
  if (a.kind !== b.kind || a.connectionId !== b.connectionId) return false;
  if (a.kind === "dashboard" && b.kind === "dashboard") return a.dashboard === b.dashboard && (a.owner ?? "") === (b.owner ?? "");
  if (a.kind === "table" && b.kind === "table") return a.table === b.table;
  if (a.kind === "sheet" && b.kind === "sheet") return a.id === b.id;
  if (a.kind === "query") return true;
  return subjectKey(a) === subjectKey(b);
}

export function usePageSubject(): AskSubject | null {
  return useSyncExternalStore(l => { pageListeners.add(l); return () => { pageListeners.delete(l); }; }, () => onPage, () => null);
}

/** Whether a change can be asked about this subject: a dashboard the person keeps, the one the server hands the change tool
 *  (`_own_dashboard`). Another person's, or anything else, is read only. */
export const changeable = (s: AskSubject | null | undefined): boolean => s?.kind === "dashboard" && !s.owner;

/** One subject's identity, to know it again: what the ask door would be sent. */
export const subjectKey = (s: AskSubject | null): string => (s ? JSON.stringify(focusOf(s)) : "");

/** A page says what it shows while it is open: `subject`, or nothing. Set again only when what it shows changes. A page
 *  kept mounted behind another (the Data pages are) says nothing while it is hidden. */
export function useOnPage(subject: AskSubject | null): void {
  const shown = useContext(LayerVisibleContext);
  const latest = useRef(subject);
  latest.current = subject;
  // The same metric id can be selected on two different connections.
  const key = shown && subject ? JSON.stringify([subject.connectionId, subjectKey(subject)]) : "";
  useEffect(() => {
    const held = latest.current;
    if (!held || !key) return;
    setPageSubject(held);
    return () => setPageSubject(null, held);
  }, [key]);
}

/** Keep the subject and open where it can be asked: beside the page that holds a panel, or the Data Canvas on its connection. */
export function askAbout(subject: AskSubject): void {
  setAskSubject(subject);
  handedOn = onPage;
  openAskPanelOn(subject.connectionId);
}

/** A dated paper uses the exact cache key returned by the range reader. */
export function paperSubject(connectionId: string, schema: string | undefined,
  block: { key: string; covers: string } | null): AskSubject | null {
  return block?.key ? { kind: "edition", connectionId, noun: ["part", "parts"], period: block.key,
    covers: block.covers, schema: schema ?? null } : null;
}

/** Ask `text` about `subject` in the Ask panel at once (2026-11-19: a chart's own prompt): the conversation in front sends it,
 *  with the subject, where its steps and any change it drafts are shown. */
export function askInPanel(subject: AskSubject, text: string): void {
  askAbout(subject);
  queueAsk(subject.connectionId, text, subjectKey(subject));
}

/** How a type's objects are called, from the type the object door names: ["order", "orders"]. */
export function nounOf(typeId: string | null | undefined): [string, string] {
  const one = typeWord(typeId).toLowerCase() || "object";
  return [one, plural(one)];
}

/** The subject in a line, as the canvas shows it: "Asking about 12 orders · from Late dispatch". */
export function subjectWords(s: AskSubject): string {
  if (s.kind === "dashboard") {
    return `Asking about ${s.card ? `“${s.card.title}” on ` : ""}${s.title} · ${s.period?.covers ?? "as written"}`;
  }
  if (s.kind === "sheet") return `Asking about ${s.title}${s.viewName ? ` · the view ${s.viewName}` : ""}`;
  if (s.kind === "table") return `Asking about the table ${s.table}`;
  if (s.kind === "query") return `Asking about the query ${s.title ? `“${s.title}”` : "in the SQL Editor"}`;
  if (s.kind === "edition") return `Asking about this Briefing${s.covers ? ` · ${s.covers}` : ""}`;
  if (s.kind === "focus") return `Asking about ${s.label}`;
  if (s.kind === "editionPart") return `Asking about “${s.words}”`;
  if (s.kind === "objects") {
    const n = s.refs.length;
    return `Asking about ${formatCount(n)} ${n === 1 ? s.noun[0] : s.noun[1]}${s.label ? ` · from ${s.label}` : ""}`;
  }
  const held = s.total == null ? "" : ` · ${formatCount(s.total)} ${s.total === 1 ? s.noun[0] : s.noun[1]}`;
  return `Asking about ${s.label}${held}${s.narrowed ? " · narrowed by your filters" : ""}`;
}

/** The subject as the ask door takes it (`AskFocus`): references, or a dashboard's set by name with the values and the
 *  objects chosen on the page and the reader's own filters — never what the set reads. */
export function focusOf(s: AskSubject): Record<string, unknown> {
  if (s.kind === "dashboard") return { kind: "dashboard", dashboard: s.dashboard, ...(s.owner ? { owner: s.owner } : {}),
    ...(s.card ? { id: s.card.id } : {}), label: s.title.slice(0, 80), period: s.period ? `${s.period.start}..${s.period.last_day}` : "" };
  if (s.kind === "objects") return { kind: "objects", objects: s.refs.slice(0, MAX_SUBJECT), ...(s.label ? { label: s.label.slice(0, 80) } : {}) };
  if (s.kind === "sheet") return { kind: "sheet", id: s.view ? `${s.id}:${s.view}` : s.id };
  if (s.kind === "table") return { kind: "table", id: s.table.slice(0, 200) };
  if (s.kind === "query") return { kind: "query", sql: s.sql.slice(0, 20000), ...(s.title ? { label: s.title.slice(0, 80) } : {}) };
  if (s.kind === "editionPart") return partFocus(s, s.period);
  if (s.kind === "edition") return { kind: "edition", period: s.period };
  if (s.kind === "focus") return { ...s.focus };
  if (s.kind === "segment") return { kind: "set", entity: s.entity, segment: s.segment, label: s.label.slice(0, 80),
    filters: s.filters.slice(0, 20), narrowed: s.narrowed };
  return { kind: "set", dashboard: s.dashboard, ...(s.owner ? { owner: s.owner } : {}), set: s.set, values: s.values,
    chosen: s.chosen, filters: s.filters.slice(0, 20) };
}

/** What a turn's body carries for its subject. A Briefing on screen is read again by the server from the entry it drew
 *  (`surface: "briefing"`, its period and schema) — the grounding "Ask this briefing" sent; every other subject is the
 *  turn's `focus`. */
export function subjectBody(s: AskSubject): Record<string, unknown> {
  if (s.kind === "edition") return { surface: "briefing", brief_period: s.period, ...(s.schema ? { schema: s.schema } : {}) };
  if (s.kind === "editionPart") return { surface: "briefing", brief_period: s.period, focus: focusOf(s),
    ...(s.schema ? { schema: s.schema } : {}) };
  return { focus: focusOf(s) };
}

/** What a dashboard or one of its cards is asked about with, from the page's key and the period it reads; null where the key
 *  names no dashboard a server could read. */
export function dashboardSubject(connectionId: string, key: string | undefined, title: string,
  range: { start?: string | null; last_day?: string | null; covers?: string | null } | null | undefined, card?: { id: string; title: string }): AskSubject | null {
  const where = dashboardOf(key, connectionId);
  if (!where) return null;
  const period = range?.start && range.last_day ? { start: range.start, last_day: range.last_day, covers: range.covers || `${range.start} to ${range.last_day}` } : null;
  return { kind: "dashboard", connectionId, noun: ["card", "cards"], ...where, title, period, ...(card ? { card } : {}) };
}

/** The dashboard a page's key names — `<connection>:<id>`, its builder preview `…:preview`, or another person's
 *  published one `shared:<owner>:<id>` — or null when it names none a server could read a set from. */
export function dashboardOf(key: string | undefined, connectionId: string): { dashboard: string; owner?: string } | null {
  if (!key) return null;
  let rest = key.startsWith(`${connectionId}:`) ? key.slice(connectionId.length + 1) : key;
  if (rest.endsWith(":preview")) rest = rest.slice(0, -":preview".length);
  let owner: string | undefined;
  if (rest.startsWith("shared:")) {
    const inner = rest.slice("shared:".length);
    const at = inner.lastIndexOf(":");
    if (at <= 0) return null;
    owner = inner.slice(0, at);
    rest = inner.slice(at + 1);
  } else if (!key.startsWith(`${connectionId}:`)) {
    return null;
  }
  return /^[a-z0-9][a-z0-9-]{0,47}$/.test(rest) ? { dashboard: rest, ...(owner ? { owner } : {}) } : null;
}

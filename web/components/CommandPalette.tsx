"use client";

/**
 * CommandPalette — ⌘K global search overlay.
 *
 * Fuzzy-searches across:
 *   • Nav actions   — static destinations within the app
 *   • Recent answers — scoped to this workspace
 *   • Tables         — schema tables for the selected connection
 *   • Objects        — FA-1: an object by the name it goes by, across entities, fetched from
 *                      the server as you type — outside the Fuse index, like the Spotlight row
 *
 * Keyboard: ↑↓ navigate, Enter activate, Escape close.
 * Fuse.js powers all fuzzy matching with character-level highlights.
 */

import { useEffect, useRef, useState, useMemo, useCallback } from "react";
import { AskRecall } from "@/components/home/AskRecall";
import { formatCount } from "@/lib/format";
import { type FuseResult, type FuseResultMatch } from "fuse.js";
import { useExperience, type Profile } from "@/lib/profiles";
import { privateChannels, type CollabAgent } from "@/lib/record";
import { aliases, searchTools, searchVisibility } from "@/lib/searchVisibility";
import { buildPaletteIndex } from "@/lib/paletteSearch";
import { getApiBase } from "@/lib/config";
import { useRichSchema } from "@/lib/schema-context";
import { consumePendingAsk, useCommands, useRegisterCommands, type AskFocus, type Command } from "@/lib/commandRegistry";
import { Icon, ICON_NAMES, type IconName } from "@/components/ui/icon";
import { openAskPanelOn, queueAsk } from "@/lib/askPanel";
import { askInPanel } from "@/lib/askSubject";
import { Input } from "@/components/ui/input";
import { findObjects, type ObjectFindAnswer } from "@/lib/objects";
import { objectHref } from "@/lib/objectLinks";
import { openInApp } from "@/lib/addressOnce";
import { getMetrics, type Metric } from "@/lib/api";

// ── Types ─────────────────────────────────────────────────────────────────────

type ItemType = "command" | "action" | "recent" | "metric" | "saved" | "table" | "canvas" | "object" | "spotlight";

interface PaletteItem {
  id: string;
  label: string;
  sublabel?: string;
  keywords?: string;    // extra fuzzy-match terms (commands), not displayed
  type: ItemType;
  icon: string;         // from the platform set
  accent?: string;      // CSS color for the icon dot
  meta?: string;        // e.g. connection name, time ago
  /** SP-2 — the Spotlight row switches the overlay into its answer pane; the
   *  palette must NOT close on select the way every navigation row does. */
  keepOpen?: boolean;
  /** SP-2 — async commands keep the overlay open with the row busy until the
   *  promise settles; a rejection surfaces as a visible error line. */
  onSelect: () => void | Promise<void>;
}

// Section header order and display names
const SECTION_ORDER: ItemType[] = ["action", "command", "recent", "metric", "saved", "table", "canvas", "object", "spotlight"];
const SECTION_LABELS: Record<ItemType, string> = {
  command:       "Commands",
  action:        "Navigation",
  recent: "Recent answers",
  metric:        "Metrics",
  saved:         "Saved queries",
  table:         "Tables",
  canvas:        "Canvases",
  object:        "Objects",
  spotlight:     "Spotlight",
};

// ── Icon primitives ───────────────────────────────────────────────────────────

const icons = new Set<string>(ICON_NAMES);

function PIcon({ name, size = 14, color = "currentColor" }: { name: string; size?: number; color?: string }) {
  return (
    <span style={{ color, display: "inline-flex", flexShrink: 0 }}>
      <Icon name={name === "metric" ? "chart" : icons.has(name) ? name as IconName : "spark"} size={size} />
    </span>
  );
}

// ── Match highlight ───────────────────────────────────────────────────────────

function Highlighted({ text, matches }: { text: string; matches?: readonly FuseResultMatch[] }) {
  if (!matches || matches.length === 0) return <>{text}</>;
  const match = matches.find(m => m.key === "label" || m.key === "sublabel");
  if (!match?.indices?.length) return <>{text}</>;

  const parts: React.ReactNode[] = [];
  let cursor = 0;
  const sorted = [...match.indices].sort((a, b) => a[0] - b[0]);
  for (const [start, end] of sorted) {
    if (start > cursor) parts.push(text.slice(cursor, start));
    parts.push(
      <mark key={start} style={{ background: "var(--blue2)", color: "var(--blue5)", borderRadius: 1, padding: "0 1px" }}>
        {text.slice(start, end + 1)}
      </mark>
    );
    cursor = end + 1;
  }
  if (cursor < text.length) parts.push(text.slice(cursor));
  return <>{parts}</>;
}

// ── Time helper ───────────────────────────────────────────────────────────────

function timeAgo(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  return `${Math.floor(hrs / 24)}d`;
}

// ── Props ─────────────────────────────────────────────────────────────────────

interface CommandPaletteProps {
  onAskAgent?: (id:string, conn:string) => void;
  initialQuery?: string;
  workspaceId?: string;
  open: boolean;
  onClose: () => void;
  connectionName?:string; selectedConn: string;
  onNavigate: (tab: string) => void;
  onGoToChat: (q?: string) => void;
  /** Where a recent run opens: the run itself — the conversation it was asked in, a deep analysis as it is, a run
   *  still under way as the conversation that is answering it. Choosing a run never asks its question again.
   *  ``conversation`` says the run is a conversation's turn rather than a deep analysis. */
  onOpenRun: (id: string, conversation: boolean, connectionId?: string, canvasId?: string | null) => void;
  /** FA-1 — where an object found by name opens: its page. */
  onOpenObject?: (href: string) => void;
}

/** The words a find answers for, spaced as the server reads them — an answer to an earlier query is never shown. */
function findWords(q: string): string {
  return q.trim().split(/\s+/).join(" ");
}

/** FA-1 — what the Objects group says it read: "searched 9 of 14 entities", and what it could not show. */
function findSaid(found: ObjectFindAnswer): string {
  const parts = [found.said];
  // each entity by the name a reader knows it by, as its hits are labelled — never its identifier
  const label = (type: string) => found.hits.find(h => h.type === type)?.entity_label || type;
  if (found.more.length) parts.push(`more in ${found.more.map(label).join(", ")}`);
  if (found.withheld.length || found.masked.length) parts.push("some withheld from you");
  return parts.join(" · ");
}

/** Every entity the search did not read, with why, and what a row policy kept from the reader — the group's tooltip. */
function findDetail(found: ObjectFindAnswer): string {
  return [...found.skipped.map(s => `${s.entity}: ${s.why}`), ...found.withheld_said].join("\n");
}

/**
 * GlobalCommands — registers the always-available action verbs for the ⌘K palette.
 * Renders nothing; mount it once (next to <CommandPalette/>). Handlers are held in
 * refs so the command closures stay stable yet always call the latest callback.
 */
export function GlobalCommands({ onNavigate, onGoToChat, onAddSource }: {
  onNavigate: (t: string) => void;
  onGoToChat: (q?: string) => void;
  /** PX-0 — opens the Add Connection form. Before this, "Add a data source" navigated
   *  to `connections`, a tab with no render branch, and landed on a blank pane. */
  onAddSource?: () => void;
}) {
  const navRef = useRef(onNavigate);
  const chatRef = useRef(onGoToChat);
  const addRef = useRef(onAddSource);
  useEffect(() => { navRef.current = onNavigate; chatRef.current = onGoToChat; addRef.current = onAddSource; });

  const commands = useMemo<Command[]>(() => [
    { id: "cmd-ask",         label: "Ask a question",     sublabel: "Start a conversation",       icon: "spark",    accent: "var(--blue3)", keywords: "new chat investigate ask question analyze", run: () => chatRef.current() },
    { id: "cmd-new-canvas",  label: "New Data Canvas",    sublabel: "Create or browse Data Canvases",  icon: "canvas",   accent: "var(--blue3)", keywords: "create canvas new workspace",             run: () => navRef.current("canvases") },
    { id: "cmd-new-monitor", label: "New monitor",        sublabel: "Watch a metric for threshold, drift or staleness", icon: "activity", accent: "var(--grn3)", keywords: "create alert watch threshold notify", run: () => navRef.current("monitors") },
    { id: "cmd-new-query",   label: "Build a query",      sublabel: "Open the SQL Editor to build a query visually",   icon: "builder",  accent: "var(--t2)",    keywords: "sql query builder new compose",           run: () => navRef.current("builder") },
    { id: "cmd-add-source",  label: "Add a data source",  sublabel: "Connect or upload data",          icon: "plug",     accent: "var(--grn3)", keywords: "connect connection upload csv source database", run: () => { (addRef.current ?? (() => navRef.current("catalog")))(); } },
  ], []);

  useRegisterCommands("global", commands);
  return null;
}

// ── Component ─────────────────────────────────────────────────────────────────

// Registry entries are executable code. An unknown command has no approved destination.
const commandTools = new Map<string, string[]>([
  ["cmd-ask", ["conversations", "chat"]], ["cmd-new-canvas", ["canvases"]],
  ["cmd-new-monitor", ["schedules", "monitors"]], ["cmd-new-query", ["builder"]],
  ["cmd-add-source", ["catalog"]], ["query-run", ["builder"]],
  ["query-pin", ["builder", "intelligence", "dashboards"]],
  ["brief-regen", ["intelligence"]], ["brief-explore", ["intelligence", "chat"]],
  ["dashboard-tidy", ["intelligence", "dashboards"]],
]);

const shortcuts = [
  ["builder", "saved-queries", "Saved queries"],
  ["builder", "query-history", "Query History"],
  ["ontology", "graph", "Relationships"],
  ["semantic", "metrics", "Metrics Catalog"],
  ["record", "inquiries", "Inquiries"], ["record", "decisions", "Decisions"],
  ["record", "missions", "Missions"], ["record", "claims", "Claims"], ["record", "corrections", "Corrections"],
  ["agentic-ops", "action-centre", "Action centre"], ["agentic-ops", "developer", "Developer"],
  ["settings", "integrations", "Integrations"], ["settings", "playbook", "Playbook"],
];

export function CommandPalette(props: CommandPaletteProps) {
  const experience = useExperience();
  const { ready, profile } = experience;
  useEffect(() => {
    if (!props.open || ready) return;
    consumePendingAsk();
    window.addEventListener("pramanyx:ask-spotlight", consumePendingAsk);
    return () => window.removeEventListener("pramanyx:ask-spotlight", consumePendingAsk);
  }, [props.open, ready]);
  if (!props.open || !ready) return null;
  const access = searchVisibility(experience);
  // Drop the entire previous index, keyboard selection, requests and pending callbacks
  // before painting a changed scope, even if the palette stays open.
  return <PaletteSession key={JSON.stringify([access.key, props.selectedConn, props.workspaceId, props.initialQuery])}
    {...props} access={access} profile={profile} />;
}

function PaletteSession({ onAskAgent, connectionName, initialQuery = "", workspaceId, onClose, selectedConn, onNavigate, onGoToChat, onOpenRun,
  onOpenObject = (href) => window.location.assign(href), profile, access,
}: CommandPaletteProps & { profile: Profile; access: ReturnType<typeof searchVisibility> }) {
  const { can, chat, blocked, write, connect } = access;
  const [query, setQuery] = useState(initialQuery);
  const restricted = blocked(query);
  const objectsAllowed = can("ontology") && !!selectedConn && !restricted;
  const tablesAllowed = can("catalog") && chat;
  const savedAllowed = can("builder");
  const metricsAllowed = can("semantic");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // A question asked here is asked in the one Ask panel, beside the page — the conversation the canvas and the Ask panel
  // share — with the object a row handed over as its subject (2026-11-30: the palette answered in a pane of its own, pinned
  // to quick answers, with its own follow-up box).
  const ask = useCallback((q: string, focus: AskFocus | null = null) => {
    const question = q.trim();
    if (!chat || !question || !selectedConn || blocked(question)) return;
    if (focus && (!focus.id || blocked(focus.id) || (focus.kind === "metric" ? !can("semantic")
      : focus.kind === "automation" ? !access.kind("schedule")
      : focus.kind !== "departure" || !can("agentic-ops")))) return;
    onClose();
    if (focus) {
      askInPanel({ kind: "focus", connectionId: selectedConn, noun: [focus.kind, `${focus.kind}s`], focus,
                   label: `the ${focus.kind} ${focus.id}` }, question);
    } else {
      openAskPanelOn(selectedConn);
      queueAsk(selectedConn, question, "");
    }
  }, [selectedConn, onClose, blocked, can, chat, access]);
  // Consume on open and on a second summon while already open. Never park a
  // denied request until a later profile can submit it.
  useEffect(() => {
    const submit = () => {
      const parked = consumePendingAsk();
      if (parked.question) ask(parked.question, parked.focus);
    };
    submit();
    window.addEventListener("pramanyx:ask-spotlight", submit);
    return () => window.removeEventListener("pramanyx:ask-spotlight", submit);
  }, [ask]);
  // SP-2 — async command state: the row that is running, and a run's surfaced error.
  const [busyId, setBusyId] = useState<string | null>(null);
  const [runError, setRunError] = useState("");
  const mounted = useRef(false);
  const activate = useCallback((item: PaletteItem) => {
    if (restricted || busyId || !mounted.current) return;
    setRunError("");
    let out: void | Promise<void>;
    try {
      out = item.onSelect();
    } catch (e) {
      setRunError(e instanceof Error ? e.message : "The command failed.");
      return;
    }
    if (out && typeof (out as Promise<void>).then === "function") {
      setBusyId(item.id);
      (out as Promise<void>).then(
        () => { if (!mounted.current) return; setBusyId(null); if (!item.keepOpen) onClose(); },
        (e) => {
          if (!mounted.current) return;
          setBusyId(null);
          setRunError(e instanceof Error ? e.message : "The command failed.");
        });
    } else if (!item.keepOpen) {
      onClose();
    }
  }, [restricted, busyId, onClose]);
  const [recentAnswers, setRecentAnswers] = useState<Array<{ id: string; question: string; started_at: string; status: string;
    kind?: string; connection_id?: string; canvas_id?: string | null; agent_id?: string; handed_to?: string }>>([]);
  // Audit R9: a query saved in the SQL Editor is found here by its name — it was not, even by its exact name.
  const [analysts, setAnalysts] = useState<CollabAgent[]>([]);
  const [saved, setSaved] = useState<Array<{ id: string; name: string; connection_id: string; updated_at: string }>>([]);
  // Audit 2026-12-08, B11: a metric is found here by its name and the words people call it — "Revenue" found none.
  const [metrics, setMetrics] = useState<Pick<Metric, "name" | "label" | "synonyms">[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef  = useRef<HTMLDivElement>(null);
  const commands = useCommands();   // contextual + global action verbs (registry)

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const focus = setTimeout(() => inputRef.current?.focus(), 30);
    mounted.current = true;

    if (chat && selectedConn && workspaceId && onAskAgent) {
      privateChannels(selectedConn, workspaceId, signal).then(data => {
        if (!signal.aborted) setAnalysts(data.channels.flatMap(c => c.agent && c.agent.id !== "coworker" ? [c.agent] : []));
      }).catch(() => { if (!signal.aborted) setAnalysts([]); });
    }
    if (savedAllowed && selectedConn) fetch(`${getApiBase()}/saved-queries?connection_id=${encodeURIComponent(selectedConn)}`, { signal })
      .then(r => r.ok ? r.json() : [])
      .then(d => { if (!signal.aborted && Array.isArray(d)) setSaved(d); })
      .catch(() => {});

    if (metricsAllowed && selectedConn) getMetrics(selectedConn).then(m => {
      if (!signal.aborted && Array.isArray(m)) setMetrics(m.filter(row => row.connection === selectedConn || row.connection === "*"));
    }).catch(() => {});

    if (chat) fetch(`${getApiBase()}/investigations${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ""}`, { signal })
      .then(r => r.ok ? r.json() : [])
      .then(d => { if (!signal.aborted && Array.isArray(d)) setRecentAnswers(d.slice(0, 20)); })
      .catch(() => {});

    return () => { mounted.current = false; controller.abort(); clearTimeout(focus); };
  }, [selectedConn, workspaceId, savedAllowed, metricsAllowed, chat]);

  const { schema: paletteSchema } = useRichSchema(tablesAllowed ? selectedConn : null);

  // ── FA-1: objects found by name ──────────────────────────────────────────
  // Read from two characters, a beat after the last keystroke; a newer query aborts the one in flight.
  const [found, setFound] = useState<ObjectFindAnswer | null>(null);
  useEffect(() => {
    const words = findWords(query);
    if (!objectsAllowed || words.length < 2) return;   // an answer to other words is never shown
    const ctl = new AbortController();
    const t = setTimeout(() => {
      findObjects(words, selectedConn, undefined, ctl.signal)
        .then(a => { if (!ctl.signal.aborted) setFound(a.path === "found" ? a : null); })
        .catch(() => { if (!ctl.signal.aborted) setFound(null); });
    }, 250);
    return () => { clearTimeout(t); ctl.abort(); };
  }, [query, objectsAllowed, selectedConn]);
  const foundNow = objectsAllowed && found && found.q === findWords(query) && (!selectedConn || found.connection_id === selectedConn)
    ? found : null;
  const openObjectRef = useRef(onOpenObject);
  useEffect(() => { openObjectRef.current = onOpenObject; });
  const objectRows = useMemo<FuseResult<PaletteItem>[]>(() => {
    if (!foundNow) return [];
    const seen = new Set<string>();
    return foundNow.hits.flatMap(h => {
      const id = `object-${h.type}-${h.key}`;
      if (blocked(h.title || "") || blocked(h.key) || blocked(h.entity_label || "") || seen.has(id)) return [];
      seen.add(id);
      const item: PaletteItem = {
        id, label: h.title || h.key, sublabel: `${h.entity_label} · ${h.key}`, type: "object", icon: "node",
        accent: "var(--grn3)",
        onSelect: () => openObjectRef.current(objectHref(h.type, h.key, selectedConn, foundNow.schema_name || undefined)),
      };
      return [{ item, refIndex: 0, matches: [] }];
    });
  }, [foundNow, selectedConn, blocked]);

  // Escape closes.
  useEffect(() => {
    const fn = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", fn);
    return () => window.removeEventListener("keydown", fn);
  }, [onClose]);

  // Build only visible rows. Filtering after Fuse would let hidden matches crowd
  // permitted ones out of the top twenty, and leave shortcuts in the default list.
  const allItems = useMemo<PaletteItem[]>(() => {
    const order = [...new Set([...profile.sections.flatMap(s => s.items), ...profile.required])];
    const rank = (id: string) => order.includes(id) ? order.indexOf(id) : order.length;
    const tools = [...searchTools, { id: "settings", label: "Settings", icon: "settings" }]
      .filter(t => can(t.id)).sort((a, b) => rank(a.id) - rank(b.id));
    const title = (id: string, fallback: string) => profile.labels[id]?.trim() || fallback;
    const navItems: PaletteItem[] = tools.map(t => ({
      id: "nav-" + t.id, label: title(t.id, t.label), type: "action", icon: t.icon,
      sublabel: profile.sections.find(s => s.items.includes(t.id))?.label,
      keywords: [t.label, t.id, ...(aliases[t.id] ?? [])].filter(word => !blocked(word)).join(" "),
      onSelect: () => onNavigate(t.id),
    }));
    for (const [owner, route, label] of shortcuts) {
      const parent = tools.find(t => t.id === owner);
      if (!parent || !can(route)) continue;
      navItems.push({ id: "nav-" + route, label, type: "action", icon: parent.icon,
        sublabel: title(owner, parent.label), onSelect: () => onNavigate(route) });
    }
    if (write && can("agentic-ops")) navItems.push({
      id: "create-agent", label: "Create agent", type: "action", icon: "spark",
      sublabel: title("agentic-ops", "Agent Ops"),
      onSelect: () => {
        const u = new URL(window.location.href);
        u.searchParams.set("create", "agent");
        window.history.replaceState(null, "", u);
        onNavigate("agentic-ops");
      },
    });

    const cmdItems: PaletteItem[] = commands.filter(c => {
      if (!commandTools.get(c.id)?.every(can) || blocked(c.label)) return false;
      if (c.id === "cmd-ask") return chat;
      if (c.id === "cmd-add-source") return connect;
      if (c.id === "query-run" || c.id === "brief-explore") return chat;
      return write;
    })
      .sort((a, b) => rank(commandTools.get(a.id)![0]) - rank(commandTools.get(b.id)![0]))
      .map(c => ({
        id: c.id, label: c.label, type: "command",
        sublabel: profile.labels[commandTools.get(c.id)![0]] || c.sublabel,
        keywords: c.keywords, icon: c.icon ?? "spark", accent: c.accent ?? "var(--vio3)",
        keepOpen: c.keepOpen, onSelect: c.run,
      }));

    const invItems: PaletteItem[] = recentAnswers.filter(inv =>
      chat && (!inv.canvas_id || can("canvases")) && (!inv.agent_id || can("agentic-ops")) &&
      (!inv.handed_to || (can("canvases") && can("agentic-ops"))) && !blocked(inv.question)).map(inv => ({
      id: `inv-${inv.id}`,
      label: inv.question,
      sublabel: `${timeAgo(inv.started_at)} ago · ${inv.status}`,
      type: "recent" as ItemType,
      icon: "spark",
      accent: inv.status === "complete" ? "var(--grn3)" : inv.status === "failed" ? "var(--red3)" : "var(--t3)",
      // OPENS the run. Until 2026-12-09 this asked its question again — choosing a run that was still running
      // started a second deep run nobody asked for (the 2026-12-08 audit).
      onSelect: () => onOpenRun(inv.handed_to || inv.id, inv.kind === "chat", inv.connection_id || undefined, inv.canvas_id ?? null),
    }));

    const tableItems: PaletteItem[] = (tablesAllowed ? paletteSchema?.tables ?? [] : []).filter(t => !blocked(t.name)).map(t => ({
      id: `table-${t.name}`,
      label: t.name,
      sublabel: ["Table",connectionName || selectedConn,t.name.includes(".")?t.name.slice(0,t.name.lastIndexOf(".")):"",t.row_count?`${formatCount(Number(t.row_count))} rows`:""].filter(Boolean).join(" · "),
      type: "table" as ItemType,
      icon: "table",
      accent: "var(--cyn3)",
      onSelect: () => onGoToChat(`Tell me about the ${t.name} table`),
    }));

    const savedItems: PaletteItem[] = saved.filter(q => savedAllowed && q.connection_id === selectedConn && !blocked(q.name)).map(q => ({
      id: `saved-${q.id}`,
      label: q.name,
      sublabel: `Saved query · ${connectionName||selectedConn}${q.updated_at ? ` · ${timeAgo(q.updated_at).replace(/^(\d+[mhd])$/, "$1 ago")}` : ""}`,
      type: "saved" as ItemType,
      icon: "builder",
      accent: "var(--cyn3)",
      onSelect: () => openInApp(`/?${new URLSearchParams({ tab: "builder", conn: q.connection_id, query: q.id })}`),
    }));

    // each opens its own page, as Discover opens it (`/metrics/<name>`)
    const metricItems: PaletteItem[] = metrics.filter(m => metricsAllowed && !blocked(m.name) && !blocked(m.label || "")).map(m => ({
      id: `metric-${m.name}`,
      label: m.label || m.name,
      // its name only when it says more than its label does ("Revenue" is `revenue`; "AUDIT R3 net revenue" is not)
      sublabel: (connectionName||selectedConn)+" · "+(m.label && m.label.toLowerCase().replace(/[^a-z0-9]+/g, "_") !== m.name ? `Metric · ${m.name}` : "Metric"),
      keywords: [m.name.replace(/_/g, " "), ...(m.synonyms ?? [])].filter(word => !blocked(word)).join(" "),
      type: "metric" as ItemType,
      icon: "metric",
      accent: "var(--amb3)",
      onSelect: () => openInApp(`/metrics/${encodeURIComponent(m.name)}?${new URLSearchParams({ conn: selectedConn })}`),
    }));

    const askItems: PaletteItem[] = chat && onAskAgent ? analysts.filter(a => !blocked(a.name)).map(a => ({
      id: "ask-agent-" + a.id, type: "action", label: "Ask " + a.name, icon: "agents",
      sublabel: [connectionName || selectedConn, !blocked(a.purpose) && a.purpose].filter(Boolean).join(" · "),
      keywords: a.name,
      onSelect: () => onAskAgent(a.id, selectedConn),
    })) : [];
    return [...cmdItems, ...navItems, ...askItems, ...invItems, ...metricItems, ...savedItems, ...tableItems];
  }, [analysts, onAskAgent, commands, recentAnswers, paletteSchema, saved, metrics, selectedConn, onNavigate, onGoToChat,
    onOpenRun, connectionName, profile, can, chat, blocked, write, connect, savedAllowed, tablesAllowed, metricsAllowed]);

  // ── Fuse fuzzy search ─────────────────────────────────────────────────────

  // The options live in lib/paletteSearch so the latency receipt measures the
  // exact pipeline this overlay runs (SP-2).
  const fuse = useMemo(() => buildPaletteIndex(allItems), [allItems]);

  const results: FuseResult<PaletteItem>[] = useMemo(() => {
    if (restricted) return [];
    if (!query.trim()) {
      // Put the profile’s first tools above commands and recent work.
      const defaults = [
        ...allItems.filter(i => i.type === "action").slice(0, 5),
        ...allItems.filter(i => i.type === "command"),
        ...allItems.filter(i => i.type === "recent").slice(0, 4),
        ...allItems.filter(i => i.type === "table").slice(0, 4),
      ];
      return defaults.map(item => ({ item, refIndex: 0, matches: [] }));
    }
    const term = query.trim();
    const hits = fuse.search(term);
    if (/^dashboards?$/i.test(term)) {
      const apps = allItems.find(item => item.id === "nav-dashboards");
      if (apps) return [{item:apps,refIndex:0,matches:[]}, ...hits.filter(r=>r.item !== apps)].slice(0,20);
    }
    return [...hits.filter(r => r.item.type === "action"), ...hits.filter(r => r.item.type !== "action")].slice(0, 20);
  }, [query, fuse, allItems, restricted]);

  const shownResults: FuseResult<PaletteItem>[] = useMemo(() => {
    const q = query.trim();
    if (!q || restricted) return results;
    const row: PaletteItem = {
      id: "spotlight-ask",
      label: "Ask in the Ask panel",
      sublabel: q,
      type: "spotlight",
      icon: "spark",
      accent: "var(--vio3)",
      keepOpen: true,                       // `ask` closes the palette itself, after handing the question over
      onSelect: () => ask(q),
    };
    // Search everything (the plan's D3): Discover's search over every kind and connection, by meaning and by words
    const everything: PaletteItem = {
      id: "discover-search",
      label: profile.labels.discover ? `Search ${profile.labels.discover}` : "Search everything",
      sublabel: q,
      type: "spotlight",
      icon: "compass",
      onSelect: () => openInApp(`/?${new URLSearchParams({ tab: "discover", q })}`),
    };
    const rows = [...results, ...objectRows];
    if (can("discover")) rows.push({ item: everything, refIndex: 0, matches: [] });
    if (chat && selectedConn) rows.push({ item: row, refIndex: 0, matches: [] });
    return rows;
  }, [results, query, ask, objectRows, restricted, can, chat, selectedConn, profile.labels]);

  // Group results by type preserving section order
  const grouped = useMemo(() => {
    const map = new Map<ItemType, FuseResult<PaletteItem>[]>();
    for (const r of shownResults) {
      const t = r.item.type;
      if (!map.has(t)) map.set(t, []);
      map.get(t)!.push(r);
    }
    return SECTION_ORDER.filter(t => map.has(t)).map(t => ({ type: t, items: map.get(t)! }));
  }, [shownResults]);

  // Track a highlighted row by identity as delayed results arrive. Enter and
  // pointer clicks always use the same filtered, grouped rows.
  const flatResults = useMemo(
    () => grouped.flatMap(g => g.items.map(r => r.item)), [grouped]);

  const cursor = Math.max(0, flatResults.findIndex(item => item.id === selectedId));

  // ── Keyboard navigation ───────────────────────────────────────────────────

  const handleKeyDown = useCallback((e: React.KeyboardEvent) => {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedId(flatResults[Math.min(cursor + 1, flatResults.length - 1)]?.id ?? null);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedId(flatResults[Math.max(cursor - 1, 0)]?.id ?? null);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const item = flatResults[cursor];
      if (item) activate(item);
    }
  }, [flatResults, cursor, activate]);

  // Scroll active item into view
  useEffect(() => {
    const el = listRef.current?.querySelector(`[data-idx="${cursor}"]`);
    el?.scrollIntoView({ block: "nearest" });
  }, [cursor]);

  let globalIdx = 0;

  return (
    <>
      {/* Backdrop */}
      <div
        onClick={onClose}
        style={{ position: "fixed", inset: 0, background: "var(--scrim)", backdropFilter: "blur(3px)", zIndex: 200 }}
      />

      {/* Palette — no entrance: it is summoned from the keyboard, many times a day, so it paints
          in the frame the keystroke lands. */}
      <div style={{
        position: "fixed", top: "14%", left: "50%", transform: "translateX(-50%)",
        zIndex: 201, width: "100%", maxWidth: 580,
        background: "var(--bg-2)", border: "1px solid var(--b2)",
        borderRadius: "var(--r3)", overflow: "hidden",
        boxShadow: "var(--shadow-xl)",
      }}>
        {/* Input row */}
        <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "12px 14px" }}>
          <PIcon name="spark" size={13} color="var(--t3)" />
          <Input aria-label={chat ? "Search, or ask anything" : "Search"} bespoke
            ref={inputRef}
            value={query}
            onChange={e => { setSelectedId(null); setQuery(e.target.value); }}
            onKeyDown={handleKeyDown}
            placeholder={chat ? "Search — or ask anything" : "Search"}
            style={{ flex: 1, background: "transparent", border: "none", outline: "none", fontSize: 13, color: "var(--t1)", fontFamily: "var(--font-ui)" }}
          />
          <kbd
            onClick={onClose}
            style={{ fontSize: 11, padding: "2px 6px", background: "var(--gray-a3)", borderRadius: 2, color: "var(--t3)", cursor: "pointer", fontFamily: "var(--font-mono)" }}
          >
            ESC
          </kbd>
        </div>

        {/* Results */}
        <div ref={listRef} style={{ maxHeight: 380, overflowY: "auto" }}>
          {/* /ask/prior gives no canvas id, so a canvas answer cannot be ruled out. */}
          {chat && can("canvases") && can("agentic-ops") && !restricted && <AskRecall key={query} connectionId={selectedConn} question={query}
            onOpen={(id, kind) => onOpenRun(id, kind === "chat", selectedConn)}
            onRunAgain={() => ask(query)} />}
          {runError && !restricted && (
            <div className="aug-fs-xs" role="alert"
              style={{ padding: "6px 14px", color: "var(--red4)" }}>
              {runError}
            </div>
          )}
          {shownResults.length === 0 ? (
            <div style={{ padding: "28px 0", textAlign: "center", fontSize: 12, color: "var(--t3)" }}>
              No results in this profile.
            </div>
          ) : (
            grouped.map(({ type, items }) => (
              <div key={type}>
                {/* Section header */}
                <div className="aug-label" style={{ padding: "12px 14px 4px", ...(type === "object" ? { display: "flex", gap: 8 } : {}) }}>
                  {SECTION_LABELS[type]}
                  {type === "object" && foundNow && (
                    <span data-testid="objects-said" title={findDetail(foundNow)}
                      style={{ marginLeft: "auto", fontWeight: 400, letterSpacing: 0, textTransform: "none" }}>
                      {findSaid(foundNow)}
                    </span>
                  )}
                </div>

                {/* Items */}
                {items.map(result => {
                  const item = result.item;
                  const idx = globalIdx++;
                  const isFocused = cursor === idx;
                  return (
                    <button
                      key={item.id}
                      data-idx={idx}
                      // The highlight, as an attribute. `isFocused` was only ever a
                      // background colour, so nothing could assert that the keyboard
                      // cursor and the visible highlight agree — and for a long time
                      // they did not (see CommandPalette.keynav.test.tsx).
                      data-active={isFocused ? "true" : undefined}
                      onClick={() => activate(item)}
                      onMouseEnter={() => setSelectedId(item.id)}
                      style={{
                        width: "100%", display: "flex", alignItems: "center", gap: 10,
                        padding: "8px 14px", background: isFocused ? "var(--bg-sel)" : "none",
                        border: "none", cursor: "pointer", transition: "background .08s", textAlign: "left",
                        borderLeft: isFocused ? "2px solid var(--blue3)" : "2px solid transparent",
                      }}
                    >
                      {/* Icon */}
                      <div style={{
                        width: 28, height: 28, borderRadius: "var(--r1)", flexShrink: 0,
                        background: `color-mix(in srgb, ${item.accent ?? "var(--t3)"} 12%, transparent)`,
                        display: "flex", alignItems: "center", justifyContent: "center",
                      }}>
                        <PIcon name={item.icon} size={13} color={item.accent ?? "var(--t3)"} />
                      </div>

                      {/* Text */}
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ fontSize: 12, color: "var(--t1)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          <Highlighted text={item.label} matches={result.matches?.filter(m => m.key === "label")} />
                          {busyId === item.id && <span style={{ color: "var(--t3)" }}> · running…</span>}
                        </div>
                        {item.sublabel && (
                          <div style={{ fontSize: 11, color: "var(--t3)", marginTop: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                            <Highlighted text={item.sublabel} matches={result.matches?.filter(m => m.key === "sublabel")} />
                          </div>
                        )}
                      </div>

                      {/* Enter hint on focused item */}
                      {isFocused && (
                        <kbd style={{ fontSize: 11, padding: "1px 5px", background: "var(--gray-a3)", borderRadius: 2, color: "var(--t3)", fontFamily: "var(--font-mono)", flexShrink: 0 }}>
                          ↵
                        </kbd>
                      )}
                    </button>
                  );
                })}
              </div>
            ))
          )}
          {foundNow && foundNow.hits.length === 0 && (
            <div data-testid="objects-none" title={findDetail(foundNow)} className="aug-fs-xs"
              style={{ padding: "6px 14px", color: "var(--t3)" }}>
              No object is named &ldquo;{foundNow.q}&rdquo; — {findSaid(foundNow)}
            </div>
          )}
        </div>

        {/* Footer hints */}
        <div style={{ padding: "8px 14px", display: "flex", gap: 14, alignItems: "center" }}>
          {[["↑↓", "Navigate"], ["↵", "Select"], ["ESC", "Close"]].map(([k, l]) => (
            <span key={k} style={{ display: "flex", alignItems: "center", gap: 4 }}>
              <kbd style={{ fontSize: 11, padding: "1px 5px", background: "var(--gray-a3)", borderRadius: 2, color: "var(--t3)", fontFamily: "var(--font-mono)" }}>{k}</kbd>
              <span style={{ fontSize: 11, color: "var(--t3)" }}>{l}</span>
            </span>
          ))}
          <span style={{ marginLeft: "auto", fontSize: 11, color: "var(--t3)" }}>
            {`${shownResults.length} result${shownResults.length !== 1 ? "s" : ""}`}
          </span>
        </div>
      </div>
    </>
  );
}

import { useMemo } from "react";
import type { DiscoverItem, DiscoverKind } from "@/lib/discover";
import { NAV_DESTINATIONS } from "@/lib/navDestinations";
import { useExperience, type Profile } from "@/lib/profiles";

type Access = { scope?: string; profile: Profile; ready: boolean; allows: (id: string) => boolean };
const legacy = new Set(["recents", "health", "actions", "evidence", "monitors"]);
export const searchTools = NAV_DESTINATIONS.flatMap(d => d.sections).filter(s => !legacy.has(s.id));

// Keep former names searchable under their owning tool, without adding duplicate destinations.
export const aliases: Record<string, string[]> = {
  intelligence: ["briefing", "health", "scorecard", "regenerate briefing", "start exploration"],
  "intel-hub": ["intel", "hub", "data profile", "profile"],
  conversations: ["ask a question", "ask panel", "ask", "chat", "coworker", "conversation", "recent agent runs", "agent runs", "recents"],
  canvases: ["canvas", "data canvases", "canvas workspace"],
  dashboards: ["dashboard", "dashboards", "custom app"],
  builder: ["sql", "query", "sql editor", "query builder", "saved queries", "saved query", "build a query", "run query"],
  catalog: ["connections", "catalogue", "add connection", "add a data source", "data sources", "tables"],
  schedules: ["schedules", "alerts", "delivery", "monitors", "monitor", "new monitor"],
  spreadsheets: ["spreadsheet", "sheets"],
  documents: ["document", "upload document"],
  evals: ["eval", "evaluations"],
  semantic: ["metrics", "metrics catalog", "semantic layer", "definitions"],
  discover: ["search everything"],
  ontology: ["objects", "relationships", "graph", "brain map", "promoted findings", "org intel"],
  record: ["inquiries", "decisions", "missions", "claims", "corrections", "evidence"],
  "agentic-ops": ["agent ops", "agents", "agent", "fleet", "automation", "automations", "action centre", "developer", "control room", "help ao"],
  security: ["security", "audit log", "activity"],
  settings: ["integrations", "playbook"],
};

function words(text: string) {
  return text.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

// Free-text rows (Ask, recall, saved search, Discover) must not turn a hidden tool
// query into a shortcut. Ambiguous business words still work in ordinary questions.
export function searchVisibility({ scope, profile, ready, allows }: Access) {
  const can = (id: string) => ready && allows(id);
  const chat = can("conversations") && can("chat");
  const visible = new Set<string>();
  const hidden = new Set<string>();
  const tools = [...searchTools, { id: "settings", label: "Settings" }];
  for (const { id, label } of tools) {
    const target = can(id) ? visible : hidden;
    for (const name of [id, label, profile.labels[id], ...(aliases[id] ?? [])]) {
      if (name) target.add(words(name));
    }
  }
  for (const term of visible) hidden.delete(term);
  const ambiguous = new Set(["now", "spend", "memory", "record", "actions", "claims", "decisions", "tables",
    "documents", "activity", "health", "delivery", "ask", "metrics", "query", "profile", "agent", "agents"]);
  const blocked = (text: string) => {
    if (!ready) return true;
    const q = words(text);
    if (!q) return false;
    if (visible.has(q)) return false;
    if (hidden.has(q)) return true;
    const command = /\b(open|go to|launch|navigate to|use|show|find|access|take me to|search for|where is|create|new|panel|editor|page|tool)\b/.test(q);
    const padded = ` ${q} `;
    for (const term of hidden) {
      if ((command || !ambiguous.has(term)) && padded.includes(` ${term} `)) return true;
    }
    return false;
  };
  const key = JSON.stringify([scope, profile.id, profile.revision, profile.workspace, ready, chat,
    tools.map(t => can(t.id)), profile.labels]);
  const kind = (k: string) => Object.hasOwn(kindTools, k) && kindTools[k as DiscoverKind].every(can);
  const source = (s: Pick<DiscoverItem, "kind" | "href">) =>
    kind(s.kind) && matchesDestination(s.kind, s.href);
  const item = (i: DiscoverItem) => source(i) && !blocked(i.name) &&
    (!i.citation || (i.citation.kind === i.kind && source(i.citation) && !blocked(i.citation.title)));
  return { can, chat, blocked, key, kind, source, item };
}

export function useSearchVisibility() {
  const experience = useExperience();
  return useMemo(() => searchVisibility(experience), [experience]);
}

// These are the destinations in discover/items.py. A schedule opens an Agent Ops automation.
const kindTools: Record<DiscoverKind, string[]> = {
  metric: ["semantic"], definition: ["semantic"], table: ["catalog"], dashboard: ["dashboards"],
  canvas: ["canvases"], agent: ["agentic-ops"], schedule: ["schedules", "agentic-ops"],
  document: ["documents"], sheet: ["spreadsheets"], trusted_query: ["memory"], saved_query: ["builder"],
};

function matchesDestination(k: DiscoverKind, href: string) {
  if (!href || !href.startsWith("/") || href.startsWith("//")) return false;
  try {
    const url = new URL(href, "https://search.invalid");
    if (url.origin !== "https://search.invalid") return false;
    const p = url.searchParams;
    if (p.getAll("tab").length > 1 || p.getAll("layer").length > 1) return false;
    const tab = p.get("tab"), layer = p.get("layer");
    if (url.pathname !== "/") return k === "metric" && /^\/metrics\/[^/]+$/.test(url.pathname) && !tab && !layer;
    if (!tab) return false;
    if (tab === "intelligence") return (k === "dashboard" && layer === "dashboards") || (k === "trusted_query" && layer === "memory");
    if (tab === "agentic-ops") return (k === "agent" && (!layer || layer === "agents")) || (k === "schedule" && layer === "automations");
    if (layer) return false;
    if (k === "canvas" && tab === "canvas-workspace") return true;
    return tab === kindTools[k][0];
  } catch {
    return false;
  }
}

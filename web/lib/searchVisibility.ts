import { useMemo } from "react";
import type { DiscoverItem, DiscoverKind } from "@/lib/discover";
import { catalog, legacyAgentOpsId, useExperience, type Profile } from "@/lib/profiles";

type Access = { scope?: string; canWrite?: boolean; canConnect?: boolean; canAnalyze?: boolean; profile: Profile; ready: boolean; allows: (id: string) => boolean };
export const searchTools = catalog;

// Keep former names searchable under their owning tool, without adding duplicate destinations.
export const aliases: Record<string, string[]> = {
  intelligence: ["briefing", "health", "scorecard", "regenerate briefing", "start exploration"],
  "intel-hub": ["intel", "hub", "data profile", "profile"],
  conversations: ["ask a question", "ask panel", "ask", "chat", "coworker", "co-worker", "coworker chat", "conversation", "chat history", "ask coworker", "recent agent runs", "agent runs", "recents"],
  canvases: ["canvas", "data canvases", "canvas workspace"],
  dashboards: ["dashboard", "dashboards", "custom app", "cockpit"],
  builder: ["sql", "sql workbench", "query editor", "query", "sql editor", "query builder", "saved queries", "saved query", "build a query", "run query"],
  catalog: ["connections", "connection", "data catalog", "catalogue", "add connection", "add a data source", "data sources", "tables"],
  schedules: ["schedules", "alerts", "delivery", "monitors", "monitor", "new monitor"],
  spreadsheets: ["spreadsheet", "sheets"],
  documents: ["document", "documents", "pages", "upload document"],
  evals: ["eval", "evaluations"],
  semantic: ["metric", "metrics", "metrics catalog", "semantic layer", "definitions"],
  discover: ["search everything"],
  "declared-actions": ["kinetic"],
  ontology: ["brain", "org", "objects", "relationships", "graph", "brain map", "promoted findings", "org intel"],
  record: ["inquiries", "decisions", "missions", "claims", "corrections", "evidence"],
  workers: ["worker capacity", "background jobs", "compute", "job queue"],
  "agentic-ops": ["agent ops", "agentic operations", "custom agents", "agent builder", "create agent", "new agent", "agents", "agent", "fleet", "automation", "automations", "action centre", "developer", legacyAgentOpsId.replace("-", " "), "help ao"],
  security: ["security", "audit log", "activity"],
  settings: ["integrations", "playbook"],
};

function words(text: string) {
  return text.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

// Free-text rows (Ask, recall, saved search, Discover) must not turn a hidden tool
// query into a shortcut. Ambiguous business words still work in ordinary questions.
export function searchVisibility({ scope, profile, ready, allows, canAnalyze, canWrite, canConnect }: Access) {
  const can = (id: string) => ready && allows(id);
  const chat = can("conversations") && can("chat") && canAnalyze !== false;
  const write = ready && canWrite === true;
  const connect = ready && canConnect === true;
  const visible = new Set<string>();
  const hidden = new Set<string>();
  const tools = [...searchTools, { id: "settings", label: "Settings" }];
  for (const { id, label } of tools) {
    const target = can(id) ? visible : hidden;
    for (const name of [id, label, profile.labels[id], ...(aliases[id] ?? [])]) {
      if (name) target.add(words(name));
    }
  }
  // A custom label must never cancel a hidden tool's canonical name.
  if (!chat) for (const term of ["ask", "ask panel", "ask a question", "chat", "coworker", "co worker", "chat history"]) hidden.add(term);
  const compact = new Set([...hidden].map(term => term.replaceAll(" ", "")));
  const ambiguous = new Set(["now", "spend", "memory", "record", "actions", "claims", "decisions", "tables",
    "metric", "connection", "org", "documents", "activity", "health", "delivery", "ask", "metrics", "query", "profile", "agent", "agents"]);
  const blocked = (text: string) => {
    if (!ready) return true;
    const q = words(text);
    if (!q) return false;
    if (compact.has(q.replaceAll(" ", ""))) return true;
    if (visible.has(q)) return false;
    const command = /\b(open|go to|launch|switch to|browse|edit|run|list|manage|start|navigate to|use|show|find|access|take me to|search for|where is|create|new|panel|editor|page|tool)\b/.test(q);
    if (command && compact.has(q.replace(/^(?:open|go to|launch|switch to|browse|edit|run|list|manage|start|show|use|find|create|new) (?:the )?/, "").replaceAll(" ", ""))) return true;
    const padded = ` ${q} `;
    for (const term of hidden) {
      if ((command || !ambiguous.has(term)) && padded.includes(` ${term} `)) return true;
    }
    return false;
  };
  const key = JSON.stringify([scope, profile.id, profile.revision, profile.workspace, ready, chat, write, connect,
    tools.map(t => can(t.id)), profile.labels]);
  const kind = (k: string) => Object.hasOwn(kindTools, k) && kindTools[k as DiscoverKind].every(can);
  const source = (s: Pick<DiscoverItem, "kind" | "href" | "id" | "connection_id">) =>
    kind(s.kind) && matchesDestination(s.kind, s.href, s.id, s.connection_id);
  const item = (i: DiscoverItem) => source(i) && !blocked(i.name) &&
    (!i.citation || (i.citation.kind === i.kind && i.citation.id === i.id && i.citation.href === i.href &&
      i.citation.connection_id === i.connection_id && source(i.citation) && !blocked(i.citation.title)));
  return { can, chat, write, connect, blocked, key, kind, source, item };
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

// openInApp hands every parameter to the shell or to a mounted tool. Accept
// only the parameters emitted for this kind, including on copied citations.
function matchesDestination(k: DiscoverKind, href: string, id: string, conn: string) {
  if (!id || !href?.startsWith("/") || href.startsWith("//") || href.includes("#")) return false;
  try {
    const url = new URL(href, "https://search.invalid");
    if (url.origin !== "https://search.invalid") return false;
    const p = url.searchParams;
    const only = (...keys: string[]) => [...p.keys()].every(key => keys.includes(key) && p.getAll(key).length === 1);
    const tab = p.get("tab"), layer = p.get("layer");
    if (p.has("conn") && p.get("conn") !== conn) return false;
    if (url.pathname !== "/") {
      if (k !== "metric" || !only("conn", "schema") || !/^\/metrics\/[^/]+$/.test(url.pathname)) return false;
      const name = decodeURIComponent(url.pathname.slice("/metrics/".length));
      return !!conn && p.get("conn") === conn && !/[\/\\]/.test(name) && id === `${conn}/${name}`;
    }
    const linked = (field: string, ...extra: string[]) => !!p.get(field) && only("tab", "conn", field, ...extra);
    const scoped = !!conn && p.get("conn") === conn;
    switch (k) {
      case "table": return scoped && tab === "catalog" && linked("table", "schema") &&
        id === [conn, p.get("schema"), p.get("table")].filter(Boolean).join(".");
      case "metric": return scoped && tab === "semantic" && linked("metric", "schema") && id === `${conn}/${p.get("metric")}`;
      case "definition": return scoped && tab === "semantic" && linked("definition", "area") &&
        id === `${conn}/${p.get("definition")}/${p.get("area") ?? ""}`;
      case "dashboard": {
        const target = p.get("dashboard");
        return scoped && linked("dashboard", "layer") && ((tab === "dashboards" && !layer) ||
          (tab === "intelligence" && layer === "dashboards")) && (target?.startsWith("shared:")
          ? id === `${conn}:${target.slice(7)}` : id.startsWith(conn + ":") && id.endsWith(":" + target));
      }
      case "canvas": return tab === "canvas-workspace" && linked("canvas") && p.get("canvas") === id;
      case "agent": return tab === "agentic-ops" && layer === "agents" && linked("agent", "layer", "kind") &&
        p.get("kind") === "custom" && p.get("agent") === id;
      case "schedule": return scoped && tab === "agentic-ops" && layer === "automations" &&
        linked("automation", "layer") && p.get("automation") === id;
      case "document": return tab === "documents" && (
        (linked("doc") && p.get("doc") === id) ||
        (scoped && linked("page_id") && id === "page:" + p.get("page_id"))
      );
      case "sheet": return tab === "spreadsheets" && linked("sheet") && p.get("sheet") === id;
      case "trusted_query": return scoped && linked("trusted", "layer") && id === `${conn}/${p.get("trusted")}` &&
        ((tab === "intelligence" && layer === "memory") || (tab === "memory" && !layer));
      case "saved_query": return scoped && tab === "builder" && linked("query") && p.get("query") === id;
    }
  } catch {
    return false;
  }
}

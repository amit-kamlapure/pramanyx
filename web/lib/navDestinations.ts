/**
 * The sidebar and profile editor share this order. A group is a permanent
 * heading. The workspace switcher, links and command palette use screen IDs.
 * Keep the assignable tools in sync with pramanyx/rbac/profiles.py.
 */
export type NavDestinationId = "home" | "data" | "analytics" | "semantics" | "ai" | "admin";

export interface NavSection {
  /** The screen id the row opens — a `NavTab` the shell routes. */
  id: string;
  label: string;
  /** The glyph its row or tab had; the collapsed rail draws it. */
  icon: string;
  /** What its tab said on hover, when it was a tab of the Briefing. */
  blurb?: string;
  /** What the page is, in one plain line — the rail's "?" says it (audit R9, 2026-12-09: a newcomer could not tell
   *  Profile, Health or Record from their names). Word for word from `docs/GLOSSARY.md`'s "What each rail row is";
   *  `navDestinations.test.ts` holds the two together. */
  help: string;
}

export interface NavDestination {
  id: NavDestinationId;
  icon: string;
  label: string;
  sections: readonly NavSection[];
}

export const NAV_DESTINATIONS: readonly NavDestination[] = [
  { id: "home", icon: "home", label: "Home", sections: [
    { id: "home",         label: "Home",      icon: "home",
      help: "See what needs you and return to recent work." },
    { id: "intelligence", label: "Briefing",  icon: "brief", blurb: "Cross-domain synthesis",
      help: "Read the daily team briefing, compare changes and check the sources behind each figure." },
    { id: "now",          label: "Now",       icon: "bell",
      help: "Your week: what was sent, what was held back, what was corrected, and what needs you." },
    { id: "inbox",        label: "Inbox",     icon: "inbox",
      help: "The one list of what waits on you — to decide, alerts, and things to look after." },
    { id: "discover",     label: "Discover",  icon: "compass",
      help: "Everything you may open — metrics, tables, apps, saved queries — by area of the business." },
    { id: "documents",    label: "Pages", icon: "folder",
      help: "Write and publish pages, organise folders and search uploaded files." },
  ] },
  { id: "data", icon: "catalog", label: "Data & SQL", sections: [
    { id: "catalog",      label: "Catalog",   icon: "catalog",
      help: "Your connected data — catalogs, schemas, tables and their columns; add a connection here." },
    { id: "builder",      label: "SQL Editor",   icon: "sql",
      help: "Write and run SQL, or build a query visually, and save it to find again." },
    { id: "query-history", label: "Query History", icon: "history",
      help: "Find your recent queries and inspect the work behind each run." },
    { id: "saved-queries", label: "Saved queries", icon: "save",
      help: "Preview saved queries on this connection and open a draft in SQL Editor." },
  ] },
  { id: "analytics", icon: "chart", label: "Analytics", sections: [
    { id: "conversations", label: "Answer history", icon: "chat",
      help: "Browse this connection’s conversations and inspect runs across the workspace." },
    { id: "canvases",     label: "Data Canvas",  icon: "canvas",
      help: "A named working space over chosen tables, where questions are asked within that scope." },
    { id: "dashboards",   label: "Apps",         icon: "apps", blurb: "Your apps — the dashboards you keep watching, and custom apps written for you",
      help: "The dashboards and custom apps you keep watching, each built from pieces on one canvas." },
    { id: "spreadsheets", label: "Spreadsheets", icon: "table",
      help: "Tables you make and edit: from a file, a query, or by hand." },
    { id: "monitors",     label: "Monitors",     icon: "monitor",
      help: "Rules that watch a metric and raise an alert when it crosses a line." },
    { id: "schedules",    label: "Schedules & alerts", icon: "clock",
      help: "Metric checks, monitors, automations, Briefing schedules, app subscriptions and Delivery triggers." },
  ] },
  { id: "semantics", icon: "node", label: "Business", sections: [
    { id: "semantic",         label: "Semantic Layer", icon: "layers",
      help: "How the organisation defines its metrics and words, and the review of what was proposed." },
    { id: "ontology",         label: "Ontology",       icon: "node", blurb: "Object model & relationships",
      help: "The business's objects and how they relate, by area of the business." },
    { id: "record",   label: "Decision log",   icon: "bookmark",
      help: "The log of questions asked, decisions taken, missions, claims and corrections." },
    { id: "evidence", label: "Evidence", icon: "check", blurb: "Claim ledger & feedback",
      help: "What the deep analyses claimed, with the query behind each claim and its review." },
    { id: "intel-hub",    label: "Business profile",   icon: "eye",
      help: "What the platform has learned about the business behind a connection: its industry, currency and areas." },
    { id: "declared-actions", label: "Actions",        icon: "bolt",
      help: "What Pramanyx may do on a connection, and which runs a person approves first." },
    { id: "memory",           label: "Memory",         icon: "memory",
      help: "What Pramanyx has learned from you and from its answers, and what it may use again." },
  ] },
  // AI: the platform's models and agents at work — their runs, their operations, the models the organisation trains
  // (`pramanyx/training/`, the AI Factory, named by the user 2026-11-24) and the evals that hold them to account.
  { id: "ai", icon: "model", label: "AI", sections: [
    { id: "recents",     label: "Agent runs", icon: "run",
      help: "Every question asked and deep analysis run, with its answer and how it was reached." },
    { id: "agentic-ops", label: "Agent Ops",  icon: "agents",
      help: "Running the agents: their roster, automations, workflows, what waits on them and what they send." },
    { id: "ai-factory",  label: "AI Factory", icon: "model",
      help: "Where the organisation's own models are trained, measured and put in service." },
    { id: "evals",       label: "Evals",      icon: "flask",
      help: "Tests that check the answers, and the context they draw on." },
  ] },
  // Admin: running the install — its health, where its messages go, what it spends, who may do what.
  { id: "admin", icon: "activity", label: "Admin", sections: [
    { id: "health",   label: "Scorecard",           icon: "health",
      help: "Each metric scored against the target set for it." },
    // "Notifications" was where messages GO — Slack, webhooks, Jira (the user, 2026-11-25: renamed Delivery; the Inbox is
    // what waits on a person). The id stays: every link to it still opens it.
    { id: "actions",  label: "Delivery",         icon: "send",
      help: "Where messages go — Slack, webhook and Jira triggers — and what each one sent." },
    { id: "spend",    label: "Spend",            icon: "spend",
      help: "What the models cost, by model and by person, and the caps on it." },
    { id: "security", label: "Security & Audit", icon: "shield",
      help: "Every query checked, flagged or blocked, and the policies that decide." },
  ] },
];

/** Every section id, for a lookup that must not be a linear search in a render. */
export const NAV_SECTION_IDS: ReadonlySet<string> = new Set(NAV_DESTINATIONS.flatMap(d => d.sections.map(s => s.id)));

/** The destination that holds a section, by the section's screen id; null for a screen no row names. */
export function destinationOf(sectionId: string): NavDestination | null {
  return NAV_DESTINATIONS.find(d => d.sections.some(s => s.id === sectionId)) ?? null;
}

/** Where a destination's row takes a person: back to the section they last had open there, or its first. */
export function entryFor(destination: NavDestination, lastSection: string | undefined): string {
  return lastSection && destination.sections.some(s => s.id === lastSection) ? lastSection : destination.sections[0].id;
}

/** Settings, pinned at the rail's foot — its "?" line, from the same GLOSSARY table. */
export const SETTINGS_HELP = "The organisation, people and access, appearance, models, system and integrations.";

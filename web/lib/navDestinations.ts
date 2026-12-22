/**
 * The rail's groups (2026-12-04, after a peer product's rail): an unlabelled head of the places everyone opens, then a
 * labelled group per kind of work — Analytics · Semantics · Decisions · AI · Admin. They replaced the seven verbs of
 * 2026-11-10 (Home · Ask · Data · Analyze · Define · Decide · Operations, after `design-mockups/evidence-to-action/`).
 *
 * Each destination holds the sections a person can open from it. Only the destination that holds the
 * open page shows its sections, so the rail is seven rows plus at most eight, where it had been 22 rows
 * that filled 1440×900 to its last pixel (measured 2026-11-10: the last row ended at 830 of 852).
 *
 * A section's `id` is the screen id the shell already routes (`NavTab` in `app/page.tsx`): a row
 * opens exactly what that id opens from a link or ⌘K, and the rail lights the row whose id the
 * open screen resolves to. Names follow `docs/GLOSSARY.md`: a "Model" destination would read as the
 * AI model the rest of the product means by that word, and "Monitor" is already one watch-a-metric
 * rule — hence Define and Operations.
 *
 * Nothing the rail did before is lost (the user, 2026-11-10: "Do not remove features as a cost of
 * redesign"): a section keeps the glyph its row or tab had, which the collapsed rail draws so the open
 * destination's sections stay one click away, and a section that was a Briefing tab keeps the line its
 * tab said on hover (`blurb`, word for word from the tab).
 *
 * Pure data and lookups, no React: `lib/navDestinations.test.ts` holds the shape.
 */

export type NavDestinationId = "home" | "analytics" | "semantics" | "decisions" | "ai" | "admin";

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
  // The rail's head, unlabelled: the places everyone opens, whatever their work — as a peer product's rail opens on Home,
  // Recents, Catalog and Discover before any labelled group (the user, 2026-12-04: "Get some inspiration on how sections
  // are created in DBX and then re-arrange ours"). The Inbox joined the head from Decide: what waits on a person is not
  // one kind of work. Discover is everything a person may open, by Area; Profile and Documents sit beside the Catalog.
  { id: "home", icon: "home", label: "Home", sections: [
    { id: "home",         label: "Home",      icon: "home",
      help: "See what needs you and return to recent work." },
    { id: "intelligence", label: "Briefing",  icon: "brief", blurb: "Cross-domain synthesis",
      help: "The periodic narrative of what changed in your data, every number citing its source." },
    { id: "now",          label: "Now",       icon: "bell",
      help: "Your week: what was sent, what was held back, what was corrected, and what needs you." },
    { id: "inbox",        label: "Inbox",     icon: "inbox",
      help: "The one list of what waits on you — to decide, alerts, and things to look after." },
    { id: "discover",     label: "Discover",  icon: "compass",
      help: "Everything you may open — metrics, tables, apps, saved queries — by area of the business." },
    { id: "ontology",         label: "Ontology",       icon: "node", blurb: "Object model & relationships",
      help: "The business's objects and how they relate, by area of the business." },
    { id: "catalog",      label: "Catalog",   icon: "catalog",
      help: "Your connected data — catalogs, schemas, tables and their columns; add a connection here." },
    // Keep the old route for uploaded files and bookmarks.
    { id: "documents",    label: "Pages", icon: "folder",
      help: "Write and publish pages, organise folders and search uploaded files." },
  ] },
  // Then a labelled group per kind of work, as the peer's Analytics, Lakehouse, Data Engineering and AI/ML.
  // Analytics: asking, reading and watching the numbers — the Data Canvas, Apps, the SQL Editor, Spreadsheets and the
  // Monitors that watch a metric for a person (the peer keeps its Alerts beside its Dashboards).
  { id: "analytics", icon: "chart", label: "Analytics", sections: [
    // Audit R9 (2026-12-09): the conversations a person had, with the ones answering now — they were reachable only from a
    // toggle inside the chat.
    { id: "conversations", label: "Answer history", icon: "chat",
      help: "Browse this connection’s conversations and inspect runs across the workspace." },
    { id: "canvases",     label: "Data Canvas",  icon: "canvas",
      help: "A named working space over chosen tables, where questions are asked within that scope." },
    { id: "dashboards",   label: "Apps",         icon: "apps", blurb: "Your apps — the dashboards you keep watching, and custom apps written for you",
      help: "The dashboards and custom apps you keep watching, each built from pieces on one canvas." },
    { id: "builder",      label: "SQL Editor",   icon: "sql",
      help: "Write and run SQL, or build a query visually, and save it to find again." },
    { id: "spreadsheets", label: "Spreadsheets", icon: "table",
      help: "Tables you make and edit: from a file, a query, or by hand." },
    { id: "monitors",     label: "Monitors",     icon: "monitor",
      help: "Rules that watch a metric and raise an alert when it crosses a line." },
    // Audit R9 (2026-12-09; the owner: "one Schedules & alerts page — yes"): what runs by itself, in one list — each row
    // edited where it lives (Monitors, Agent Ops ▸ Automations, the Briefing, an app, Delivery).
    { id: "schedules",    label: "Schedules & alerts", icon: "clock",
      help: "Everything that runs by itself: monitors, automations, Briefing schedules, app subscriptions and Delivery triggers." },
  ] },
  // Semantics: what the organisation means by its data.
  { id: "semantics", icon: "node", label: "Semantics", sections: [
    { id: "semantic",         label: "Semantic Layer", icon: "layers",
      help: "How the organisation defines its metrics and words, and the review of what was proposed." },
    { id: "intel-hub",    label: "Business profile",   icon: "eye",
      help: "What the platform has learned about the business behind a connection: its industry, currency and areas." },
    { id: "declared-actions", label: "Actions",        icon: "bolt",
      help: "What Pramanyx may do on a connection, and which runs a person approves first." },
    { id: "memory",           label: "Memory",         icon: "memory",
      help: "What Pramanyx has learned from you and from its answers, and what it may use again." },
    // Org (the findings promoted to the organisation) and the Brain map are parts of the Atlas's Overview since
    // 2026-11-25; `?tab=org-intel` and `?tab=brain` open the Atlas. The Graph is a connection's Relationships on the
    // Ontology since 2026-11-26; `?tab=graph`, with or without `&table=`, opens it there.
  ] },
  // Decisions: the Record and its claims, one story (the 2027 study §V: a decision's claims and its inquiry read together).
  { id: "decisions", icon: "check", label: "Decisions", sections: [
    { id: "record",   label: "Decision log",   icon: "bookmark",
      help: "The log of questions asked, decisions taken, missions, claims and corrections." },
    { id: "evidence", label: "Evidence", icon: "check", blurb: "Claim ledger & feedback",
      help: "What the deep analyses claimed, with the query behind each claim and its review." },
  ] },
  // AI: the platform's models and agents at work — their runs, their operations, the models the organisation trains
  // (`pramanyx/training/`, the AI Factory, named by the user 2026-11-24) and the evals that hold them to account.
  { id: "ai", icon: "model", label: "AI", sections: [
    { id: "recents",     label: "Agent runs", icon: "run",
      help: "Every question asked and deep analysis run, with its answer and how it was reached." },
    { id: "agentic-ops", label: "Agent Ops",  icon: "agents",
      help: "Running the agents: their roster, automations, what waits on them and what they send." },
    { id: "workers", label: "Workers", icon: "activity",
      help: "Manage background jobs, worker capacity and maintenance." },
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

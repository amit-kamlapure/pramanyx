"use client";

import { useRef, useState } from "react";
import { DropdownMenu } from "@radix-ui/themes";
import menu from "./NewMenu.module.css";
import { openBriefScheduleNext } from "@/lib/schedules";
import { openInApp } from "@/lib/addressOnce";
import { BrandBar, PramanyxLogo } from "@/components/ui/brand";
import { Button } from "@/components/ui/button";
import { Icon, type IconName } from "@/components/ui/icon";
import { Tooltip } from "@/components/ui/tooltip";
import { AuthControl } from "@/components/AuthControl";
import { WorkspaceSwitcher } from "@/components/WorkspaceSwitcher";
import { AskPanelToggle } from "@/components/ask/AskPanel";
import type { Workspace } from "@/lib/api";
import { DEMO_PACK } from "@/lib/config";
import { openAppsList } from "@/lib/dashboards/start";
import { formatCount } from "@/lib/format";
import { SETTINGS_HELP, destinationOf } from "@/lib/navDestinations";
import { railSections, primarySection, useExperience, catalog } from "@/lib/profiles";
import { AppSwitcher } from "./AppSwitcher";
import { useChromeBackTo } from "./PageChrome";
import { useNavCollapsed, useNavCollapsedState } from "./useNavCollapsed";
import type { NavCounts } from "./useNavCounts";

export type NavTab =
  | "home"              // overview dashboard — stats, health, recents, quick input
  | "now"               // what needs me this week — slots used, what waits on a person, what was held
  | "record"            // the Record workspace: Inquiries · Decisions · Missions · Claims · Corrections
  | "inquiries"         // link → record/inquiries
  | "decisions"         // link → record/decisions
  | "missions"          // link → record/missions
  | "claims"            // link → record/claims
  | "corrections"       // link → record/corrections
  | "action-centre"     // link → agentic-ops/action-centre (the authority table)
  | "developer"         // link → agentic-ops/developer
  | "spend"             // PX-2 — Operations ▸ Spend (caps, usage, model health, audit feed)
  | "chat"              // active investigation / chat (hidden from nav)
  | "canvases"
  | "canvas-workspace"
  | "recents"
  | "fleet"              // agent runs, status, cost (legacy tab id)
  | "integrations"       // VA-11 — provider catalog: Set up / Connect / revoke
  | "agents"             // user-defined agents (domain personas, flag agents.user_defined)
  | "inbox"
  | "conversations"     // audit R9 — the conversations on this connection, the ones answering now first
  | "schedules"         // audit R9 — Schedules & alerts: everything that runs by itself, in one list
  | "briefing"
  | "intelligence"      // unified multi-layered Intelligence workspace
  | "intel-hub"         // legacy deep-link → intelligence/hub layer
  | "intel"             // legacy deep-link → intelligence/domains layer
  | "graph"             // the Graph page's address: the Ontology's Relationships since 2026-11-26 (A6)
  | "memory"            // the Memory row (Define) → intelligence/memory layer
  | "declared-actions"  // the Actions row (Define) → intelligence's declared-actions layer
  | "evidence"          // the Evidence row (Decide) → intelligence/evidence layer
  | "ontology"          // legacy deep-link → intelligence/ontology layer
  | "dashboards"        // deep-link → intelligence/dashboards layer (the process designer hands a new dashboard over)
  | "operations"        // unified Operations workspace (Monitors / Action Hub / Security)
  | "workers"
  | "agentic-ops"       // Agentic Ops — runs · agents · attention · activity · run graphs
  | "control-room"      // legacy deep-link → agentic-ops (Wave CR's original id)
  | "evals"             // unified Evals workspace (Suites / Runs) — Wave E
  | "ai-factory"        // 2026-11-24 — Define ▸ AI Factory: where the organisation's own models are made
  | "data"              // unified Data workspace (Catalog / Query Builder / Semantic Layer)
  | "health"
  | "playbook"
  | "discover"         // Discover — everything a person may open, by Area (Data's first row; `?id=` opens an Area)
  | "documents"        // Pages and uploaded files
  | "spreadsheets"     // Arc SH — the sheets people make, edit, combine and chat with
  | "catalog"
  | "query-history"
  | "saved-queries"
  | "builder"           // legacy deep link — resolves to the Query workbench (SE-1)
  | "query"
  | "connections"
  | "metrics"
  | "monitors"
  | "actions"
  | "activity"
  | "security"
  | "semantic"
  | "settings";

export const VALID_TABS = new Set<NavTab>([
  "now", "record", "inquiries", "decisions", "missions", "claims", "corrections", "action-centre", "developer",
  "home", "spend", "chat", "canvases", "canvas-workspace", "recents", "fleet", "agents",
  "inbox", "conversations", "schedules", "briefing", "intelligence", "intel-hub", "intel",
  "graph", "memory", "declared-actions", "evidence",
  "ontology", "dashboards", "operations", "workers", "agentic-ops", "control-room", "evals", "ai-factory", "data",
  "health", "playbook", "discover", "documents", "spreadsheets", "catalog", "builder", "query", "query-history", "saved-queries", "connections", "metrics",
  // AO-4 — `integrations` is an Operations layer alias like `monitors`; it was missing
  // here, so `?tab=integrations` (the link every Slack door hands out) opened Home.
  "monitors", "actions", "integrations", "activity", "security", "semantic", "settings",
]);

// ── Icon primitives ────────────────────────────────────────────────────────────

// The nav's glyphs come from the ONE icon set (components/ui/icon.tsx). Thirty
// hand-written paths stood here — one of four such maps in this tree, each having
// re-drawn the same glyphs slightly differently. `NavIcon` survives as a thin adapter
// so the ~40 call sites below keep their `name`/`size`/`color` shape.
export function NavIcon({ name, size = 14, color = "currentColor", className }: { name: string; size?: number; color?: string; className?: string }) {
  return (
    <span className={className} style={{ color, display: "inline-flex", flexShrink: 0 }}>
      <Icon name={name as IconName} size={size} />
    </span>
  );
}

/** ⌘K's place: the middle of the top bar, the page's dark ground inside a hairline (2026-12-04, the user: "put the search
 *  bar in the center"). Held on the element itself as well as in globals.css, so it is where it belongs wherever the
 *  stylesheet is read from. */
const COMMAND_CENTRED: React.CSSProperties = {
  position: "absolute", left: "50%", top: "50%", transform: "translate(-50%, -50%)", width: "min(560px, 38vw)", height: 32,
  padding: "0 12px", gap: 8, background: "var(--bg-0)", boxShadow: "inset 0 0 0 1px var(--gray-6)", borderRadius: "var(--r3)",
  fontSize: 13,
};

export function Topbar({
  onSearchOpen,
  selectedConn,
  workspaces,
  selectedWorkspace,
  onWorkspaceChange,
  onCreateWorkspace,
  onUpdateWorkspace,
  onDeleteWorkspace,
  theme,
}: {
  onSearchOpen: () => void;
  selectedConn: string;
  workspaces: Workspace[];
  selectedWorkspace: string;
  onWorkspaceChange: (id: string) => void;
  onCreateWorkspace: (name: string) => Promise<Workspace>;
  onUpdateWorkspace: (id: string, connectionIds: string[], settings?: Record<string, unknown>) => Promise<void>;
  onDeleteWorkspace: (id: string) => Promise<void>;
  /** The active theme and the setter Settings uses — a click here persists exactly as a click there. */
  theme: "dark" | "light";
}) {
  // The rail's toggle, left of the wordmark (the user, 2026-11-10: "Place the collapse icon right at the top, left of
  // Pramanyx logo/text.. this will reduce the overall length of the rail"). It owns ⌘\ too.
  const [navCollapsed, toggleNav] = useNavCollapsed();
  const { allows } = useExperience();
  return (
    <div className="aug-topbar">
      <Tooltip content={`${navCollapsed ? "Expand" : "Collapse"} navigation · ⌘\\`} side="bottom" sideOffset={6} delayDuration={400}>
        <Button variant="ghost" size="icon-xs" className="aug-nav-toggle" data-testid="nav-toggle"
          aria-label={navCollapsed ? "Expand navigation" : "Collapse navigation"} aria-expanded={!navCollapsed}
          onClick={toggleNav}>
          <NavIcon name="panel" size={15} />
        </Button>
      </Tooltip>
      {/* The wordmark, then the scope it applies to — the workspace switcher sits beside
          the name because everything below the topbar is read through it. */}
      <span className="aug-wordmark" style={{ display: "inline-flex", alignItems: "center", gap: 7, fontFamily: "inherit", textTransform: "none", letterSpacing: 0, fontWeight: 700 }}>
        <PramanyxLogo height={18} />
      </span>
      <WorkspaceSwitcher
        workspaces={workspaces}
        selectedWorkspace={selectedWorkspace}
        onWorkspaceChange={onWorkspaceChange}
        onCreateWorkspace={onCreateWorkspace}
        onUpdateWorkspace={onUpdateWorkspace}
        onDeleteWorkspace={onDeleteWorkspace}
      />

      {/* ⌘K — search, ask, or run a command — in the middle of the bar (2026-12-04). The agent-runs strip that stood here
          is gone at the user's word ("remove this entirely"): agent runs are the rail's Agent runs page, and the status
          strip says what is in flight. */}
      <button onClick={onSearchOpen} className="aug-command" aria-label="Search, ask, or run a command" style={COMMAND_CENTRED}>
        <Icon name="search" size={15} />
        <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          Search, ask, or run a command
        </span>
        <kbd>⌘K</kbd>
      </button>

      {/* Right: Ask, the way to the coworker, and the user menu */}
      <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 10, flexShrink: 0 }}>
        {/* Ask, on every page (Stage 1 of the plan, 2026-11-19): the one icon that shows or hides the panel */}
        {allows("chat") && <AskPanelToggle connectionId={selectedConn} />}
        {/* The nine dots — the way to the coworker. Drawn only while one is running. */}
        {allows("conversations") && <AppSwitcher connectionId={selectedConn || undefined} theme={theme} />}
        <AuthControl />
      </div>
    </div>
  );
}

export function Sidebar({
  onData, onCanvas, onQuery, tab,
  onNavigate,
  selectedConn,
  counts,
}: {
  onData?:()=>void; onCanvas?:()=>void; onQuery?:()=>void; tab: NavTab;
  onNavigate: (t: NavTab) => void;
  selectedConn: string;
  /** Badge counts from read-only sources — see components/shell/useNavCounts.ts. */
  counts?: NavCounts;
}) {
  const backToStart = useChromeBackTo();
  const [hint, setHint] = useState<string | null>(null);
  const dismissed = useRef<string | null>(null);
  // A badge is amber when what it counts waits on a human, neutral when it is only a count. ONE amber count (audit R9,
  // 2026-12-09; the owner: one list, one count): the Inbox's — the one "Needs you" list's not-opened rows, which hold the
  // open monitor alerts and what Now listed. The Monitors and Now badges, each a count of its own, are gone into it.
  const badgeFor = (id: string): { value: number; waiting: boolean; noun: string } | null => {
    if (id === "conversations" && counts?.runningRuns) return { value: counts.runningRuns, waiting: false, noun: "running" };
    if (id === "inbox" && counts?.needsYou) return { value: counts.needsYou, waiting: true, noun: "not opened" };
    return null;
  };
  // Collapsed (the toggle at the head, or ⌘\), the rail is a column of icons: every row keeps its
  // aria-label, and a hover names it — after 600ms for the first label, then its neighbours at once.
  const collapsed = useNavCollapsedState();
  const {profile, allows, canWrite, canAnalyze, canConnect} = useExperience();
  const upload = canConnect && allows("catalog") && onData;
  type Action = {label:string; icon:IconName; available:unknown; open:()=>void};
  const actions: Action[] = [
    {label:"SQL query", icon:"sql", available:canAnalyze && allows("builder") && selectedConn && onQuery, open:()=>onQuery?.()},
    {label:"Data Canvas", icon:"canvas", available:canWrite && allows("canvases") && onCanvas, open:()=>onCanvas?.()},
    {label:"Page", icon:"report", available:canWrite && allows("documents") && selectedConn,
      open:()=>openInApp("/?tab=documents&newPage=1&conn="+encodeURIComponent(selectedConn))},
    {label:"Schedule", icon:"clock", available:canWrite && allows("schedules"), open:()=>openInApp("/?tab=schedules&newSchedule=1")},
    {label:"Monitor", icon:"monitor", available:canWrite && allows("schedules") && allows("monitors"),
      open:()=>openInApp("/?tab=monitors&newMonitor=1")},
    {label:"Agent", icon:"agents", available:canWrite && allows("agentic-ops"), open:()=>{
      const url=new URL(window.location.href);
      url.searchParams.set("create","agent");
      window.history.replaceState(window.history.state,"",url);
      onNavigate("agentic-ops");
    }},
    {label:"Briefing schedule", icon:"bell", available:canWrite && allows("schedules") && allows("intelligence"),
      open:()=>{openBriefScheduleNext();openInApp("/?tab=intelligence&schedule=1");}},
  ];
  const action = (a:Action)=>a.available ? <DropdownMenu.Item key={a.icon} onSelect={a.open} className={menu.item}>
    <Icon name={a.icon} size={16}/>{a.label}
  </DropdownMenu.Item> : null;
  const create = (upload || actions.some(a=>a.available)) && <DropdownMenu.Root>
    <DropdownMenu.Trigger>
      <Button className={menu.trigger} aria-label="New" variant="ghost" data-testid="platform-new">
        <Icon name="plus" size={19}/>{!collapsed && "New"}
      </Button>
    </DropdownMenu.Trigger>
    <DropdownMenu.Content side="right" align="start" sideOffset={6} size="2" className={menu.flyout}>
      {upload && <DropdownMenu.Item className={menu.upload} onSelect={onData}>
        <Icon name="upload" size={16}/>Add or upload data
      </DropdownMenu.Item>}
      {actions.map(action)}
    </DropdownMenu.Content>
  </DropdownMenu.Root>;
  const navRow = (key: string, row: {
    /** Empty for a section row: it sits under its destination's icon, indented to the labels. */
    icon: string; label: string; name: string; tip: string;
    active?: boolean; expanded?: boolean; onClick: () => void; trailing?: React.ReactNode;
    // An icon with no label has nothing to read, so its tooltip is not optional the way a
    // labelled row's is — that one only needs one once the rail is collapsed.
    alwaysTip?: boolean;
    className?: string;
    /** The page's own address. A row with one is a link: a plain click goes there in place, as it always did, and
     *  a ⌘/Ctrl-click, a middle click or "Open in new tab" opens the page beside this one. */
    href?: string;
  }) => {
    const className = `aug-nav-item${row.active ? " active" : ""}${row.className ? ` ${row.className}` : ""}`;
    const body = (
      <>
        {row.active && <BrandBar />}
        {/* A section's glyph is drawn only on the collapsed rail; open, it is its words under its destination's icon. */}
        {row.icon && (collapsed || !row.className?.includes("aug-nav-sub")) && <NavIcon name={row.icon} size={14.7} className="aug-nav-glyph" />}
        <span className="aug-nav-label">{row.label}</span>
        {row.trailing}
      </>
    );
    return (
      <Tooltip key={key} content={row.tip} side="right" sideOffset={10} delayDuration={600}
        open={hint === key} onOpenChange={open => {
          if (open && dismissed.current === key) return;
          setHint(current => open ? key : current === key ? null : current);
        }}
        disabled={!collapsed && !row.alwaysTip}>
        {row.href ? (
          <a href={row.href} className={className} aria-label={row.name} aria-current={row.active ? "page" : undefined}
            onPointerLeave={() => { dismissed.current = null; }}
            onBlur={() => { dismissed.current = null; }}
            onClick={e => {
              // a modified or middle click is the browser's: a new tab or window at the page's address
              if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
              // Client navigation prevents the default Radix click dismissal.
              // Close the hint before it can cover the destination catalog tree.
              dismissed.current = key;
              setHint(null);
              e.preventDefault();
              row.onClick();
            }}>
            {body}
          </a>
        ) : (
          <Button variant="ghost"
            className={className}
            onClick={row.onClick}
            // WP-11 a11y (§1.7-7): the visible <span> label wasn't computing an accessible name,
            // so every nav button read as anonymous. An explicit aria-label guarantees the name
            // (and now the badge's count); aria-current marks the active destination.
            aria-label={row.name}
            aria-current={row.active ? "page" : undefined}
            aria-expanded={row.expanded}
          >
            {body}
          </Button>
        )}
      </Tooltip>
    );
  };
  const badgeTrail = (badge: { value: number; waiting: boolean } | null) => badge && (
    <span className={`aug-nav-badge${badge.waiting ? " aug-nav-badge-waiting" : ""}`}>{formatCount(badge.value)}</span>
  );
  const renderItem = (item: { id: string; icon: string; label: string; blurb?: string; help: string }, className?: string) => {
    const badge = badgeFor(item.id);
    const said = badge ? `${item.label} · ${formatCount(badge.value)} ${badge.noun}` : item.label;
    return navRow(item.id, {
      icon: item.icon,
      label: item.label,
      name: badge ? `${item.label}, ${badge.value} ${badge.noun}` : item.label,
      // Every row says what its page is (audit R9): its "?" line from the GLOSSARY, on hover, open as well as collapsed —
      // after what its Briefing tab said on hover, where it was one.
      tip: [said, item.blurb, item.help].filter(Boolean).join(" — "),
      alwaysTip: true,
      active: (tab === "query-history" || tab === "saved-queries" ? tab : primarySection(tab)) === item.id,
      // the row of the section a reader is inside takes them to its start: an open dashboard back to the dashboards home;
      // Apps chosen from another page opens its list, never the app open last (audit 2026-12-08, A15)
      onClick: () => {
        if (tab === item.id && backToStart) { backToStart(); return; }
        if (item.id === "dashboards" && tab !== item.id && selectedConn) openAppsList(selectedConn);
        onNavigate(item.id as NavTab);
      },
      trailing: <>{badgeTrail(badge)}<span className="aug-nav-help" role="img" aria-label={`What is ${item.label}? ${item.help}`}
        data-testid={`nav-help-${item.id}`}><Icon name="help" size={12} /></span></>,
      className,
      // the same address a shared link to this section carries (`?tab=`, resolved by `resolveDeepLinkTab`)
      href: VALID_TABS.has(item.id as NavTab)
        ? `/?tab=${encodeURIComponent(item.id)}${selectedConn ? `&conn=${encodeURIComponent(selectedConn)}` : ""}` : undefined,
    });
  };

  // Every destination open, its sections listed under its name as a small label, each with its own icon — nothing folded
  // (the user, 2026-11-10: "I dont like the folded sections.. lets have an open one but under labelled sections"). The
  // first destination, Home, is the rail's head and carries no label. Collapsed, the rail is every section's icon, the
  // destinations ruled off from one another; a hover names each.
  // Keep standalone access where a custom profile has no corresponding host.
  const contextual = new Set<string>();
  if (allows("home")) contextual.add("conversations");
  if (allows("home") && allows("inbox") && allows("schedules")) contextual.add("now");
  if (allows("catalog")) { contextual.add("intel-hub"); contextual.add("declared-actions"); }
  if (allows("builder") && allows("home")) contextual.add("memory");
  const renderDestination = (group: typeof profile.sections[number]) => {
    const sections = group.items.flatMap(id => catalog.filter(t => t.id === id && allows(id)));
    if (!sections.length) return null;
    const dest = destinationOf(sections[0].id);
    return <div key={dest?.id} className="aug-nav-section" role="group" aria-label={group.label || "Navigation"} data-destination={dest?.id}>
      {group.label && <div className="aug-nav-group" aria-hidden>{group.label}</div>}
      {/* History inherits the SQL tool grant, including on saved custom profiles. */}
      {sections.flatMap(s => s.id === "builder"
        ? [renderItem(s), ...(destinationOf(s.id)?.sections ?? []).filter(t => t.id === "query-history" || t.id === "saved-queries").map(t => renderItem(t))]
        : [renderItem(s)])}
    </div>;
  };

  return (
    <nav className="aug-sidebar">
      <div className="aug-nav-dests" style={{ flex: 1, minHeight: 0, overflowY: "auto" }}>
        {create}
        {railSections(profile, contextual).map(renderDestination)}
      </div>
      <div className="aug-nav-foot">
        <div className="aug-nav-foot-row">
          {renderItem({ id: "settings", icon: "settings", label: "Settings", help: SETTINGS_HELP })}
          {/* Demo posture is stated, not implied. The hosted demo names a real company, so
              a visitor must be able to see at a glance that the operational figures are
              synthetic — and "Local" was simply wrong there: the backend is a recording. */}
          <div className="aug-fs-xs aug-mono aug-nav-meta" style={{ color: "var(--t3)", padding: "0 14px 0 0", whiteSpace: "nowrap" }}>
            {DEMO_PACK ? "Demo" : null}
          </div>
        </div>
        {DEMO_PACK && (
          <div
            title="These are completed analyses served from a frozen recording. The operational figures are synthetic and are not the financial results of any real company."
            className="aug-fs-xs aug-nav-meta"
            style={{ lineHeight: 1.45, color: "var(--t3)", padding: "4px 14px 0" }}
          >
            Synthetic data · illustrative only
          </div>
        )}
      </div>
    </nav>
  );
}

"use client";

import { useExperience } from "@/lib/profiles";
import { useMe } from "@/lib/useMe";
import { SkeletonRows } from "@/components/ui/motion";

import { useCallback, useEffect, useState } from "react";

import { useVisiblePoll } from "@/lib/useVisiblePoll";
import dynamic from "next/dynamic";

import styles from "./agentops/Ops.module.css";
import { RangePicker } from "@/components/agentops/RangePicker";
import { Button } from "@/components/ui/button";
import { ChromeActions, useInShell } from "@/components/shell/PageChrome";
import { useTimeRange } from "@/components/agentops/useTimeRange";
import { Workspace, type WorkspaceLayer } from "@/components/Workspace";
import { OVERVIEW_LAYER, type AgentOpsLayer } from "@/lib/agentOpsLayers";
import { BUILT_IN_AGENT_KIND, CUSTOM_AGENT_KIND, getConnections, getDepartureSummary, getNeedsHuman, type Connection } from "@/lib/api";
import { askSpotlight } from "@/lib/commandRegistry";
import { Icon as Glyph, type IconName } from "@/components/ui/icon";
import { SelectField } from "@/components/ui/select";
import { useFromAddress } from "@/lib/addressOnce";

// ── Lazy panels — load on first open, then keep mounted (Workspace keep-alive),
// so the live events, a selected trace and an agent detail survive switches.
const loading = () => (
  <div style={{ flex: 1, background: "var(--bg-0)", padding: 16 }}>
    <SkeletonRows rows={6} />
  </div>
);

const FleetOverviewPanel = dynamic(() => import("@/components/FleetOverviewPanel").then(m => ({ default: m.FleetOverviewPanel })), { ssr: false, loading });
const AgenticAgentsPanel = dynamic(() => import("@/components/AgenticAgentsPanel").then(m => ({ default: m.AgenticAgentsPanel })), { ssr: false, loading });
const NeedsHumanPanel    = dynamic(() => import("@/components/NeedsHumanPanel").then(m => ({ default: m.NeedsHumanPanel })),       { ssr: false, loading });
const AutomationsPanel   = dynamic(() => import("@/components/AutomationsPanel").then(m => ({ default: m.AutomationsPanel })),     { ssr: false, loading });
const HubMapPanel        = dynamic(() => import("@/components/agentops/HubMapPanel").then(m => ({ default: m.HubMapPanel })),      { ssr: false, loading });
const ActionCentrePanel  = dynamic(() => import("@/components/operations/ActionCentrePanel").then(m => ({ default: m.ActionCentrePanel })), { ssr: false, loading });
const DeveloperPanel     = dynamic(() => import("@/components/operations/DeveloperPanel").then(m => ({ default: m.DeveloperPanel })),       { ssr: false, loading });
const WorkPanel          = dynamic(() => import("@/components/operations/WorkPanel").then(m => ({ default: m.WorkPanel })),         { ssr: false, loading });
const DeparturesPanel    = dynamic(() => import("@/components/agentops/DeparturesPanel").then(m => ({ default: m.DeparturesPanel })), { ssr: false, loading });

/**
 * This screen's glyphs, by role. The drawings come from the platform icon set
 * (`components/ui/icon.tsx`); this map only says which role each local name means,
 * so the existing call sites and `LAYERS` entries keep working unchanged.
 */
const ROLE: Record<string, IconName> = {
  gauge: "gauge",
  spark: "spark",
  hand: "hand",
  flow: "flow",
  send: "send",
};

function Icon({ name, size = 14, color = "currentColor" }: { name: string; size?: number; color?: string }) {
  return (
    <span style={{ color, display: "inline-flex", flexShrink: 0 }}>
      <Glyph name={ROLE[name] ?? "info"} size={size} />
    </span>
  );
}

// `runs` retired 2026-08-30 (B1). Checked before removal, the same audit the
// automations-tab removal ran: no LEGACY_AGENTIC_LAYER entry maps to it, no URL
// parameter persists this layer, and the command palette routes to the workspace,
// not the tab. Its automation strip was the third surface for automation runs
// (Automations → History and the traces are the others); its phase view — the half
// with no second home — moved to Activity → Phases.
//
// `activity` folded into the Overview 2026-10-13: its Usage became the spend figure's
// calls, the chart's tokens reading and the three token lists; its Phases the deep runs
// by question; its Stream and Traces two folds at the Overview's foot. A link that still
// names it lands on the Overview, and every drill that opened a trace there opens the
// Overview's "Every trace" fold on it. The layer ids live in lib/agentOpsLayers.ts, beside
// what a link naming a gone one resolves to.

// Labels follow docs/GLOSSARY.md — Overview · Roster · Attention · Automations. The
// inner layer stops being "Agents" now that the workspace is called Agent Ops (a workspace
// containing a tab of the same name is the collision the glossary row exists to prevent),
// and "Run graphs" becomes "Runs". The layer IDS are unchanged, so every deep link holds.
const TraceExplorer = dynamic(() => import("@/components/TraceExplorerPanel").then(m => m.TraceExplorerPanel), { ssr: false, loading });
const LAYERS: WorkspaceLayer<AgentOpsLayer>[] = [
  { id: "fleet",     icon: "gauge",    label: "Overview",  blurb: "What's wrong · what's running · what it cost" },
  { id: "agents",    icon: "spark",    label: "Agents",    blurb: "One agent, fully: health, runs, spend, config" },
  { id: "traces", icon: "flow", label: "Traces", blurb: "Inspect runs and evaluate recorded steps" },
  { id: "attention", icon: "hand",     label: "Needs review", blurb: "What needs a human, and for how long" },
  // Moved here from Operations 2026-08-29 (user-decided). An automation IS an agent
  // operating on a schedule — since VA-9b it names the agent it runs as, every step
  // inherits that agent, and its governed writes are attributed to `agent:<id>` rather
  // than to a cron. Filing it under Monitors said the opposite: that it was a metric
  // watch with side effects, next to the agent plane instead of part of it.
  { id: "automations", icon: "gear",   label: "Automations", blurb: "Schedule agent work and review proposals" },
  { id: "workflows", icon: "flow", label: "Workflow studio", blurb: "Test rules, review proposals and build apps from saved checks" },
  // HB-6 — the hub-wide map. The Roster's Map answers "what does THIS agent touch";
  // this layer answers the hub-wide question the roadmap words exactly: every
  // automation on one screen — trigger, destinations, grant, owner, last run, cost,
  // probation state.
  { id: "hub",       icon: "flow",     secondary: true, label: "Automation map",       blurb: "Every automation on one screen — where it sends, what it earned" },
  // HB-2 — the departures ledger: what left the platform, what the departure gate held
  // and why, and the two things a person owes it (a probation mark, an owner's answer).
  { id: "departures", icon: "send",    secondary: true, label: "Outbound deliveries", blurb: "What left, what was held and why — and what needs a person" },
  // The 2027 study's screen 8 — the same estate read by DUTY rather than by agent: what each of
  // the seven duties booked this week, how its runs ended by type, and every principal with what
  // became of its entries. Last in the row, so every layer that was here keeps its place.
  { id: "duties",    icon: "gauge",    secondary: true, label: "Weekly usage",   blurb: "The week by duty: what was booked, what failed and how, what it cost" },
  // Screens 11 and 13: what an action may do on its record, and what an outside agent or a pack
  // author works with. Here rather than as rail rows of their own — the rail keeps every row it
  // had above the fold, and this row scrolls rather than clips.
  { id: "action-centre", icon: "hand", secondary: true, label: "Action permissions", blurb: "Execution limits, standing grants and action history" },
  { id: "developer", icon: "gear",     secondary: true, label: "Developer", blurb: "Packs, doors, service principals, kits and the agent contract" },
];

type Props = {
  workflowStudio?: React.ReactNode;
  layer: AgentOpsLayer;
  /** The connection the Automations layer scopes to — that panel filters by it. */
  connId?: string;
  /** AO-4 — lets the workspace change that connection itself (a picker in its context
   *  bar) instead of sending the reader to the rail. Optional: without it, no picker. */
  onSelectConnection?: (connectionId: string) => void;
  onLayerChange: (l: AgentOpsLayer) => void;
  workspaceId?: string;
  workspaceName?: string;
  onOpenInvestigation?: (invId: string) => void;
  onOpenAutomations?: () => void;
  /** DS-5 — destinations an agent's Map can send a reader to, when the shell has them. */
  onOpenIntegrations?: () => void;
  onOpenConnection?: (connectionId: string) => void;
  /** PX-5 — open the chat already talking to this agent (the agent surface's Chat door). */
  onChatWithAgent?: (agentId: string, connectionId?: string) => void;
  /** Doors out of this workspace for its newer layers, when the shell has them: every run; the
   *  declared actions (Intelligence ▸ Actions); the approval trail (Security & Audit ▸ Approvals);
   *  Settings, where packs are managed. */
  initialTrace?: { runId: string; traceId?: string };
  onOpenRuns?: () => void;
  onOpenDeclaredActions?: () => void;
  onOpenApprovals?: () => void;
  onOpenSettings?: () => void;
};

/**
 * Agentic Ops — ONE surface for the agent estate, merging the former Control
 * Room, Agents and Fleet tabs: what is running, what it did, what it cost,
 * what needs a human, and who the agents are — rendered from stores that
 * already exist and saying plainly what it cannot measure.
 */
export function AgenticOpsWorkspace({
  layer, onLayerChange, workspaceId, workspaceName, workflowStudio,
  connId, onSelectConnection, onOpenInvestigation, onOpenAutomations,
  onOpenIntegrations, onOpenConnection, onChatWithAgent,
  initialTrace, onOpenRuns, onOpenDeclaredActions, onOpenApprovals, onOpenSettings,
}: Props) {
  // Cross-layer focus: a trace opened from the Roster or Departures lands in the
  // Overview's "Every trace" fold, open on it; an agent opened from the Overview lands
  // in the Roster.
  const [traceFocus, setTraceFocus] = useState<{ traceId?: string; runId?: string } | null>(initialTrace ?? null);
  const [agentFocus, setAgentFocus] = useState<{ id: string; kind: typeof BUILT_IN_AGENT_KIND | typeof CUSTOM_AGENT_KIND } | null>(null);
  // `?agent=<built-in agent id>` opens one built-in agent's page on arrival — the chat's budget refusal links to the
  // Responder's this way; `&kind=custom` opens one of the workspace's own agents (Discover links to each, 2026-11-23).
  // Read on arrival and whenever a link names one while this workspace is open (`lib/addressOnce.ts`), then dropped
  // from the address, so a later visit to Agents opens the roster rather than the same agent again.
  useFromAddress(["agent", "kind"], ({ agent: id, kind }) => {
    setAgentFocus({ id, kind: kind === "custom" ? CUSTOM_AGENT_KIND : BUILT_IN_AGENT_KIND });
  });
  // AO-4 — "Open automation" carries its id from every layer; the Automations layer
  // opens that one on arrival rather than the list it is somewhere in.
  const [automationFocus, setAutomationFocus] = useState<string | null>(null);
  // `?automation=<id>` (on `layer=automations`) opens that schedule — Discover links to each, 2026-11-23
  // (cleared first, so a second link to the schedule already focused opens it again)
  useFromAddress(["automation"], ({ automation }) => {
    setAutomationFocus(null);
    window.setTimeout(() => setAutomationFocus(automation), 0);
  });
  const openAutomation = useCallback((automationId?: string) => {
    setAutomationFocus(automationId ?? null);
    onLayerChange("automations");
    onOpenAutomations?.();
  }, [onLayerChange, onOpenAutomations]);
  const openAgent = useCallback((id: string, kind: NonNullable<typeof agentFocus>["kind"] = CUSTOM_AGENT_KIND) => {
    setAgentFocus({ id, kind });
    onLayerChange("agents");
  }, [onLayerChange]);
  // The connections — read once: the picker's options, and the names the Overview's run lists
  // say instead of an id. A failure leaves the picker absent rather than empty, and a run on a
  // connection then reads "connection 8233e4fd" (lib/names.ts), never the bare id.
  const [connections, setConnections] = useState<Connection[] | null>(null);
  useEffect(() => {
    let alive = true;
    getConnections().then(c => { if (alive) setConnections(c); }).catch(() => {});
    return () => { alive = false; };
  }, []);
  const [attention, setAttention] = useState(0);
  const [departuresOwed, setDeparturesOwed] = useState(0);
  // Creating an agent is reachable from EVERY layer, not just the one whose sidebar happens
  // to hold the roster. A counter rather than a boolean: clicking Create while already on
  // the Roster must re-open the flow, and a bool that is already true fires no change.
  const [createSignal, setCreateSignal] = useState(0);
  const { ready, allows } = useExperience();
  const openWorkspaceRuns = ready && allows("recents") ? onOpenRuns : undefined;
  const canWrite = !!useMe()?.permissions.includes("resource.write");
  // ONE window for the whole surface, held here so every layer reads the same one and a
  // brush drawn on the Overview still applies when the reader switches to the Roster. Two
  // independent windows on one page is how two tiles disagree with no visible reason.
  const { range, setKey, setBrush, clearBrush } = useTimeRange();

  // The Attention badge — polled at workspace level so the count is visible
  // from every layer, not only when the Attention panel is open.
  const pollBadges = useCallback(() => {
    getNeedsHuman(1).then(d => setAttention(d.count)).catch(() => {});
    // HB-2 — what the departures ledger still needs from a person, on its layer's badge.
    getDepartureSummary().then(d => setDeparturesOwed(d?.awaiting ?? 0)).catch(() => {});
  }, []);
  useEffect(() => { pollBadges(); }, [pollBadges]);
  // Not while the browser tab is in the background (useVisiblePoll); refreshed on return.
  useVisiblePoll(pollBadges, 20_000);

  // `?create=agent` opens the creation flow on arrival — the command palette's deep link,
  // and a URL anyone can paste. The param is consumed so a refresh does not reopen it.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    if (!canWrite || params.get("create") !== "agent") return;
    params.delete("create");
    const qs = params.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}`);
    onLayerChange("agents");
    setCreateSignal(n => n + 1);
  }, [canWrite, onLayerChange]);

  // A new object every time, so the same trace opened twice still opens its fold and scrolls to it.
  const openAnalysisTrace = useCallback((invId: string) => {
    setTraceFocus({ runId: invId });
    onLayerChange("traces");
  }, [onLayerChange]);

  const inShell = useInShell();
  // `default`, not a hand-rolled blue: `--primary` IS `--blue3`, so the design system's own CTA variant is the blue this
  // asks for — and it brings the hover and focus states an inline `background` would silently drop.
  const createAgent = canWrite && (
    <Button variant="default" size="xs"
      title="Create a custom agent"
      onClick={() => { onLayerChange("agents"); setCreateSignal(n => n + 1); }}
      style={{ whiteSpace: "nowrap", marginLeft: "auto", minHeight: 28 }}>
      <Glyph name="plus" size={14} /> Create agent
    </Button>
  );

  return (
    <Workspace
      layers={layer === "workflows" || !allows("schedules") ? LAYERS : LAYERS.filter(item => item.id !== "workflows")}
      layer={layer}
      onLayerChange={onLayerChange}
      ariaLabel="Agent Ops views" className={styles.ops} tabsClassName={styles.tabs}
      badges={{ attention, departures: departuresOwed }}
      // AO-4 — the "?" opens Spotlight on the arc's own help topic: what the layers are,
      // what each number means, what to do here. Deterministic platform help, not a model call.
      help={() => askSpotlight("help ao")}
      headerControls={(layer === "automations" || layer === "action-centre") && onSelectConnection && connections && connections.length > 0 ? (
        // Only these two layers use the picker. An agent has its own scope, which can differ.
        <label className="aug-fs-xs" style={{ display: "inline-flex", alignItems: "center", gap: 6,
          color: "var(--t2)" }}
          title="Scopes Automations and the Action centre; the Hub and Departures stay hub-wide">
          Connection
          <SelectField variant="soft" value={connId ?? ""} aria-label="Connection"
            onChange={e => onSelectConnection(e.target.value)}>
            {!connId && <option value="">choose…</option>}
            {connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </SelectField>
        </label>
      ) : undefined}
      toolbar={<>
        {layer === "agents" && <RangePicker range={range} onKey={setKey} onClearBrush={clearBrush} />}
        {/* The one action: inside the app, with the page's actions in the title row (2026-11-10, ROADMAP §6 item 64);
            outside it, at the right end of the filter row. */}
        {inShell ? <ChromeActions>{createAgent}</ChromeActions> : createAgent}
      </>}
      renderIcon={(name, size, color) => <Icon name={name} size={size} color={color} />}
      renderLayer={id => {
        if (id === "traces") return (
          <div style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column" }}>
            {(openWorkspaceRuns || traceFocus?.runId) && (
              <div className={styles.traceLinks}>
                {openWorkspaceRuns && <Button size="xs" variant="ghost" onClick={openWorkspaceRuns}>Workspace runs</Button>}
                {traceFocus?.runId && (
                  <Button size="xs" variant="soft" onClick={() => setTraceFocus(null)}>
                    Filtered to one investigation · Show all
                  </Button>
                )}
              </div>
            )}
            <TraceExplorer focusAnalysisId={traceFocus?.runId} focusTraceId={traceFocus?.traceId} />
          </div>
        );
        if (id === "agents") return (
          <AgenticAgentsPanel workspaceId={workspaceId} workspaceName={workspaceName}
            focusAgent={agentFocus} onOpenTrace={openAnalysisTrace} onOpenRuns={openWorkspaceRuns} range={range}
            headerHasCreate={canWrite} createSignal={createSignal}
            // DS-5 — a node on an agent's Map opens the surface that owns it. The chains
            // live one layer over, so that one is a layer switch; the rest belong to the
            // app and are only offered when the shell passes them down.
            onOpenAutomations={openAutomation}
            onOpenIntegrations={onOpenIntegrations}
            onOpenConnection={onOpenConnection}
            onChatWithAgent={onChatWithAgent} />
        );
        if (id === "attention") return (
          <NeedsHumanPanel onOpenInvestigation={onOpenInvestigation}
            // Automations live HERE now, so "Open automation" switches a layer rather
            // than navigating out to Operations — and lands on the one that was clicked.
            onOpenAutomations={openAutomation} />
        );
        if (id === "workflows") return workflowStudio ?? null;
        if (id === "automations") return (
          <AutomationsPanel connId={connId} workspaceId={workspaceId} focusId={automationFocus} />
        );
        if (id === "duties") return (
          <WorkPanel
            onOpenRuns={() => onOpenRuns?.()}
            onOpenDepartures={() => onLayerChange("departures")}
            onOpenOverview={() => onLayerChange(OVERVIEW_LAYER)}
            onOpenAgents={() => onLayerChange("agents")}
            onOpenActionCentre={() => onLayerChange("action-centre")}
            onOpenDeveloper={() => onLayerChange("developer")}
            onOpenHub={() => onLayerChange("hub")} />
        );
        if (id === "action-centre") return (
          <ActionCentrePanel connections={connections ?? []} selectedConn={connId ?? ""}
            onOpenDeclared={() => onOpenDeclaredActions?.()} onOpenApprovals={() => onOpenApprovals?.()} />
        );
        if (id === "developer") return (
          <DeveloperPanel onOpenPacks={() => onOpenSettings?.()} onOpenIntegrations={() => onOpenIntegrations?.()}
            onOpenDeclared={() => onOpenDeclaredActions?.()} />
        );
        if (id === "departures") return (
          // Hub-wide, like the map: every departure the platform recorded, any connection.
          <DeparturesPanel onOpenAutomation={openAutomation}
            onOpenTrace={openAnalysisTrace} />
        );
        if (id === "hub") return (
          // No connId on purpose: this layer IS the hub-wide answer ("every automation
          // on one screen"). Scoping it to the page's selected connection would rebuild
          // the per-connection Automations layer one tab over. The door still takes
          // ?conn_id for callers that want the narrow read.
          <HubMapPanel onOpenAgent={id => openAgent(id)} onOpenAutomation={openAutomation} />
        );
        return (
          <FleetOverviewPanel
            rangeControl={<RangePicker range={range} onKey={setKey} onClearBrush={clearBrush} />}
            range={range} onBrush={setBrush} onClearBrush={clearBrush} connections={connections ?? []}
            onOpenAgent={(id, kind) => openAgent(id, kind)} onOpenTrace={traceId => { setTraceFocus({ traceId }); onLayerChange("traces"); }} />
        );
      }}
    />
  );
}

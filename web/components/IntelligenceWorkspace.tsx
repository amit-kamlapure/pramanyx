"use client";
import { SkeletonRows } from "@/components/ui/motion";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { getCatalogTree } from "@/lib/api";
import { listOntologySchemas, withSchemas } from "@/lib/objectTypes";
import { Workspace, type WorkspaceLayer } from "@/components/Workspace";
import { Icon as Glyph, type IconName } from "@/components/ui/icon";
import { EmptyState as SharedEmptyState } from "@/components/ui/empty-state";
import { MetricDetailHost } from "@/components/brief/MetricDetail";
import { SelectField } from "@/components/ui/select";
import { ScopeMaturity } from "@/components/DatasetProgram";
import { defaultSchema, rememberSchema } from "@/lib/schemaChoice";

// ── Lazy panels ──────────────────────────────────────────────────────────────
// The four perspectives are heavy graph/data views — load each only when its
// layer is first opened, then keep it mounted (see keep-alive note below).
const loading = () => (
  <div style={{ flex: 1, background: "var(--bg-0)", padding: 16 }}>
    <SkeletonRows rows={6} />
  </div>
);

const WorkspaceBriefing = dynamic(() => import("@/components/brief/WorkspaceBriefing").then(m => m.WorkspaceBriefing), { ssr: false, loading });
const BriefingEdition  = dynamic(() => import("@/components/brief/BriefingEdition").then(m => ({ default: m.BriefingEdition })), { ssr: false, loading });
const OntologyPanel    = dynamic(() => import("@/components/OntologyPanel").then(m => ({ default: m.OntologyPanel })),       { ssr: false, loading });
const ProfileLayer     = dynamic(() => import("@/components/ProfileLayer").then(m => ({ default: m.ProfileLayer })),       { ssr: false, loading });
const EvidencePanel    = dynamic(() => import("@/components/EvidencePanel").then(m => ({ default: m.EvidencePanel })),      { ssr: false, loading });
const DeclaredActionsPanel = dynamic(() => import("@/components/DeclaredActionsPanel").then(m => ({ default: m.DeclaredActionsPanel })), { ssr: false, loading });
// Relocated from the former Agents workspace (Agentic Ops merge): the closed
// loop's accumulation is org-wide learning — "what Pramanyx knows", which is this
// section's job — not agent operations.
const MemoryPanel      = dynamic(() => import("@/components/MemoryPanel").then(m => ({ default: m.MemoryPanel })), { ssr: false, loading });
// Arc CT-7 — a person's own dashboards, a tab of their own beside the Briefing.
const BriefingDashboards = dynamic(() => import("@/components/dashboards/BriefingDashboards").then(m => ({ default: m.BriefingDashboards })), { ssr: false, loading });

// Minimal inline icon set — mirrors NavIcon paths used elsewhere in the shell.
/**
 * This screen's glyphs, by role. The drawings come from the platform icon set
 * (`components/ui/icon.tsx`); this map only says which role each local name means,
 * so the existing call sites and `LAYERS` entries keep working unchanged.
 */
const ROLE: Record<string, IconName> = {
  brief: "brief",
  node: "node",
  kgraph: "kgraph",
  layers: "layers",
  process: "process",
  spark: "spark",
  check: "ok",
  memory: "memory",
  gauge: "gauge",
};

function Icon({ name, size = 14, color = "currentColor" }: { name: string; size?: number; color?: string }) {
  return (
    <span style={{ color, display: "inline-flex", flexShrink: 0 }}>
      <Glyph name={ROLE[name] ?? "info"} size={size} />
    </span>
  );
}

export type IntelLayer = "briefing" | "dashboards" | "hub" | "ontology" | "graph" | "evidence" | "memory" | "actions";

const LAYERS: WorkspaceLayer<IntelLayer>[] = [
  { id: "briefing", icon: "brief",   label: "Briefing", blurb: "Cross-domain synthesis" },
  { id: "hub",      icon: "layers",  label: "Profile",  blurb: "Domain knowledge & data profile" },
  { id: "ontology", icon: "node",    label: "Ontology", blurb: "Object model & relationships" },
  { id: "evidence", icon: "check",   label: "Evidence", blurb: "Claim ledger & feedback" },
  { id: "memory",   icon: "memory",  label: "Memory",   blurb: "What the closed loop has learned" },
  { id: "actions",  icon: "spark",   label: "Actions",  blurb: "Declared actions & overlay edits" },
];

// The connection knowledge graph was a layer of its own (Wave C4) until 2026-11-26: it is the Ontology's Relationships now
// (A6; the user: "Yes, fold it"). `graph` stays an address — `?tab=graph`, `&table=` — and lands there.

// Arc CT-7 — the person's dashboards, beside the Briefing: the Briefing is the connection's, a
// dashboard is the person's own. Never for a canvas, which is for questions and deep analysis.
const DASHBOARD_LAYER: WorkspaceLayer<IntelLayer> = { id: "dashboards", icon: "apps", label: "Apps", blurb: "Your apps — the dashboards you keep watching, and custom apps written for you" };

type Props = {
  connectionId: string;
  onInvestigate: (q?: string, mode?: "ask" | "investigate", insightId?: string, agentId?: string, connectionId?: string) => void;
  /** Active layer — controlled by the shell so external nav can deep-link. */
  layer: IntelLayer;
  /** S1 — `?table=` deep link: open the Ontology's Relationships straight onto one entity. */
  initialGraphTable?: string;
  onLayerChange: (l: IntelLayer) => void;
  /** Briefings-enabled connections for the workspace's connection picker, and the
   *  setter to switch the active one. Omitted/short → the picker hides. */
  connections?: { id: string; name: string; schema_name?: string | null }[];
  onConnectionChange?: (connectionId: string) => void;
  /** When set, scope-aware layers (Briefing) reflect this Canvas's curated tables rather
   *  than the whole connection — keeps Briefing consistent with the canvas-scoped Domains. */
  canvasId?: string;
  /** Active workspace — threaded to the Briefing so a workspace-scoped currency/industry
   *  override wins in the backend (override-wins over the app default). */
  workspaceId?: string;
  /** False while the shell is still resolving the workspace and its connections. An empty
   *  state renders only once this is true; before that the screen says it is finding them. */
  contextReady?: boolean;
  /** Drop the layer-tab row. The shell's rail names every layer as a row of its own since the seven destinations
   *  (2026-11-10), so on the main screen the tabs are a second copy of the rail. A Data Canvas embeds this workspace
   *  with no such rail, and keeps them. */
  hideTabs?: boolean;
};

/**
 * Unified, multi-layered Intelligence workspace — a single surface that fans
 * the four formerly-separate views (Ontology / Hub / Domain Intel / Org Intel)
 * into perspective layers over one shared connection context, so one entity
 * is read through several lenses.
 *
 * An *instance* of the generic `<Workspace>` shell: it owns the Intelligence-specific
 * scope (connection + schema pickers, the five panels, the icon set); the shell owns
 * the header chrome, the perspective switcher, and the keep-alive layered body.
 */
export function IntelligenceWorkspace({ connectionId, onInvestigate: startAnalysis, layer, onLayerChange, connections, onConnectionChange, canvasId, workspaceId, initialGraphTable, contextReady = true, hideTabs = false }: Props) {
  // The connection and schema picker belongs to the other layers. Briefing
  // reads the workspace's Catalog selections, independent of the last picker value.
  const [schemas, setSchemas] = useState<string[]>([]);
  const [selectedSchema, setSelectedSchema] = useState<string | null>(null);
  const [resolvedScope, setResolvedScope] = useState<string | null>(null);
  const metaSchema = connections?.find(c => c.id === connectionId)?.schema_name ?? null;
  const needsPicker = layer !== "briefing";
  // A late catalog response used to replace an already interactive Profile and
  // close the selected finding. Mount it only for the current resolved scope.
  const scope = JSON.stringify([workspaceId, connectionId, canvasId, metaSchema]);
  const schemaResolved = resolvedScope === scope;
  useEffect(() => {
    if (!needsPicker) return;
    if (canvasId) { setSchemas([]); setSelectedSchema(null); setResolvedScope(scope); return; }
    if (!connectionId) { setSchemas([]); setSelectedSchema(null); setResolvedScope(null); return; }
    if (metaSchema) {
      setSchemas([metaSchema]); setSelectedSchema(metaSchema); setResolvedScope(scope);
      // The registry names one schema, and an ontology may be built on another the connection holds (the explorer's
      // `ecommerce` beside DuckDB's `main`). Those join the picker behind the instant answer; the selection stays.
      let live = true;
      listOntologySchemas(connectionId)
        .then(found => { if (live) setSchemas(current => withSchemas(current, found)); })
        .catch(() => undefined);   // the picker keeps the registry's schema
      return () => { live = false; };
    }
    let alive = true;
    getCatalogTree()
      .then(tree => {
        if (!alive) return;
        const entry = tree.sections.flatMap(s => s.entries).find(e => e.conn_id === connectionId);
        const names = entry?.schemas.map(s => s.name) ?? [];
        setSchemas(names);
        // TEMP (2026-06-26): "All schemas" removed — each schema is selected individually,
        // so default to the first concrete schema rather than the all-schemas (null) scope —
        // or to the one this person last chose here or in the Semantic Layer.
        setSelectedSchema(defaultSchema(connectionId, names) || (names[0] ?? null));
        setResolvedScope(scope);   // same callback as setSelectedSchema → one batched render
      })
      .catch(() => { if (alive) { setSchemas([]); setSelectedSchema(null); setResolvedScope(scope); } });
    return () => { alive = false; };
  }, [connectionId, canvasId, metaSchema, needsPicker, scope]);
  const schema = selectedSchema ?? undefined;
  // A question handed to the Agent as a deep analysis — the Evidence layer's door and the metric drawer's.
  const askAgent = (q: string, source?: string) => startAnalysis(q, "investigate", undefined, undefined, source);

  // Arc CT-7 — the Dashboards tab, beside the Briefing.
  const withDashboard = !canvasId;
  // A link to the Dashboards tab where there is none opens the Briefing instead of an empty pane.
  useEffect(() => {
    if (layer === "dashboards" && !withDashboard) onLayerChange("briefing");
  }, [layer, withDashboard, onLayerChange]);

  const layers = LAYERS.flatMap(l => (l.id === "briefing" && withDashboard ? [l, DASHBOARD_LAYER] : [l]));

  // A6 — the Graph page is the Ontology's Relationships: a link to it (or a reload of a table open there, whose address
  // keeps `?table=`) asks the Ontology for Relationships on that table, once per arrival, and the layer becomes the
  // Ontology's, so the rail and the address say where it is.
  const [graphAsk, setGraphAsk] = useState<{ n: number; table?: string } | null>(
    layer === "graph" || (layer === "ontology" && initialGraphTable) ? { n: 1, table: initialGraphTable } : null);
  const [arrivedAt, setArrivedAt] = useState(layer);
  if (arrivedAt !== layer) {
    setArrivedAt(layer);
    if (layer === "graph") setGraphAsk(a => ({ n: (a?.n ?? 0) + 1, table: initialGraphTable }));
  }
  useEffect(() => {
    if (layer === "graph") onLayerChange("ontology");
  }, [layer, onLayerChange]);
  const shownLayer: IntelLayer = layer === "graph" ? "ontology" : layer;

  const showConnPicker = needsPicker && !canvasId && !!onConnectionChange && (connections?.length ?? 0) > 1;
  const showSchema = needsPicker && schemaResolved && !canvasId && schemas.length > 1;
  // The exploration principles: the scope's maturity, beside the picker that chose it.
  // not on the dashboards, whose room is the dashboard's (the user, 2026-11-18); the Catalog says a dataset's maturity in full
  const showMaturity = !canvasId && !!connectionId && schemaResolved && layer === "hub";

  const headerControls = (showConnPicker || showSchema || showMaturity) ? (
    <>
      {/* Connection picker — lists only briefings-enabled connections (Catalog opt-in). */}
      {showConnPicker && (
        <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span className="aug-label">Connection</span>
          <SelectField variant="soft"
            value={connectionId}
            onChange={e => onConnectionChange?.(e.target.value)}
            aria-label="Connection"
            style={{ cursor: "pointer",
                                  maxWidth: 200 }}
          >
            {connections!.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </SelectField>
        </label>
      )}

      {showSchema && (
        <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span className="aug-label">Schema</span>
          <SelectField
            value={selectedSchema ?? ""}
            onChange={e => {
              setSelectedSchema(e.target.value || null);
              rememberSchema(connectionId, e.target.value);
            }}
            aria-label="Schema scope"
            style={{ cursor: "pointer" }}
          >
            {/* TEMP (2026-06-26): "All schemas" option removed — select each schema individually. */}
            {schemas.map(s => <option key={s} value={s}>{s}</option>)}
          </SelectField>
        </label>
      )}
      {showMaturity && <ScopeMaturity connId={connectionId} schema={selectedSchema} />}
    </>
  ) : undefined;

  return (
    <Workspace
      layers={layers}
      layer={shownLayer}
      onLayerChange={onLayerChange}
      ariaLabel="Intelligence layers"
      hideTabs={hideTabs}
      renderIcon={(name, size, color) => <Icon name={name} size={size} color={color} />}
      headerControls={headerControls}
      renderLayer={id => {
        if (id === "briefing") {
          if (canvasId) return <BriefingEdition connectionId={connectionId} workspaceId={workspaceId}
            canvasId={canvasId} onDeepAnalysis={askAgent} />;
          if (!contextReady) return <SharedEmptyState icon="brief" title="Finding your workspace…" />;
          return <WorkspaceBriefing workspaceId={workspaceId} connections={connections ?? []}
            onDeepAnalysis={askAgent} />;
        }
        if (id === "dashboards") return (
          <MetricDetailHost connectionId={connectionId} schema={schema} workspaceId={workspaceId}
            pageKey={`cockpit:${connectionId}:${schema ?? ""}`} onAskWhy={askAgent}>
            <BriefingDashboards connectionId={connectionId} schema={schema} />
          </MetricDetailHost>
        );
        if (id === "ontology") return <OntologyPanel connectionId={connectionId} onInvestigate={q => startAnalysis(q)} schema={schema}
          relationships={graphAsk} />;
        if (id === "hub") {
          if (!canvasId && !connectionId && contextReady) return <SharedEmptyState icon="brief" title="Choose a connection" />;
          if (!contextReady || !schemaResolved) return <SharedEmptyState icon="brief" title="Finding your data…" />;
          return <ProfileLayer key={scope} connectionId={connectionId} canvasId={canvasId} schema={schema} workspaceId={workspaceId} />;
        }
        if (id === "evidence") return <EvidencePanel connectionId={connectionId} canvasId={canvasId} onInvestigate={askAgent} />;
        if (id === "memory")   return <MemoryPanel connId={connectionId} />;
        return <DeclaredActionsPanel connectionId={connectionId} />; // "actions"
      }}
    />
  );
}

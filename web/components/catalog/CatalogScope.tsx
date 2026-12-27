"use client";

/**
 * One catalog — or one schema of it — redone to `pramanyx-v2/CLARITY.md` (2026-10-12, the approved
 * `design-mockups/catalog.html` frame 2): a header line (name · what it is · its state · Ask about it · Tools ▾), then
 * Overview · Tables · Diagram · Docs · Settings. The Overview opens on four figures, what needs a person (only when
 * something does), rows by table beside what the platform knows, then the tables. The Diagram — the tables and the
 * joins between them — is a tab at schema scope and on a one-schema connection (2026-10-14: #610 had moved it into
 * Tools ▾, and the user read that as removed).
 *
 * Nothing the old panels did is gone: testing and removing the connection, Volumes and Permissions sit in Tools ▾;
 * the Briefings switch, the dataset program (layers, budget), a connector's sync and files in Settings; a schema's
 * profile in Tools ▾ as a tab of its own; the compiled schema documents in Docs. Reads on open are the
 * old ones plus two GETs over stores — the metrics and the ontology — never a warehouse query, never a model call; the
 * search index's status comes from the screen, which reads it once.
 */
import { useEffect, useMemo, useState } from "react";

import { Card, Chip, Empty, Figure, Figures, HBars, MUTED, NUM, NeedsRow, ONE_LINE, Page, ROW, ToActOn } from "@/components/clarity/kit";
import {
  BriefingsToggle, ConnectorActions, FilterBox, PAIR, PanelHead, SchemaDocs, ShareBars, StateChip, TablesList, ToolsMenu, readsKey,
  hasConnectorActions, useFavorite, type ToolItem,
} from "@/components/catalog/CatalogTools";
import { PermissionsPanel, VolumesPanel } from "@/components/catalog/MetastorePanels";
import { ConnectionProgram, SchemaProgram } from "@/components/DatasetProgram";
import { ERDiagram } from "@/components/ERDiagram";
import { ExplorationBadge } from "@/components/ExplorationBadge";
import { SchemaShape } from "@/components/SchemaShape";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Pending } from "@/components/ui/motion";
import { Loading } from "@/components/ui/states";
import { TabStrip } from "@/components/ui/tab-strip";
import { ChromeToolbar, useInShell } from "@/components/shell/PageChrome";
import {
  deleteConnectionSchema, getMetrics, getOntology,
  type CatalogEntry, type CatalogSchemaInfo, type CatalogTableInfo, type Connection, type DatasetsView,
  type KnowledgeStatus, type Metric, type OntologyGraph, type RichSchema,
} from "@/lib/api";
import {
  duplicateWords, itemKey, scopeSummary, unsearchable, whatItIs, type Duplicate, type ScopeSummary, type ScopeTable,
} from "@/lib/catalogSummary";
import { readDiscoverItems, type DiscoverUse } from "@/lib/discover";
import { compactNumber, countNoun, formatCount, formatTimestamp, formatTimestampWithOffset } from "@/lib/format";
import { dayWords } from "@/lib/home";
import { useRichSchema } from "@/lib/schema-context";
import { bare, schemaOf } from "@/lib/tableName";
import { askConfirm } from "@/components/ui/confirm";
import { toast } from "@/components/ui/toast";

import dynamic from "next/dynamic";
import { useExperience } from "@/lib/profiles";

const SourceContext = dynamic(() => import("@/components/ProfileLayer").then(m => m.ProfileLayer), {ssr:false});
const SourceActions = dynamic(() => import("@/components/DeclaredActionsPanel").then(m => m.DeclaredActionsPanel), {ssr:false});

type Tab = "overview" | "tables" | "docs" | "settings" | "diagram" | "profile" | "volumes" | "permissions";

const TAB_WORD: Record<Tab, string> = {
  overview: "Overview", tables: "Tables", docs: "Docs", settings: "Settings", diagram: "Diagram", profile: "Profile",
  volumes: "Volumes", permissions: "Permissions",
};

export function CatalogScope({ entry, schema, view, conn, dups, status, label, onOpenTable, onOpenSchema, onOpenCatalog,
  onProgramChanged, onAsk, onTest, testing, testResult, onDelete, onRemoved, onOpenDocuments }: {
  entry: CatalogEntry;
  /** One schema of the catalog; the whole catalog when absent. */
  schema?: CatalogSchemaInfo;
  view: DatasetsView | null | undefined;
  conn?: Connection;
  dups: Duplicate[];
  /** The search index's status, read once by the screen; null — the read failed. */
  status: KnowledgeStatus | null | undefined;
  label: (connType: string) => string;
  onOpenTable: (schema: string, table: CatalogTableInfo) => void;
  onOpenSchema: (schema: CatalogSchemaInfo) => void;
  onOpenCatalog: (connId: string) => void;
  onProgramChanged: () => void;
  onAsk?: (question: string) => void;
  onTest?: () => void;
  testing?: boolean;
  /** What the last Test said: whether it answers, and the server's sentence — the reason, and query history's readiness. */
  testResult?: { ok: boolean; message: string; checked_at?: string };
  onDelete?: () => void;
  onRemoved?: () => void;
  onOpenDocuments?: () => void;
}) {
  const connId = entry.conn_id;
  const {allows} = useExperience();
  const [context, setContext] = useState(false);
  const [actions, setActions] = useState(false);
  const [tab, setTab] = useState<Tab>("overview");
  const inShell = useInShell();
  const [metrics, setMetrics] = useState<Metric[] | null | undefined>(undefined);
  const [graphs, setGraphs] = useState<OntologyGraph[] | null | undefined>(undefined);
  const fav = useFavorite(schema ? itemKey.schema(connId, schema.name) : itemKey.catalog(connId));

  const schemaNames = (schema ? [schema.name] : entry.schemas.map(s => s.name)).join("\u0000");
  useEffect(() => {
    let alive = true;
    setMetrics(undefined);
    getMetrics(connId).then(m => { if (alive) setMetrics(m); }).catch(() => { if (alive) setMetrics(null); });
    return () => { alive = false; };
  }, [connId]);
  useEffect(() => {
    let alive = true;
    const names = schemaNames ? schemaNames.split("\u0000") : [];
    setGraphs(undefined);
    // Each schema's ontology as built — a read never builds; one not built is left out, and none built says so.
    Promise.all(names.map(s => getOntology(connId, s).catch(() => null))).then(gs => {
      if (!alive) return;
      const got = gs.filter((g): g is OntologyGraph => !!g);
      setGraphs(names.length && !got.length ? null : got);
    });
    return () => { alive = false; };
  }, [connId, schemaNames]);

  const summary = useMemo(() => scopeSummary({ entry, schema: schema?.name, view, metrics, ontology: graphs }),
    [entry, schema?.name, view, metrics, graphs]);
  const copy = dups.find(d => d.copy.id === connId && (!schema || d.copy.schemas.includes(schema.name)));
  const original = dups.find(d => d.of.id === connId && (!schema || d.of.schemas.includes(schema.name)));
  const docs = unsearchable(status).filter(g => g.connId === connId && (!schema || g.schemas.includes(schema.name)));
  const real = !entry.builtin && connId !== "samples";
  const multi = !schema && entry.schemas.length > 1;
  const name = schema ? schema.name : entry.name;
  const canRemoveSchema = !!schema && !!onRemoved && schema.name.toLowerCase() !== "main";

  const tools: ToolItem[] = [
    { label: "Test connection", onSelect: () => onTest?.(), hidden: !!schema || !real || !conn || !onTest, testId: "tool-test" },
    { label: "Sync and files", onSelect: () => setTab("settings"), hidden: !!schema || !real || !hasConnectorActions(entry.conn_type) },
    { label: "Profile", onSelect: () => setTab("profile"), hidden: !schema, title: "Each column's empty share, distinct values and shape" },
    { label: "Volumes", onSelect: () => setTab("volumes"), hidden: !!schema, title: "Files kept under this catalog" },
    { label: "Permissions", onSelect: () => setTab("permissions"), hidden: !!schema, title: "Which workspaces can read this catalog" },
    { label: fav.on ? "Remove from favorites" : "Add to favorites", onSelect: fav.toggle, apart: true },
    { label: "Remove connection…", onSelect: () => onDelete?.(), danger: true, apart: true, hidden: !!schema || !real || !conn || !onDelete },
    { label: "Remove schema…", danger: true, apart: true, hidden: !canRemoveSchema, onSelect: async () => {
      if (!schema) return;
      if (!(await askConfirm({ title: `Remove the entire “${schema.name}” schema from the workspace?`, confirm: "Remove", destructive: true,
        body: `This drops all ${schema.tables.length} table(s), their files, and this dataset's saved intelligence (profile and exploration). It cannot be undone.` }))) return;
      try { await deleteConnectionSchema(connId, schema.name); onRemoved?.(); }
      catch (e) { toast.error("The schema was not removed", { description: (e as Error).message }); }
    } },
  ];

  // The diagram is a view in the strip, not a tool: at schema scope, and at a one-schema connection, which IS its
  // schema (the user, 2026-10-14 — #610 had put it behind Tools ▾, and a view behind a menu reads as removed).
  const diagramSchema = schema ?? (entry.schemas.length === 1 ? entry.schemas[0] : undefined);
  const tabs: Tab[] = ["overview", "tables", ...(diagramSchema ? ["diagram" as const] : []),
    ...(real ? ["docs" as const] : []), "settings",
    ...((["profile", "volumes", "permissions"] as const).filter(t => t === tab))];

  const unavailable = !schema && (entry.read === "failed" || entry.read === "reading");
  const scopeTabs = tabs.map(t => ({ id: t, label: t === "tables" && !unavailable ? `Tables · ${formatCount(summary.tables.length)}` : TAB_WORD[t] }));
  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden", background: "var(--bg-0)" }}>
      <PanelHead testId="catalog-scope-head" crumbs={schema ? [entry.name] : undefined} name={name}
        what={schema ? countNoun(schema.tables.length, "table") : whatItIs(entry, label, copy?.of.name)}
        chips={<>
          <StateChip s={summary.state} percent={summary.explored?.percent} />
          {testing ? <Chip>testing…</Chip>
            : testResult?.ok === true ? <Chip tone="up" title={testResult.message}>✓ connection works</Chip>
            : testResult?.ok === false ? <Chip tone="down" title={testResult.message}>✗ connection failed</Chip> : null}
        </>}
        actions={<>
          {onAsk && (
            <Button variant="secondary" size="xs" onClick={() => onAsk(schema
              ? `Tell me about the ${schema.name} schema in ${entry.name}` : `Tell me about ${entry.name}`)}>
              Ask about it
            </Button>
          )}
          <ToolsMenu items={tools} />
        </>} />
      {/* the views: inside the app, the shell's toolbar row (2026-11-10, ROADMAP §6 item 64) */}
      {inShell
        ? <ChromeToolbar><TabStrip label={`${name} views`} value={tab} onChange={setTab} className="aug-layer-tabs" tabs={scopeTabs} /></ChromeToolbar>
        : <TabStrip label={`${name} views`} value={tab} onChange={setTab} style={{ padding: "0 14px", flexShrink: 0 }} tabs={scopeTabs} />}

      {tab === "volumes" ? <VolumesPanel catalogId={connId} />
        : tab === "permissions" ? <PermissionsPanel key={connId} catalogId={connId} onChanged={onRemoved} />
        : tab === "profile" && schema ? (
          <div style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column", overflow: "hidden" }}>
            <SchemaShape connectionId={connId} schemaTables={schema.tables.map(t => t.name)} />
          </div>
        )
        : tab === "diagram" && diagramSchema ? <SchemaDiagram connId={connId} schema={diagramSchema} engine={entry.conn_type} />
        : (
          <Page testId={`catalog-scope-${tab}`}>
            {unavailable && (tab === "overview" || tab === "tables") && (
              entry.read === "reading" ? <Loading what="tables" /> :
                <Card label="Tables unavailable">
                  {real && conn && onTest
                    ? <Button size="xs" variant="outline" onClick={() => setTab("settings")}>Check connection</Button>
                    : <Empty>Refresh the catalog to try again.</Empty>}
                </Card>
            )}
            {tab === "overview" && !unavailable && allows("schedules") &&
              <a href={"/?" + new URLSearchParams({tab:"schedules",from:"catalog",conn:connId})}>Review refresh schedules for this source</a>}
            {tab === "overview" && !unavailable && allows("intel-hub") &&
              <details onToggle={e => setContext(e.currentTarget.open)} style={{paddingBlock:10}}>
                <summary style={{cursor:"pointer"}}>Review currency, calendar and business context</summary>
                {context && <SourceContext connectionId={connId} schema={schema?.name} />}
              </details>}
            {tab === "overview" && !unavailable && allows("declared-actions") &&
              <details onToggle={e => setActions(e.currentTarget.open)} style={{paddingBlock:10}}>
                <summary style={{cursor:"pointer"}}>What can change here and who approves it?</summary>
                {actions && <SourceActions connectionId={connId} />}
              </details>}
            {tab === "overview" && !unavailable && (
              <Overview summary={summary} metricsRead={metrics} multi={multi}
                needs={[
                  copy && (
                    <NeedsRow key="copy" testId="needs-listed-twice" title={duplicateWords(copy)}
                      detail={`counted once in every figure${summary.explored?.percent != null ? ` · this copy is ${summary.explored.percent}% explored` : ""}`}
                      actions={<Button size="xs" variant="secondary" onClick={() => onOpenCatalog(copy.of.id)}>Compare</Button>} />
                  ),
                  original && (
                    <NeedsRow key="original" testId="needs-listed-twice"
                      title={`Its ${countNoun(original.tables, "table")} are also listed under ${original.copy.name}`}
                      detail="the same table names and row counts, read by a second connection"
                      actions={<Button size="xs" variant="secondary" onClick={() => onOpenCatalog(original.copy.id)}>Compare</Button>} />
                  ),
                  ...docs.map(g => (
                    <NeedsRow key="docs" testId="needs-unsearchable"
                      title={`${countNoun(g.documents, "document")} for it can't be searched`}
                      detail={`registered, but ${formatCount(g.missing)} of ${formatCount(g.claimed)} parts are missing from the search index`}
                      actions={real ? <Button size="xs" variant="ghost" onClick={() => setTab("docs")}>See them</Button> : undefined} />
                  )),
                  summary.waiting.length > 0 && (
                    <NeedsRow key="layers" testId="needs-layer"
                      title={summary.waiting.length === 1 ? "1 dataset waits for its layer"
                        : `${formatCount(summary.waiting.length)} datasets wait for their layers`}
                      detail={`${summary.waiting.join(", ")} — questions start once a person sets a layer`}
                      actions={<Button size="xs" variant="secondary" onClick={() => setTab("settings")}>Set it</Button>} />
                  ),
                  summary.held && (
                    <NeedsRow key="held" title="Exploration is held" detail={summary.held}
                      actions={<Button size="xs" variant="ghost" onClick={() => setTab("settings")}>Settings</Button>} />
                  ),
                  summary.budgetSpent && (
                    <NeedsRow key="budget" title="This month's exploration budget is spent" detail={summary.budgetSpent}
                      actions={<Button size="xs" variant="ghost" onClick={() => setTab("settings")}>Settings</Button>} />
                  ),
                ].filter(Boolean)}
                onOpen={t => onOpenTable(t.schema, { name: t.name, row_count: t.rows })}
                onAll={() => setTab("tables")} />
            )}
            {tab === "tables" && !unavailable && (
              <TablesTab summary={summary} schemas={multi ? entry.schemas : []} connId={connId}
                onOpen={t => onOpenTable(t.schema, { name: t.name, row_count: t.rows })} onOpenSchema={onOpenSchema} />
            )}
            {tab === "docs" && (
              <Card label="Schema documents" right="compiled by the platform" testId="catalog-scope-docs">
                <SchemaDocs connId={connId} name={name} schema={schema?.name} onOpenDocuments={onOpenDocuments} />
              </Card>
            )}
            {tab === "settings" && (
              schema ? (
                <Card label="Layer and analysis" testId="catalog-schema-settings"
                  right={connId !== "samples" ? <ExplorationBadge connectionId={connId} className="pl-0 mt-0" /> : undefined}>
                  <SchemaProgram connId={connId} ds={view?.schemas.find(s => s.name === schema.name)} view={view ?? null}
                    onChanged={onProgramChanged} />
                  {!view && <Empty>{view === null ? "Its datasets could not be read." : "Reading its datasets…"}</Empty>}
                </Card>
              ) : (
                <>
                  {real && conn && (
                    <Card label="Connection" testId="catalog-settings-connection">
                      <div style={ROW}>
                        {onTest && <Button variant="secondary" size="xs" onClick={onTest} disabled={testing}>
                          {testing ? "Testing…" : "Test connection"}</Button>}
                        {testResult?.ok === true && <Chip tone="up">✓ connection works</Chip>}
                        {testResult?.ok === false && <Chip tone="down">✗ connection failed</Chip>}
                        {onDelete && <Button variant="destructive" size="xs" onClick={onDelete} style={{ marginLeft: "auto" }}>
                          Remove connection…</Button>}
                      </div>
                      {!testing && testResult?.message && (
                        <p className="aug-fs-sm" data-testid="catalog-test-message" role="status"
                          style={{ margin: "6px 0 0", color: testResult.ok ? "var(--t2)" : "var(--red4)", whiteSpace: "pre-wrap" }}>
                          {testResult.checked_at && <>Checked {formatTimestampWithOffset(testResult.checked_at)} · </>}{testResult.message}
                        </p>
                      )}
                    </Card>
                  )}
                  {connId !== "samples" && (
                    <Card label="Briefing" testId="catalog-settings-briefing"><BriefingsToggle connId={connId} /></Card>
                  )}
                  {connId !== "samples" && (
                    <section aria-label="Exploration" data-testid="catalog-settings-exploration"
                      style={{ background: "var(--bg-2)", border: "1px solid var(--card-edge)", borderRadius: "var(--r3)", overflow: "hidden" }}>
                      <ConnectionProgram connId={connId} view={view ?? null} onChanged={onProgramChanged} />
                      <ExplorationBadge connectionId={connId} className="pb-3" />
                      {!view && <div style={{ padding: "0 16px 12px" }}>
                        <Empty>{view === null ? "Its datasets could not be read." : "Reading its datasets…"}</Empty></div>}
                    </section>
                  )}
                  {real && hasConnectorActions(entry.conn_type) && (
                    <Card label="Sync and files" testId="catalog-settings-connector">
                      <ConnectorActions connId={connId} connType={entry.conn_type} />
                    </Card>
                  )}
                </>
              )
            )}
          </Page>
        )}
    </div>
  );
}

// ── The Overview ──────────────────────────────────────────────────────────────────────────────────────────────────

const OVERVIEW_ROWS = 12;

function Overview({ summary: s, metricsRead, multi, needs, onOpen, onAll }: {
  summary: ScopeSummary;
  metricsRead: Metric[] | null | undefined;
  multi: boolean;
  needs: React.ReactNode[];
  onOpen: (t: ScopeTable) => void;
  onAll: () => void;
}) {
  const counted = s.tables.filter(t => t.rows != null);
  const last = s.lastRun;
  return (
    <>
      <Figures testId="catalog-scope-figures">
        <Figure label="Tables" value={formatCount(s.tables.length)} testId="fig-scope-tables"
          sub={s.stages || (s.state.word === "reading…" ? "reading…" : s.state.word === "not read" ? "its maturity could not be read" : "")} />
        <Figure label="Rows" value={s.rows == null ? "—" : compactNumber(s.rows)} testId="fig-scope-rows"
          sub={s.rows == null ? (s.tables.length ? "not counted" : "no table")
            : `${formatCount(s.rows)} in all${s.uncounted ? ` · ${formatCount(s.uncounted)} not counted` : ""}`} />
        <Figure label="Metrics" value={s.metrics == null ? "—" : formatCount(s.metrics)} testId="fig-scope-metrics"
          title="Approved metrics that read it"
          sub={metricsRead === undefined ? "reading…" : s.metrics == null ? "could not be read"
            : !s.metrics ? "no approved metric reads it"
            : s.newest ? `approved · newest ${s.newest.grain} ${dayWords(s.newest.through)}` : "approved · none watched yet"} />
        <Figure label="Last explored" value={last ? dayWords(last.at) : "—"} testId="fig-scope-explored"
          title={last ? formatTimestamp(last.at) : undefined}
          sub={last ? `${countNoun(last.newFindings, "new finding")} · ${last.outcome === "complete"
            ? (last.failures ? `${countNoun(last.failures, "failure")}` : "nothing failed") : `the run ${last.outcome}`}`
            : s.state.word === "reading…" ? "reading…" : "not explored yet"} />
      </Figures>

      {/* The one "Needs you" list counts these (`waiting_pages/install.py`, the same rule) and opens the Catalog;
          here they are with the buttons that settle them (audit R9). */}
      <ToActOn testId="catalog-scope-to-look-at" title="To look at" right={countNoun(needs.length, "item")}>{needs}</ToActOn>

      <div style={PAIR}>
        <Card label="Rows by table" testId="catalog-scope-rows" style={{ flex: "1 1 340px" }}
          right={s.uncounted ? `${formatCount(s.uncounted)} not counted` : "by rows"}>
          {counted.length ? (
            <HBars bars={counted.slice(0, 10).map(t => ({
              key: t.key, name: <span style={{ fontFamily: "var(--font-mono)" }}>{t.name}</span>,
              meta: t.object?.words ?? (multi ? t.schema : undefined), value: t.rows as number,
              shown: compactNumber(t.rows as number), tip: `${t.schema}.${t.name}: ${formatCount(t.rows)} rows`,
            }))} />
          ) : <Empty>None of its tables carries a row count.</Empty>}
          {counted.length > 10 && <div className="aug-fs-xs" style={{ ...MUTED, marginTop: 8 }}>
            {`and ${countNoun(counted.length - 10, "smaller table")}`}</div>}
        </Card>
        <Card label="What the platform knows" testId="catalog-scope-knows" style={{ flex: "1 1 340px" }}>
          <ShareBars rows={s.knows} />
          {s.newest && (
            <div className="aug-fs-xs" style={{ ...MUTED, marginTop: 10 }}>
              {`Newest ${s.newest.grain}: ${dayWords(s.newest.through)} · read ${formatTimestamp(s.newest.readAt, "short")}`}
            </div>
          )}
        </Card>
      </div>

      <Card label={countNoun(s.tables.length, "table")} right="by rows" testId="catalog-scope-tables">
        <TablesList tables={s.tables.slice(0, OVERVIEW_ROWS)} onOpen={onOpen} showSchema={multi} />
        {s.tables.length > OVERVIEW_ROWS && (
          <div style={{ ...ROW, paddingTop: 8 }}>
            <Button variant="ghost" size="xs" onClick={onAll}>{`All ${formatCount(s.tables.length)} tables`}</Button>
          </div>
        )}
      </Card>
    </>
  );
}

// ── Tables: a filter column of schemas, the list beside it ───────────────────────────────────────────────────────

function TablesTab({ summary, schemas, onOpen, onOpenSchema, connId }: {
  summary: ScopeSummary; schemas: CatalogSchemaInfo[]; onOpen: (t: ScopeTable) => void;
  onOpenSchema: (s: CatalogSchemaInfo) => void; connId?: string;
}) {
  const [filter, setFilter] = useState("");
  const [only, setOnly] = useState<string | null>(null);
  // D5: the most read this month first, read from the audited statements (Discover's `sort=use`), never guessed
  const [byUse, setByUse] = useState(false);
  const [reads, setReads] = useState<{ by: Record<string, DiscoverUse | null | undefined>; said: string[] } | null>(null);
  useEffect(() => {
    if (!byUse || !connId || reads) return;
    readDiscoverItems({ kind: "table", connectionId: connId, sort: "use", limit: 200 })
      .then(r => setReads({ by: Object.fromEntries(r.items.map(i => [readsKey(String(i.detail.schema ?? ""), i.name), i.use])),
        said: r.use_said ?? [] }))
      .catch(e => setReads({ by: {}, said: [String((e as Error)?.message ?? e)] }));
  }, [byUse, connId, reads]);
  const q = filter.toLowerCase();
  const shown = summary.tables.filter(t => (!only || t.schema === only)
    && (!q || t.name.toLowerCase().includes(q) || (t.object?.words.toLowerCase().includes(q) ?? false)));
  const count = (t: ScopeTable) => reads?.by[readsKey(t.schema, t.name)]?.count ?? 0;
  const list = byUse && reads ? [...shown].sort((a, b) => count(b) - count(a)) : shown;
  const max = Math.max(1, ...schemas.map(s => s.tables.length));
  const chosen = schemas.find(s => s.name === only);
  const listCard = (
    <Card label={list.length === summary.tables.length ? countNoun(list.length, "table") : `${formatCount(list.length)} of ${formatCount(summary.tables.length)} tables`}
      right={
        <span style={{ display: "inline-flex", gap: 8, alignItems: "center" }}>
          {connId && (
            <SelectField bespoke aria-label="Sort the tables" value={byUse ? "use" : "rows"} onChange={e => setByUse(e.target.value === "use")}>
              <option value="rows">By rows</option>
              <option value="use">Most read this month</option>
            </SelectField>
          )}
          <FilterBox value={filter} onChange={setFilter} placeholder="Filter tables…" width={200} />
        </span>} testId="catalog-tables-tab"
      style={{ flex: "1 1 480px" }}>
      {list.length ? <TablesList tables={list} onOpen={onOpen} showSchema={schemas.length > 1} reads={byUse ? reads?.by ?? {} : undefined} />
        : <Empty>{q ? "No table matches that filter." : "No tables."}</Empty>}
      {byUse && (reads?.said.length ?? 0) > 0 && (
        <p className="aug-fs-xs" style={{ ...MUTED, margin: "8px 0 0" }} data-testid="catalog-reads-said">{reads!.said.join(" ")}</p>
      )}
    </Card>
  );
  if (schemas.length < 2) return listCard;
  return (
    <div style={PAIR}>
      <Card label="Schemas" testId="catalog-tables-schemas" style={{ flex: "0 1 230px" }}>
        {[{ name: null as string | null, n: summary.tables.length }, ...schemas.map(s => ({ name: s.name as string | null, n: s.tables.length }))]
          .map((row, i) => {
            const on = only === row.name;
            return (
              <Button key={row.name ?? "\u0000all"} variant="plain" onClick={() => setOnly(row.name)} aria-pressed={on}
                style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) auto", gap: "3px 8px", width: "100%", height: "auto",
                  padding: "6px 8px", margin: 0, textAlign: "left", fontWeight: 400, borderRadius: "var(--r2)",
                  background: on ? "var(--blue1)" : undefined, ...(i ? {} : { marginBottom: 4 }) }}>
                <span className="aug-fs-chrome" style={{ ...ONE_LINE, color: "var(--t1)" }}>{row.name ?? "All schemas"}</span>
                <span className="aug-fs-xs" style={{ ...MUTED, ...NUM }}>{formatCount(row.n)}</span>
                {row.name && (
                  <span aria-hidden style={{ gridColumn: "1 / span 2", display: "block", height: 6, borderRadius: 3, background: "var(--bg-3)" }}>
                    <i style={{ display: "block", height: "100%", borderRadius: 3, width: `${(row.n / max) * 100}%`,
                      background: on ? "var(--blue3)" : "var(--chart-deemph)" }} />
                  </span>
                )}
              </Button>
            );
          })}
        {chosen && (
          <div style={{ paddingTop: 8, marginTop: 6 }}>
            <Button variant="secondary" size="xs" onClick={() => onOpenSchema(chosen)}>{`Open ${chosen.name}`}</Button>
          </div>
        )}
      </Card>
      {listCard}
    </div>
  );
}

// ── A schema's diagram ────────────────────────────────────────────────────────────────────────────────────────────

/** The schema's tables and their joins, from the one rich-schema read the catalog shares. The rich schema names tables
 *  fully qualified while the tree lists bare names, so they are matched on the bare name within this schema. */
function SchemaDiagram({ connId, schema, engine }: { connId: string; schema: CatalogSchemaInfo; engine: string }) {
  // The default catalog response may contain only the connection’s first schema.
  const scopedRead = ["duckdb", "postgres", "bigquery", "local_upload"].includes(engine);
  const { schema: full, loading, error } = useRichSchema(connId, scopedRead ? schema.name : undefined);
  const scoped = useMemo<RichSchema | null>(() => {
    if (!full) return null;
    const allowed = new Set(schema.tables.map(t => bare(t.name)));
    const inSchema = (n: string) => {
      const s = schemaOf(n);
      return (!s || s === schema.name.toLowerCase()) && allowed.has(bare(n));
    };
    return {
      tables: full.tables.filter(t => inSchema(t.name)),
      joins: full.joins.filter(j => inSchema(j.t1) && inSchema(j.t2)),
      isolated: full.isolated?.filter(n => inSchema(n)) ?? [],
      warnings: full.warnings ?? [],
    };
  }, [full, schema]);
  if (loading) return <div style={{ ...ROW, justifyContent: "center", flex: 1 }}><Pending /><Loading what="the diagram" inline /></div>;
  if (error || !scoped) return <div style={{ padding: "16px 22px" }}><Empty>{error ? "The diagram could not be read." : "No diagram for this schema."}</Empty></div>;
  return <div style={{ flex: 1, minHeight: 0, overflow: "hidden" }}><ERDiagram schema={scoped} /></div>;
}

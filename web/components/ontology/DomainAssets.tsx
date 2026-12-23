"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { SelectField } from "@/components/ui/select";
import { Loading } from "@/components/ui/states";
import { Textarea } from "@/components/ui/textarea";
import { createMetric, createUserAgent, fastApiError, getCatalogTree, type CatalogEntry } from "@/lib/api";
import { OTHER, placeInDiscoverArea, readDiscoverArea, type DiscoverAreaPage, type DiscoverItem } from "@/lib/discover";
import { useExperience } from "@/lib/profiles";
import { useSearchVisibility } from "@/lib/searchVisibility";
import { getActiveWorkspace } from "@/lib/workspace";
import { Field, errorText } from "./authoring";
import { DomainAssetPicker } from "./DomainAssetPicker";

interface Props {
  connectionId: string;
  domain: string;
  mode: "agent" | "metric" | "asset";
  onSaved: (kind: Asset["kind"]) => void;
  onCancel: () => void;
}
type Asset = Pick<DiscoverItem, "kind" | "id" | "name">;
const stack = { display: "flex", flexDirection: "column", gap: 12, minWidth: 0 } as const;

export function DomainAssets(props: Props) {
  const { connectionId, domain, mode, onCancel } = props;
  const access = useSearchVisibility();
  const { ready, error, workspace } = useExperience();
  const transport = getActiveWorkspace();
  const workspaceId = transport || workspace || undefined;
  const blocked = !ready ? error || "Checking permissions…"
    : workspace && transport && workspace !== transport ? "The workspace changed. Reopen this domain."
    : !access.write ? "You need write access to add assets."
    : !access.can("ontology") || !access.can("discover") || (mode !== "asset" && !access.kind(mode))
      ? "Your profile does not allow this action."
    : !connectionId.trim() || connectionId === "*" || !domain.trim() || domain === OTHER || domain.startsWith("suggested:")
      ? "Choose a connection and a declared business domain."
    : "";
  return <section className="aug-fs-sm" data-testid="domain-assets" style={{ ...stack, overflowWrap: "anywhere" }}>
    <h2 className="aug-fs-h2" style={{ margin: 0 }}>
      {mode === "asset" ? "Add an existing asset" : mode === "agent" ? "Create an agent" : "Create a metric"}
    </h2>
    {blocked ? <>
      <span role="status">{blocked}</span>
      <Button variant="outline" onClick={onCancel}>Cancel</Button>
    </> : <ScopedPanel key={JSON.stringify([access.key, workspaceId, connectionId, domain, mode])}
      {...props} workspaceId={workspaceId} />}
  </section>;
}

function ScopedPanel({ connectionId, domain, mode, workspaceId, onSaved, onCancel }: Props & { workspaceId?: string }) {
  const { org } = useExperience();
  const [page, setPage] = useState<DiscoverAreaPage>();
  const [problem, setProblem] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<Asset>();
  const active = useRef(false);
  const transport = useRef(getActiveWorkspace());
  useEffect(() => {
    active.current = true;
    let live = true;
    readDiscoverArea(domain, connectionId, workspaceId, true).then(p => {
      if (!live) return;
      if (!p || p.area.id !== domain || !p.area.connections.includes(connectionId)) {
        setProblem("This domain is unavailable on the selected connection.");
      } else setPage(p);
    }).catch(e => { if (live) setProblem(errorText(e)); });
    return () => { live = false; active.current = false; };
  }, [connectionId, domain, workspaceId, attempt]);

  // Creating and placing are separate writes. Once creation returns, the only
  // available retry uses the returned identity, even after a lost placement receipt.
  async function save(resolve: () => Promise<Asset>) {
    if (busy) return;
    setBusy(true);
    setProblem("");
    let item: Asset;
    try {
      const current = () => active.current && getActiveWorkspace() === transport.current;
      if (!current()) throw new Error("The workspace changed. Reopen this domain.");
      item = await resolve();
      if (mode !== "asset") setCreated(item);
      if (!current()) throw new Error("The workspace changed before assignment.");
      const area = await placeInDiscoverArea({ kind: item.kind, id: item.id }, domain, workspaceId);
      if (area !== domain) throw new Error("The server did not confirm assignment to this domain.");
    } catch (e) {
      const message = errorText(e);
      // createUserAgent returns the raw response body for refusals.
      try { setProblem(fastApiError(JSON.parse(message), message)); }
      catch { setProblem(message); }
      setBusy(false);
      return;
    }
    if (active.current && getActiveWorkspace() === transport.current) onSaved(item.kind);
  }

  // New agents belong to the organisation. Discover permits their owner
  // or a curator of this area to place them. New metrics can be owned by the author.
  const ownsAgent = !!page?.you && page.you.toLowerCase() === org?.replace(/^user:/, "").toLowerCase();
  return <>
    {!page && !problem && <Loading inline what="domain permissions" />}
    {page && <>
      <span style={{ color: "var(--t2)" }}>Domain · {page.area.name}</span>
      {created ? <>
        <span role="status">Created {created.kind} “{created.name}”. {busy ? "Adding it to the domain…" : `Assignment to ${page.area.name} is unconfirmed.`}</span>
        {!busy && <Button onClick={() => save(async () => created)}>Retry assignment</Button>}
      </> : mode === "asset" ?
        <DomainAssetPicker page={page} connectionId={connectionId} workspaceId={workspaceId} busy={busy}
          onPick={item => save(async () => item)} />
        : mode === "agent" && !page.can_curate && !ownsAgent ?
          <span role="status">A domain contact or administrator can add a new organisation agent here.</span>
        : <CreationForm mode={mode} connectionId={connectionId} workspaceId={workspaceId}
            owner={page.you} busy={busy} save={save} />}
    </>}
    {problem && <span role="alert" style={{ color: "var(--red4)" }}>{problem}</span>}
    {!page && problem && <Button onClick={() => { setProblem(""); setAttempt(n => n + 1); }}>Retry</Button>}
    <Button variant="outline" disabled={busy} onClick={onCancel}>{created ? "Close" : "Cancel"}</Button>
  </>;
}

function CreationForm({ mode, connectionId, workspaceId, owner, busy, save }: {
  mode: "agent" | "metric"; connectionId: string; workspaceId?: string; owner: string; busy: boolean;
  save: (create: () => Promise<Asset>) => void;
}) {
  const catalog = useSearchVisibility().can("catalog");
  const [entry, setEntry] = useState<CatalogEntry>();
  const [notice, setNotice] = useState("");
  const [schema, setSchema] = useState("");
  const [source, setSource] = useState("");
  const [writing, setWriting] = useState<"parts" | "sql">("parts");
  useEffect(() => {
    if (!catalog) return;
    let live = true;
    getCatalogTree(workspaceId).then(tree => {
      if (!live) return;
      const found = tree.sections.flatMap(s => s.entries).find(e => e.conn_id === connectionId);
      if (!found || found.read === "failed" || found.read === "reading") setNotice("The catalog is unavailable for this connection.");
      else {
        setEntry(found);
        if (found.read === "earlier") setNotice("Showing the last available catalog.");
      }
    }).catch(e => { if (live) setNotice(errorText(e)); });
    return () => { live = false; };
  }, [catalog, connectionId, workspaceId]);

  const agent = mode === "agent";
  const schemas = entry?.schemas ?? [];
  const reading = catalog && !entry && !notice;
  const tables = [...new Set(schemas.filter(s => !schema || s.name === schema)
    .flatMap(s => s.tables.map(t => [s.name, t.name].filter(Boolean).join("."))))];
  const parts = writing === "parts";

  async function create(data: FormData): Promise<Asset> {
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const name = text("name");
    if (agent) {
      if (!text("instructions")) throw new Error("Enter instructions for this agent.");
      const made = await createUserAgent({ name, purpose: text("purpose"), instructions: text("instructions"),
        connection_id: connectionId, schema_scope: schema });
      return { kind: "agent", id: made.id, name: made.name };
    }
    if (!parts && !text("sql")) throw new Error("Enter a SQL statement.");
    const made = await createMetric({
      connection: connectionId, schema_name: schema || null, name, label: text("label"), unit: text("unit") || null,
      source: parts ? source.trim() : null, measure: parts ? text("measure") : null, sql: parts ? "" : text("sql"),
      tables: parts ? [source.trim()] : text("tables").split(",").map(t => t.trim()).filter(Boolean),
      filters: parts ? text("filters").split("\n").map(f => f.trim()).filter(Boolean) : [],
      dimensions: [], owner: owner || null, caveats: null, target_value: null, warning_threshold: null,
      critical_threshold: null, target_period: null, benchmark_source: null, freshness_sla: null, freshness_check_sql: null,
      quality_tests: [], lineage: [], wrong_usage_examples: [], approved_by: null, approved_at: null,
    });
    return { kind: "metric", id: `${connectionId}/${made.name}`, name: made.label || made.name };
  }

  return <form inert={busy} aria-busy={busy} style={{ ...stack, flexShrink: 0 }} onSubmit={e => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    save(() => create(data));
  }}>
    <Field label="Name" hint={agent ? undefined : "Use lowercase words joined by underscores."}>
      <Input name="name" aria-label="Name" required pattern={agent ? ".*\\S.*" : "[a-z0-9]+(_[a-z0-9]+)*"}
        maxLength={agent ? 120 : undefined} placeholder={agent ? "Returns analyst" : "return_count"} />
    </Field>
    {notice && <span role="status">{notice}</span>}
    {reading ? <Loading inline what="schemas" /> : schemas.length > 0 ? <Field label="Schema">
      <SelectField aria-label="Schema" value={schema} onChange={e => { setSchema(e.target.value); setSource(""); }}>
        <option value="">{agent ? "All schemas on this connection" : "Infer from the statement"}</option>
        {[...new Set(schemas.map(s => s.name).filter(Boolean))].map(s => <option key={s} value={s}>{s}</option>)}
      </SelectField>
    </Field> : agent && <span>Scope includes all schemas on this connection.</span>}
    {agent ? <>
      <Field label="Purpose (optional)"><Input name="purpose" maxLength={240} /></Field>
      <Field label="Instructions">
        <Textarea name="instructions" required rows={5} maxLength={8000} placeholder="What should this agent do and what should it avoid?" />
      </Field>
    </> : <>
      <Field label="Label"><Input required name="label" pattern=".*\S.*" placeholder="Number of returns" /></Field>
      <Segmented label="Calculation" value={writing} onChange={setWriting}
        options={[{ value: "parts", label: "Parts" }, { value: "sql", label: "SQL statement" }]} />
      {parts ? <>
        <Field label="Source table">
          {reading || tables.length ? <SelectField aria-label="Source table" disabled={reading} value={source} onChange={e => setSource(e.target.value)}>
            <option value="">Choose a table</option>
            {tables.map(t => <option key={t} value={t}>{t}</option>)}
          </SelectField> : <Input required value={source} onChange={e => setSource(e.target.value)} placeholder="sales.returns" />}
        </Field>
        <Field label="Measure"><Input name="measure" required pattern=".*\S.*" placeholder="COUNT(*)" /></Field>
        <Field label="Filters (optional)" hint="One condition per line."><Textarea aria-label="Filters (optional)" name="filters" rows={2} /></Field>
      </> : <>
        <Field label="SQL statement" hint="Return one row with the metric’s value.">
          <Textarea name="sql" aria-label="SQL statement" required rows={5} placeholder="SELECT COUNT(*) FROM sales.returns" />
        </Field>
        <Field label="Tables read" hint="Separate table names with commas."><Input name="tables" aria-label="Tables read" /></Field>
      </>}
      <Field label="Unit (optional)"><Input name="unit" placeholder="orders" /></Field>
      <span className="aug-fs-xs" style={{ color: "var(--t2)" }}>
        {owner && `Owner · ${owner}. `}Placement covers this metric name across all datasets on this connection.
      </span>
    </>}
    <Button type="submit" disabled={busy || reading || (!agent && parts && !source.trim())}>
      {busy ? "Creating…" : `Create and add ${mode}`}
    </Button>
  </form>;
}

"use client";

import { useEffect, useRef, useState } from "react";
import { Card, Chip, MUTED, ROW } from "@/components/clarity/kit";
import { ReviewDialog } from "@/components/catalog/Fabric";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { type Connection, getCatalogTree } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { useExperience } from "@/lib/profiles";
import type { Installed, Manifest } from "./ConnectorMarketplace";

type Definition = {
  connector: Manifest; equals: string;
  app: { title: string; guidance: string; layout: string };
};
type Check = { value: string; actual: string; expected: string; passed: boolean };
type Package = { package: Definition; fingerprint: string; evaluation: Check[] };
type Proposal = { manifest: Manifest; fingerprint: string; columns: number; types: string[] };
type Test = { ticket: string; schema: string; checks: string[] };
export type BundleState = {
  definition: Definition; fingerprint: string; evaluation: Check[]; intact: boolean;
  value: string | null; approval: number | null; rejection: number | null; decision: string; runs: number[];
};
export type Task = { kind: "generate" | "import" } | { kind: "export" | "app"; item: Installed };
type Props = {
  task: Task; sources: Connection[]; admin: boolean;
  request: <T>(path: string, body?: object) => Promise<T>;
  close: () => void; reload: (message?: string) => Promise<void>;
};

const grid = "grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(min(190px,100%),1fr))]";
const field = "grid gap-1 text-xs text-[var(--t2)]";
const actions = { generate: "Generate connector", import: "Import package", export: "Build package", app: "Review app" };

function Summary({ pack }: { pack: Package }) {
  const { app, equals, connector } = pack.package;
  return <div className="grid gap-2 border-y border-[var(--b1)] py-3">
    <div style={ROW}>
      <strong>{app.title}</strong><Chip tone="accent">{app.layout === "decision" ? "Decision first" : "Evidence first"}</Chip>
      <span style={MUTED} title={pack.fingerprint}>SHA-256 · {pack.fingerprint.slice(0, 12)}</span>
    </div>
    <p>{app.guidance}</p>
    <p>Reread {connector.table}.{connector.column} → compare {connector.field} with <strong>{equals}</strong> → send matches to your review inbox.</p>
    <div style={ROW}>
      <strong>Evaluation</strong>
      {pack.evaluation.map((c, i) => <span key={i}>
        <Chip tone={c.passed ? "up" : "down"}>{c.passed ? "Pass" : "Fail"}</Chip> {c.value} → {c.actual}
      </span>)}
    </div>
  </div>;
}

export function CapabilityBundle({ task, sources, admin, request, close, reload }: Props) {
  const { canWrite } = useExperience();
  const [item, setItem] = useState("item" in task ? task.item : undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [evidence, setEvidence] = useState(false);
  const [conn, setConn] = useState("");
  const [tables, setTables] = useState<string[]>([]);
  const [table, setTable] = useState("");
  const [subject, setSubject] = useState("Customer");
  const [term, setTerm] = useState("");
  const [proposal, setProposal] = useState<Proposal>();
  const [record, setRecord] = useState("");
  const [name, setName] = useState("");
  const [test, setTest] = useState<Test>();
  const [title, setTitle] = useState("");
  const [guidance, setGuidance] = useState("");
  const [layout, setLayout] = useState("decision");
  const [equals, setEquals] = useState("");
  const [clear, setClear] = useState("");
  const [pack, setPack] = useState<Package>();
  const [raw, setRaw] = useState("");
  const picker = useRef<HTMLInputElement>(null);
  const mounted = useRef(true);
  const generate = task.kind === "generate";
  const m = proposal?.manifest ?? pack?.package.connector;
  const latest = item?.grants[item.grants.length - 1].manifest;
  const state = item?.bundle;
  const choices = sources.filter(c => m ? c.conn_type === m.engine : ["sqlite", "duckdb", "postgres", "local_upload"].includes(c.conn_type));

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    if (!generate || !conn) return;
    let active = true;
    getCatalogTree().then(tree => {
      if (!active) return;
      const found = tree.sections.flatMap(s => s.entries).find(entry => entry.conn_id === conn);
      const options = found?.schemas.flatMap(s => s.tables.map(t => s.name + "." + t.name)) ?? [];
      setTables(options);
      if (!options.length) setError("No tables available yet. Reopen the connection to retry.");
    }).catch(() => { if (active) setError("Could not load tables. Check access and retry."); });
    return () => { active = false; };
  }, [conn, generate]);

  async function run(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try { await fn(); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  function download() {
    if (!pack) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(pack.package, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "fabric-" + pack.fingerprint.slice(0, 12) + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const trial = {
    conn_id: conn, name: name.trim(), external_id: record.trim(), portable: !!pack,
    document: JSON.stringify(pack?.package ?? proposal?.manifest), fingerprint: pack?.fingerprint ?? proposal?.fingerprint,
  };
  const connection = <label className={field}>Connection
    <SelectField aria-label="Connection" value={conn} disabled={busy} onChange={e => {
      setConn(e.target.value); setTable(""); setTables([]); setTest(undefined); setError("");
    }}>
      <option value="">{choices.length ? "Choose connection" : "No matching connection here"}</option>
      {choices.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
    </SelectField>
  </label>;

  function input(label: string, value: string, change: (v: string) => void, max = 100, placeholder = "") {
    return <label className={field}>{label}
      <Input aria-label={label} value={value} maxLength={max} placeholder={placeholder}
        onChange={e => { change(e.target.value); setTest(undefined); setError(""); }} />
    </label>;
  }

  return <fieldset disabled={busy} className="grid min-w-0 gap-3 text-sm [overflow-wrap:anywhere]">
    <Card label={actions[task.kind]} right={<Button size="sm" variant="secondary" onClick={() => task.kind === "app" ? void reload() : close()}>Back to marketplace</Button>}>
      <div className="grid gap-3">
        {generate && !m && <>
          <p style={MUTED}>The local schema planner looks for an ID and a matching field among visible columns. It reads metadata only.</p>
          <div className={grid}>
            {connection}
            <label className={field}>Source table
              <SelectField aria-label="Source table" value={table} disabled={busy || !tables.length} onChange={e => setTable(e.target.value)}>
                <option value="">Choose table</option>
                {tables.map(t => <option key={t} value={t}>{t}</option>)}
              </SelectField>
            </label>
            {input("Business object", subject, setSubject, 50)}
            {input("Business field", term, setTerm, 80, "Country")}
          </div>
          <div><Button disabled={!table || !term.trim() || !subject.trim()} onClick={() => run(async () => {
            setProposal(await request<Proposal>("/generate", { conn_id: conn, table, subject, field: term }));
          })}>Inspect schema and generate</Button></div>
        </>}

        {task.kind === "import" && !pack && <>
          <p style={MUTED}>Choose a Fabric review package or paste its JSON. Inspection checks both decisions in memory. No source is connected.</p>
          <Textarea aria-label="Package JSON" value={raw} rows={7} maxLength={16384} onChange={e => setRaw(e.target.value)} />
          <input hidden type="file" ref={picker} accept=".json,application/json" onChange={e => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void run(async () => {
              if (file.size > 65536) throw new Error("Package too large.");
              setRaw(await file.text());
            });
          }} />
          <div style={ROW}>
            <Button variant="secondary" onClick={() => picker.current?.click()}>Choose package file</Button>
            <Button disabled={!raw.trim()} onClick={() => run(async () => setPack(await request<Package>("/packages/inspect", { document: raw })))}>Inspect package</Button>
          </div>
        </>}

        {task.kind === "export" && item && latest && !pack && <>
          <p>Package {latest.table}.{latest.column} as {latest.object_type} · {latest.field}. A matching value opens a private inbox review.</p>
          <div className={grid}>
            {input("Review when equal to", equals, setEquals)}
            {input("Clear test value", clear, setClear)}
            {input("App title", title, setTitle, 80)}
            <label className={field}>App layout
              <SelectField aria-label="App layout" value={layout} disabled={busy} onChange={e => setLayout(e.target.value)}>
                <option value="decision">Decision first</option><option value="evidence">Evidence first</option>
              </SelectField>
            </label>
          </div>
          {input("Reviewer guidance", guidance, setGuidance, 240)}
          <p style={MUTED}>The file includes your text, rule and test values. Leave out sensitive information. No credentials, grants, source readings or record IDs travel with it.</p>
          <div><Button disabled={![title, guidance, equals, clear].every(s => s.trim())} onClick={() => run(async () => {
            setPack(await request<Package>("/packages/" + item.id + "/export", {
              revision: item.revision, equals, clear, app: { title, guidance, layout },
            }));
          })}>Build and evaluate</Button></div>
        </>}
        {pack && <Summary pack={pack} />}
        {pack && task.kind === "export" && <>
          <p style={MUTED}>Only definitions travel. Switch workspace and import this file to choose a new record and grant access.</p>
          <div style={ROW}>
            <Button onClick={download}>Download package</Button>
            <Button variant="secondary" onClick={() => setPack(undefined)}>Edit package</Button>
          </div>
        </>}

        {m && task.kind !== "export" && <>
          {proposal && <div style={ROW}>
            <Chip tone="accent">Local schema planner</Chip>
            <span>{sources.find(c => c.id === conn)?.name} · {proposal.columns} visible columns</span>
            <span style={MUTED} title={proposal.fingerprint}>SHA-256 · {proposal.fingerprint.slice(0, 12)}</span>
          </div>}
          <div>
            <strong>{m.table}</strong> · key {m.key}{proposal && " (" + proposal.types[0] + ")"} · {m.column}{proposal && " (" + proposal.types[1] + ")"} → {m.object_type} · {m.field}
            <p style={MUTED}>Read this key and one field. Verify by rereading. Optional checks every 30 seconds while listening in an open review. No source writes or background delivery.</p>
          </div>
          <details><summary className="cursor-pointer">Connector manifest</summary>
            <pre className="mt-2 whitespace-pre-wrap text-xs">{JSON.stringify(m, null, 2)}</pre>
          </details>
          {pack && <strong>Fresh grant required · Choose a connection and confirm this record as the object in this workspace.</strong>}
          <div className={grid}>
            {pack && connection}
            {input("Record ID", record, setRecord)}
            {input("Review name", name, setName, 90)}
          </div>
          <p style={MUTED}>Allow two read-only checks for this record. An isolated process compares the results without credentials. No review is saved during testing.</p>
          <div style={ROW}>
            <Button variant={test ? "secondary" : "default"} disabled={!conn || !record.trim() || !name.trim()} onClick={() => run(async () => {
              setTest(undefined);
              setTest(await request<Test>("/test", trial));
            })}>Test in isolation</Button>
            <Button variant="secondary" onClick={() => { setPack(undefined); setProposal(undefined); setTest(undefined); setError(""); setConn(""); setTable(""); setTables([]); setRecord(""); setName(""); }}>Start over</Button>
          </div>
          {test && <>
            <div style={ROW}><strong>Passed · {test.schema}</strong>{test.checks.map(check => <Chip key={check} tone="up">{check}</Chip>)}</div>
            <p>Administrator approval grants read access for {m.key} = {record.trim()}. The test expires in 10 minutes.</p>
            {admin ? <div><Button onClick={() => run(async () => {
              const saved = await request<Installed>("/approve", { ...trial, ticket: test.ticket, confirm: true });
              if (mounted.current) await reload("Approved and installed · " + saved.name);
            })}>{pack ? "Confirm link, grant and install package" : "Approve and install connector"}</Button></div> :
              <span>Ask an organization administrator to test and approve this mapping in their personal session.</span>}
          </>}
        </>}

        {task.kind === "app" && state && item && latest && <>
          <div style={ROW}>
            <strong>{item.name}</strong>
            <span style={MUTED}>{sources.find(c => c.id === item.conn_id)?.name} · {latest.table} · {latest.key} = {item.external_id} · Revision {item.revision}</span>
            <Chip tone="up">Administrator approved</Chip>
          </div>
          <div className="flex flex-col gap-3">
            <Summary pack={{ package: state.definition, fingerprint: state.fingerprint, evaluation: state.evaluation }} />
            <div className={state.definition.app.layout === "decision" ? "order-first" : ""} style={ROW}>
              <strong>{latest.field} · {state.value ?? "Withheld"}</strong>
              <Chip tone={state.approval ? "up" : "accent"}>{state.approval ? "Approved at revision " + state.approval : state.rejection ? "Rejected at revision " + state.rejection : state.decision}</Chip>
              <span style={MUTED}>{state.runs.length ? "Last workflow run · revision " + state.runs[state.runs.length - 1] : "Initial reading"}</span>
            </div>
          </div>
          {!state.intact && <p role="alert">This review changed. Inspect the evidence before reinstalling the package.</p>}
          <div style={ROW}>
            {canWrite && state.intact && <Button onClick={() => run(async () => {
              setItem(await request<Installed>("/packages/" + item.id + "/run", { revision: item.revision, conn_id: item.conn_id }));
            })}>Run workflow</Button>}
            <Button variant="secondary" onClick={() => setEvidence(true)}>Review evidence</Button>
            {canWrite && state.intact && state.decision === "Review required" && !state.approval && !state.rejection &&
              <Button variant="secondary" onClick={() => run(async () => {
                const response = await fetch(getApiBase() + "/catalog/fabric/reviews/" + item.id, {
                  method: "POST", headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ op: "approve", revision: item.revision }),
                });
                if (!response.ok) throw new Error("Unable to approve. Reload and check the current evidence.");
                const view = await response.json();
                setItem({ ...item, revision: view.revision, bundle: { ...state, approval: view.approval } });
              })}>Approve review</Button>}
          </div>
          {evidence && <ReviewDialog initialId={item.id} close={() => setEvidence(false)} />}
        </>}
        {busy && <p role="status">Checking…</p>}
        {error && <p role="alert" className="text-[var(--red4)]">{error}</p>}
      </div>
    </Card>
  </fieldset>;
}

"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { SelectField } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { type Connection, getConnections } from "@/lib/api";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { installWorkspaceHeader, setActiveWorkspace } from "@/lib/workspace";
import { SourceHandoff } from "./SourceHandoff";
import { IncrementalPipeline } from "./IncrementalPipeline";
import { LakehouseSql } from "./LakehouseSql";

if (typeof window !== "undefined") installAuthFetch(getApiBase());

export default function PipelinesPage() {
  const router = useRouter();
  const [connections, setConnections] = useState<Connection[]>([]);
  const [chosen, choose] = useState("");
  const [message, setMessage] = useState("Loading connections…");
  const [busy, setBusy] = useState(false);
  const [ingest, setIngest] = useState(false);
  const source = connections.find(c => c.id === chosen);
  const engine = source?.conn_type;
  useEffect(() => {
    let live = true;
    installWorkspaceHeader();
    const params = new URLSearchParams(window.location.search);
    const ws = params.get("workspace_id") || localStorage.getItem("pramanyx_last_workspace");
    setActiveWorkspace(ws);
    getConnections().then((all) => {
      if (!live) return;
      const supported = all.filter(c => ["duckdb", "postgres", "mssql", "trino", "local_upload"].includes(c.conn_type));
      const asked = params.get("conn");
      setIngest(params.get("view") === "ingest");
      setConnections(supported);
      // An explicit source must never open a different connection's saved jobs.
      choose(asked !== null
        ? supported.find(c => c.id === asked)?.id ?? ""
        : supported.find(c => params.get("view") === "sql" && c.conn_type === "trino")?.id ?? supported.find(c => c.conn_type !== "local_upload")?.id ?? supported[0]?.id ?? "");
      setMessage(supported.length ? "" : "Upload a file in Catalog or connect a supported database.");
    }).catch(() => { if (live) setMessage("Connections unavailable. Reload to retry."); });
    return () => { live = false; setActiveWorkspace(null); };
  }, []);

  function switchView(next: boolean) {
    setIngest(next);
    const url = new URL(window.location.href);
    url.searchParams.set("view", next ? "ingest" : "sql");
    if (chosen) url.searchParams.set("conn", chosen);
    window.history.replaceState(null, "", url);
  }

  return <main className="aug-fs-sm" style={{ height: "100dvh", overflow: "auto", background: "var(--bg-0)" }}>
    <div className="grid gap-6 mx-auto" style={{ maxWidth: 1024, padding: "36px 5%" }}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{engine === "trino" && !ingest ? "Lakehouse SQL" : "Incremental pipelines"}</h1>
        <Button variant="ghost" disabled={!chosen} onClick={() => router.push("/automations?conn=" + encodeURIComponent(chosen))}>Schedules and automations</Button>
      </div>
      <p style={{ color: "var(--t2)" }}>{engine === "trino" && !ingest
        ? "Query one Iceberg or Delta Lake table in read-only mode."
        : engine === "local_upload" ? "Compare file replacements by key. Upload the complete table each time."
        : "Stream new rows or track inserts, updates and deletes with change data capture (CDC). Each batch saves its output and checkpoint together. The source stays read-only."}</p>
      {message || <>
        <div className="grid gap-2">
          <label htmlFor="connection">Connection</label>
          <SelectField id="connection" aria-label="Connection" disabled={busy} value={chosen} onChange={e => {
            const id = e.target.value;
            choose(id);
            const link = new URL(window.location.href);
            link.searchParams.set("conn", id);
            window.history.replaceState(null, "", link);
          }}>
            {!chosen && <option value="" disabled>Choose a connection</option>}
            {connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </SelectField>
          {!chosen && <p role="status">The requested connection is unavailable or unsupported for pipelines in this workspace. Choose a source to continue.</p>}
        </div>
        {source?.conn_type === "postgres" && chosen !== "mydb" && <SourceHandoff key={chosen} source={source} busy={busy} />}
        {engine === "trino" && <div className="flex gap-2 flex-wrap">
          <Button variant={ingest ? "secondary" : "default"} disabled={busy} aria-pressed={!ingest} onClick={() => switchView(false)}>Lakehouse SQL</Button>
          <Button variant={ingest ? "default" : "secondary"} disabled={busy} aria-pressed={ingest} onClick={() => switchView(true)}>Managed ingestion</Button>
        </div>}
        {chosen && (engine === "trino" && !ingest
          ? <LakehouseSql key={chosen} conn={chosen} busy={busy} setBusy={setBusy} />
          : <IncrementalPipeline key={chosen} conn={chosen} engine={engine} busy={busy} setBusy={setBusy} />)}
      </>}
    </div>
  </main>;
}

"use client";
import { useRouteConnection } from "@/components/shell/routeConnection";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { SelectField } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { type Connection, getConnections } from "@/lib/api";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { SourceHandoff } from "./SourceHandoff";
import { IncrementalPipeline } from "./IncrementalPipeline";
import { DailyProduct } from "./DailyProduct";
import { LakehouseSql } from "./LakehouseSql";

if (typeof window !== "undefined") installAuthFetch(getApiBase());

export default function PipelinesPage() {
  const router = useRouter();
  const [connections, setConnections] = useState<Connection[]>([]);
  const [chosen, choose] = useState("");
  const [message, setMessage] = useState("Loading connections…");
  const [busy, setBusy] = useState(false);
  const [product, setProduct] = useState(false);
  const [ingest, setIngest] = useState(false);
  const source = connections.find(c => c.id === chosen);
  const engine = source?.conn_type;
  const products = engine === "duckdb" && product;
  useRouteConnection(chosen);
  useEffect(() => {
    let live = true;
    const params = new URLSearchParams(window.location.search);
    getConnections().then((all) => {
      if (!live) return;
      const supported = all.filter(c => ["duckdb", "postgres", "mssql", "trino", "local_upload"].includes(c.conn_type));
      const asked = params.get("conn");
      setProduct(params.get("view") === "products");
      setIngest(params.get("view") === "ingest");
      setConnections(supported);
      // An explicit source must never open a different connection's saved jobs.
      choose(asked !== null
        ? supported.find(c => c.id === asked)?.id ?? ""
        : supported.find(c => params.get("view") === "sql" && c.conn_type === "trino")?.id ?? supported.find(c => c.conn_type !== "local_upload")?.id ?? supported[0]?.id ?? "");
      setMessage(supported.length ? "" : "Upload a file in Catalog or connect a supported database.");
    }).catch(() => { if (live) setMessage("Connections unavailable. Reload to retry."); });
    return () => { live = false; };
  }, []);

  function viewProducts(show: boolean) {
    setProduct(show);
    const url = new URL(window.location.href);
    url.searchParams.set("view", show ? "products" : "ingest");
    url.searchParams.set("conn", chosen);
    url.searchParams.delete("pipeline");
    window.history.replaceState(null, "", url);
  }

  function switchView(next: boolean) {
    setIngest(next);
    const url = new URL(window.location.href);
    url.searchParams.set("view", next ? "ingest" : "sql");
    if (chosen) url.searchParams.set("conn", chosen);
    window.history.replaceState(null, "", url);
  }

  function openSchedules() {
    const workspace = new URLSearchParams(window.location.search).get("workspace_id");
    router.push("/?" + new URLSearchParams({
      tab: "schedules", from: "pipelines", conn: chosen,
      ...(products && {view: "products"}),
      ...(workspace && {workspace_id: workspace}),
    }));
  }

  return <main className="aug-fs-sm" style={{ height: "var(--route-height, 100dvh)", overflow: "auto", background: "var(--bg-0)" }}>
    <div className="grid gap-5" style={{ gridTemplateColumns: "minmax(0, 1fr)", padding: "18px 20px" }}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold">{products ? "Daily revenue products" : engine === "trino" && !ingest ? "Lakehouse SQL" : "Incremental pipelines"}</h1>
        <Button variant="ghost" disabled={!chosen} onClick={openSchedules}>All schedules</Button>
      </div>
      <p style={{ color: "var(--t2)" }}>{products ? "Preview · Save a source snapshot, check the join and publish one total per day. Available for local DuckDB files."
        : engine === "trino" && !ingest
        ? "Query one Iceberg or Delta Lake table in read-only mode."
        : engine === "local_upload" ? "Compare file replacements by key. Upload the complete table each time."
        : "Stream new rows or track inserts, updates and deletes with change data capture (CDC). Each batch saves its output and checkpoint together. The source stays read-only."}</p>
      {message || <>
        <div className="grid gap-2">
          <label htmlFor="connection">Connection</label>
          <SelectField id="connection" aria-label="Connection" disabled={busy} value={chosen} onChange={e => {
            const id = e.target.value;
            choose(id);
            setProduct(false);
            const link = new URL(window.location.href);
            link.searchParams.set("conn", id);
            link.searchParams.delete("pipeline");
            if (link.searchParams.get("view") === "products") link.searchParams.delete("view");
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
        {engine === "duckdb" && <div className="flex gap-2 flex-wrap">
          <Button variant={products ? "secondary" : "default"} disabled={busy} aria-pressed={!products}
            onClick={() => viewProducts(false)}>Incremental pipelines</Button>
          <Button variant={products ? "default" : "secondary"} disabled={busy} aria-pressed={products}
            onClick={() => viewProducts(true)}>Daily revenue products</Button>
        </div>}
        {chosen && (products ? <DailyProduct key={chosen} conn={chosen} setBusy={setBusy} /> : engine === "trino" && !ingest
          ? <LakehouseSql key={chosen} conn={chosen} busy={busy} setBusy={setBusy} />
          : <IncrementalPipeline key={chosen} conn={chosen} engine={engine} busy={busy} setBusy={setBusy} />)}
      </>}
    </div>
  </main>;
}

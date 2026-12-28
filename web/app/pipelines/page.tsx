"use client";
import { useRouteConnection } from "@/components/shell/routeConnection";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { SelectField } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { type Connection, getConnections, getMyAccess } from "@/lib/api";
import { AUTH_EXPIRED_EVENT, installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { SourceHandoff } from "./SourceHandoff";
import { IncrementalPipeline } from "./IncrementalPipeline";
import { DailyProduct } from "./DailyProduct";
import { LakehouseSql } from "./LakehouseSql";
import { OwnedTables } from "./OwnedTables";

if (typeof window !== "undefined") installAuthFetch(getApiBase());

export default function PipelinesPage() {
  const router = useRouter();
  const [connections, setConnections] = useState<Connection[]>([]);
  const [chosen, choose] = useState("");
  const [message, setMessage] = useState("Loading connections…");
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState("");
  const [access, setAccess] = useState<"checking" | "admin" | "denied" | "error">("checking");
  const source = connections.find(c => c.id === chosen);
  const engine = source?.conn_type;
  const products = engine === "duckdb" && view === "products";
  const tables = view === "tables";
  const ingest = view === "ingest";
  useRouteConnection(chosen);
  useEffect(() => {
    let live = true;
    const params = new URLSearchParams(window.location.search);
    getConnections().then((all) => {
      if (!live) return;
      const supported = all.filter(c => ["duckdb", "postgres", "mssql", "trino", "local_upload"].includes(c.conn_type));
      const asked = params.get("conn");
      const requested = params.get("view") ?? "";
      setView(requested);
      setConnections(supported);
      // An explicit source must never open a different connection's saved jobs.
      choose(asked !== null
        ? supported.find(c => c.id === asked)?.id ?? ""
        : requested === "tables" ? supported.find(c => c.conn_type === "duckdb")?.id ?? ""
        : supported.find(c => requested === "sql" && c.conn_type === "trino")?.id ?? supported.find(c => c.conn_type !== "local_upload")?.id ?? supported[0]?.id ?? "");
      setMessage(supported.length ? "" : "Upload a file in Catalog or connect a supported database.");
    }).catch(() => { if (live) setMessage("Connections unavailable. Reload to retry."); });
    return () => { live = false; };
  }, []);

  useEffect(() => {
    if (engine !== "duckdb") return;
    let live = true;
    function expire() {
      live = false;
      setAccess("denied");
    }
    window.addEventListener(AUTH_EXPIRED_EVENT, expire);
    getMyAccess().then(me => {
      if (live) setAccess(me.signed_in && me.permissions.includes("admin.manage_org") ? "admin" : "denied");
    }).catch(() => { if (live) setAccess("error"); });
    return () => {
      live = false;
      window.removeEventListener(AUTH_EXPIRED_EVENT, expire);
    };
  }, [engine, chosen]);

  function switchView(next: "products" | "tables" | "ingest" | "sql") {
    setView(next);
    const url = new URL(window.location.href);
    url.searchParams.set("view", next);
    url.searchParams.set("conn", chosen);
    if (engine === "duckdb") url.searchParams.delete("pipeline");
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
        <h1 className="text-xl font-semibold">{tables ? "Owned tables" : products ? "Daily revenue products" : engine === "trino" && !ingest ? "Lakehouse SQL" : "Incremental pipelines"}</h1>
        <Button variant="ghost" disabled={!chosen} onClick={openSchedules}>All schedules</Button>
      </div>
      <p style={{ color: "var(--t2)" }}>{tables ? "Only your personal, local TEST tables change. Writes never reach the DuckDB connection or remote storage. Amounts are integers in arbitrary units."
        : products ? "Preview · Save a source snapshot, check the join and publish one total per day. Available for local DuckDB files."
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
            setAccess("checking");
            const link = new URL(window.location.href);
            link.searchParams.set("conn", id);
            link.searchParams.delete("pipeline");
            if (view === "products" || (tables && connections.find(c => c.id === id)?.conn_type !== "duckdb")) {
              setView("");
              link.searchParams.delete("view");
            }
            window.history.replaceState(null, "", link);
          }}>
            {!chosen && <option value="" disabled>Choose a connection</option>}
            {connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </SelectField>
          {!chosen && <p role="status">The requested connection is unavailable or unsupported for pipelines in this workspace. Choose a source to continue.</p>}
        </div>
        {!tables && source?.conn_type === "postgres" && chosen !== "mydb" && <SourceHandoff key={chosen} source={source} busy={busy} />}
        {engine === "trino" && <div className="flex gap-2 flex-wrap">
          <Button variant={ingest || tables ? "secondary" : "default"} disabled={busy} aria-pressed={!ingest && !tables} onClick={() => switchView("sql")}>Lakehouse SQL</Button>
          <Button variant={ingest ? "default" : "secondary"} disabled={busy} aria-pressed={ingest} onClick={() => switchView("ingest")}>Managed ingestion</Button>
        </div>}
        {engine === "duckdb" && <div className="flex gap-2 flex-wrap">
          <Button variant={products || tables ? "secondary" : "default"} disabled={busy} aria-pressed={!products && !tables}
            onClick={() => switchView("ingest")}>Incremental pipelines</Button>
          <Button variant={products ? "default" : "secondary"} disabled={busy} aria-pressed={products}
            onClick={() => switchView("products")}>Daily revenue products</Button>
          {access === "admin" && <Button variant={tables ? "default" : "secondary"} disabled={busy} aria-pressed={tables}
            onClick={() => switchView("tables")}>Owned tables</Button>}
        </div>}
        {tables && engine !== "duckdb" && <p role="alert">Choose a DuckDB connection for owned tables.</p>}
        {tables && engine === "duckdb" && (access === "admin" ? <OwnedTables key={chosen} conn={chosen} busy={busy} setBusy={setBusy} />
          : access === "checking" ? <p role="status">Checking access…</p>
          : <p role="alert">{access === "error" ? "Could not verify access to owned tables. Reload to retry." : "Owned tables require a signed-in admin."}</p>)}
        {!tables && chosen && (products ? <DailyProduct key={chosen} conn={chosen} setBusy={setBusy} /> : engine === "trino" && !ingest
          ? <LakehouseSql key={chosen} conn={chosen} busy={busy} setBusy={setBusy} />
          : <IncrementalPipeline key={chosen} conn={chosen} engine={engine} busy={busy} setBusy={setBusy} />)}
      </>}
    </div>
  </main>;
}

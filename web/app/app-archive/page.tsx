"use client";
import { useRouteConnection } from "@/components/shell/routeConnection";

import { useEffect, useState } from "react";
import { getConnections, getDashboard, listDashboards, type Connection, type DashboardList, type PersonDashboard } from "@/lib/api";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatDateTime } from "@/lib/format";

if (typeof window !== "undefined") installAuthFetch(getApiBase());

function RecordHistory({ connection, id }: { connection: string; id: string }) {
  const [data, setData] = useState<PersonDashboard>();
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let live = true;
    getDashboard(connection, id).then(read => {
      if (!live) return;
      if (!read.cockpit.retired) setProblem("This app is active again. Refresh the list.");
      else setData(read);
    }).catch(e => { if (live) setProblem(e.message); });
    return () => { live = false; };
  }, [connection, id]);
  if (problem) return <p role="alert">{problem}</p>;
  if (!data) return <p role="status">Reading history…</p>;
  const app = data.cockpit;
  return <section aria-label="Archived app history" className="grid gap-3">
    <h3 className="font-semibold">Version history</h3>
    <p>{app.state} · {app.published_to?.length ?? "Unknown"} audiences · {app.published_version === null ? "No published version" : "Check publication"}</p>
    <ol className="grid gap-2">{data.history.map(v =>
      <li key={v.artifact_id} className="border-t pt-2">
        <strong>Version {v.version} · {v.source}</strong>{v.current && " · current"}
        <p>{v.said?.join(" · ")} {v.note}</p>
        <p style={{ color: "var(--t2)" }}>{v.approved_by} · {formatDateTime(v.kept_at)}</p>
      </li>)}</ol>
  </section>;
}

function Register({ connection }: { connection: string }) {
  const [data, setData] = useState<DashboardList>();
  const [query, setQuery] = useState("");
  const [problem, setProblem] = useState("");
  const [selected, setSelected] = useState("");
  useEffect(() => {
    let live = true;
    listDashboards(connection).then(result => { if (live) setData(result); })
      .catch(e => { if (live) setProblem(e.message); });
    return () => { live = false; };
  }, [connection]);
  if (problem) return <p role="alert">{problem}</p>;
  if (!data) return <p role="status">Reading apps…</p>;
  const link = (dashboard: string) => "/?" + new URLSearchParams({ tab: "dashboards", conn: connection, dashboard });
  const matches = data.cockpits.filter(app => app.title.toLowerCase().includes(query.trim().toLowerCase()));
  return <>
    <Input type="search" aria-label="Find app records" placeholder="Find an active or archived app" value={query}
      onChange={e => { setQuery(e.target.value); setSelected(""); }} />
    {!matches.length && <p>No matching records</p>}
    {matches.map(({ cockpit_id: id, ...app }) => <article key={id} aria-label={app.title} className="grid gap-3 rounded border p-4">
      <div className="flex flex-wrap gap-3 items-center">
        <h2 className="font-semibold flex-1">{app.title}</h2>
        <span>{app.retired ? "Archived" : "Active"} · v{app.version}</span>
        {app.retired ? <Button variant="secondary" aria-expanded={selected === id}
          onClick={() => setSelected(selected === id ? "" : id)}>View history</Button> :
          <>
            <a className="underline" href={link(id)}>Open app</a>
            {!!app.published_to?.length && <a className="underline" href={link("shared:" + data.person + "/" + id)}>Published link</a>}
          </>}
      </div>
      {app.retired && selected === id && <RecordHistory connection={connection} id={id} />}
    </article>)}
  </>;
}

export default function AppArchive() {
  const [connections, setConnections] = useState<Connection[]>([]);
  const [connection, choose] = useState("");
  useRouteConnection(connection);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let live = true;
    getConnections().then(rows => {
      if (!live) return;
      setConnections(rows);
      const asked = new URLSearchParams(window.location.search).get("conn");
      choose(rows.find(row => row.id === asked)?.id ?? rows[0]?.id ?? "");
      if (!rows.length) setProblem("No accessible connections.");
    }).catch(e => { if (live) setProblem(e.message); });
    return () => { live = false; };
  }, []);
  return <main style={{ height: "var(--route-height, 100dvh)", overflow: "auto", background: "var(--bg-0)" }}>
    <div className="mx-auto max-w-3xl p-8 grid gap-4 text-sm">
      <a href="/?tab=dashboards" className="underline">Back to Apps</a>
      <h1 className="text-xl font-semibold">App archive</h1>
      <p>Review your apps and their publication history. Archived records show version details without running the app.</p>
      {problem && <p role="alert">{problem}</p>}
      {connection && <>
        <SelectField aria-label="Connection" value={connection} onChange={e => choose(e.target.value)}>
          {connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </SelectField>
        <Register key={connection} connection={connection} />
      </>}
    </div>
  </main>;
}

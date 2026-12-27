"use client";

import { useEffect, useState } from "react";
import { createMonitor, getBriefSubscriptions, getDashboard, getMetrics, getMonitors,
  keepDashboard, listDashboards, updateMonitor, type Metric } from "@/lib/api";
import detail from "./MetricDetail.module.css";
import { countNoun } from "@/lib/format";
import { getApiBase } from "@/lib/config";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";

type Spec = { elements: Record<string, { type: string; props: { pinned?: string[]; metrics?: string[] } }> };

function ledgers(spec: Spec, name: string) {
  return Object.values(spec.elements).filter(e => e.type === "MetricsLedger" && e.props.pinned?.includes(name));
}

async function inspect(conn: string, name: string) {
  const [list, monitors, subscriptions, access, metrics] = await Promise.all([
    listDashboards(conn), getMonitors(conn), getBriefSubscriptions(conn),
    fetch(getApiBase() + "/access/grants?" + new URLSearchParams({ securable: "metric:" + name })),
    getMetrics(conn),
  ]);
  // A failed grant read must never appear as an empty list.
  if (!access.ok) throw new Error("Direct grants unavailable");
  const grants = await access.json();
  if (!Array.isArray(grants)) throw new Error("Direct grants unavailable");
  const apps = [];
  for (const d of list.cockpits) {
    if (d.retired || d.kind === "custom_app") continue;
    const { cockpit: dashboard } = await getDashboard(conn, d.cockpit_id);
    if (ledgers(dashboard.spec as Spec, name).length) apps.push({ ...d, version: dashboard.version });
  }
  // A name alone cannot disambiguate definitions on multiple datasets.
  const approved = metrics.filter(m => m.connection === conn && m.status === "approved");
  const choices = approved.filter(m => m.name !== name && approved.filter(x => x.name === m.name).length === 1);
  return { apps, grants, subscriptions, monitors: monitors.filter(m => m.metric_name === name), choices };
}

export function MetricUsage({ metric }: { metric: Metric }) {
  const conn = metric.connection!;
  const name = metric.name;
  const [reference, setReference] = useState(name);
  const [target, setTarget] = useState("");
  const [title, setTitle] = useState("");
  const [usage, show] = useState<Awaited<ReturnType<typeof inspect>>>();
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [revision, refresh] = useState(0);
  useEffect(() => {
    let live = true;
    show(undefined);
    fail("");
    inspect(conn, reference).then(data => { if (live) show(data); })
      .catch(e => { if (live) fail(e.message); });
    return () => { live = false; };
  }, [conn, reference, revision]);

  async function change(action: () => Promise<unknown>) {
    wait(true);
    fail("");
    try { await action(); refresh(x => x + 1); }
    catch (e) { fail((e as Error).message); }
    finally { wait(false); }
  }

  async function pin() {
    const id = "ledger-" + crypto.randomUUID();
    const result = await keepDashboard(conn, id, { root: "app", elements: {
      app: { type: "Cockpit", props: { title: title.trim() }, children: ["section"] },
      section: { type: "Section", props: { title: "Measures", columns: 1 }, children: ["ledger"] },
      ledger: { type: "MetricsLedger", props: { label: metric.label, metrics: [name], pinned: [name] }, children: [] },
    } }, "Pinned " + name);
    if (!result.kept) throw new Error(result.sentences.join(" "));
  }

  async function repair(id: string, version: number) {
    const { cockpit: dashboard } = await getDashboard(conn, id);
    if (dashboard.version !== version || dashboard.published_version) throw new Error("Dashboard changed or published. Review it first.");
    const spec = dashboard.spec as Spec;
    for (const { props } of ledgers(spec, reference)) {
      for (const key of ["metrics", "pinned"] as const) {
        if (props[key]) props[key] = [...new Set(props[key].map(n => n === reference ? target : n))];
      }
    }
    const result = await keepDashboard(conn, id, spec, "Replaced " + reference + " with " + target);
    if (!result.kept) throw new Error(result.sentences.join(" "));
  }

  return <section aria-label="Metric usage" className={detail.panel}>
    <label htmlFor="metric-reference"><strong>Metric ID</strong> <span className={detail.muted}>· Search a previous ID to repair renamed references.</span></label>
    <form className={detail.line} onSubmit={e => {
      e.preventDefault();
      setReference(String(new FormData(e.currentTarget).get("reference")).trim());
      setTarget("");
      refresh(x => x + 1);
    }}>
      <Input id="metric-reference" name="reference" aria-label="Referenced metric" defaultValue={name} required />
      <Button size="sm" disabled={busy} type="submit">Check usage</Button>
    </form>
    {!usage && !error && <span role="status" className={detail.muted}>Checking usage…</span>}
    {error && <p className={detail.failure} role="alert">{error}</p>}
    {usage && <>
      <div className={detail.section}>
        <strong>{reference}</strong>
        <p>{countNoun(usage.apps.length, "ledger pin")} · {countNoun(usage.monitors.length, "monitor")} · {countNoun(usage.grants.length, "direct grant")}</p>
      </div>
      <details><summary>Connection subscriptions · {usage.subscriptions.length}</summary>
        {usage.subscriptions.map(s => <p key={s.id}>{s.name} · {s.send_cron} · {s.enabled ? "active" : "paused"} · {s.id}</p>)}
      </details>
      {(usage.apps.length > 0 || usage.monitors.length > 0) && <SelectField aria-label="Replacement metric" value={target}
        onChange={e => setTarget(e.target.value)}>
        <option value="">Choose an approved replacement</option>
        {usage.choices.filter(m => m.name !== reference).map(m =>
          <option key={m.name} value={m.name}>{m.label} · {m.name}</option>)}
      </SelectField>}
      {usage.apps.map(d => <div className={detail.line} key={d.cockpit_id}>{d.title} · v{d.version} · {reference}
        <Button size="xs" title={d.published_version ? "Published dashboards cannot be changed here." : undefined} disabled={!target || busy || !!d.published_version}
          onClick={() => change(() => repair(d.cockpit_id, d.version))}>Replace pin</Button>
      </div>)}
      {usage.monitors.map(m => <div className={detail.line} key={m.id}>{m.name} · {m.enabled ? "active" : "paused"} · {m.check_cron} · {reference}
        <Button size="xs" title={m.enabled ? "Pause this monitor before replacing its metric." : undefined} disabled={!target || busy || m.enabled}
          onClick={() => change(() => updateMonitor(m.id, { metric_name: target }))}>Replace on paused monitor</Button>
      </div>)}
      {metric.status === "approved" && reference === name && <div className={`${detail.line} ${detail.section}`}>
        <Input placeholder="Dashboard or monitor name" aria-label="New dashboard or monitor name" value={title} onChange={e => setTitle(e.target.value)} />
        <Button size="xs" disabled={busy || !title.trim()} onClick={() => change(pin)}>Pin in new dashboard</Button>
        <Button size="xs" disabled={busy || !title.trim()} onClick={() => change(() => createMonitor({
          conn_id: conn, name: title.trim(), metric_name: name, enabled: false, alert_on: "any_change", check_cron: "0 9 * * *",
        }))}>Create paused daily monitor</Button>
      </div>}
    </>}
  </section>;
}

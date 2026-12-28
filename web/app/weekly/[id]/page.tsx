"use client";

import { use, useEffect, useState } from "react";
import { Chart } from "@/components/Chart";
import { BriefingMetric } from "@/components/missions/BriefingMetric";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { formatPreciseNumber } from "@/lib/format";

if (typeof window !== "undefined") installAuthFetch(getApiBase());

type Briefing = {
  revision: number;
  schema: string;
  start: string;
  end: string;
  prior: string;
  prior_end?: string;
  settings?: {channel: string; country: string; days: number; compare: string; drill: string; metric: string};
  answer?: {revision: number; question: string; text: string};
  chart?: {title: string; type: "bar" | "line" | "multi-line" | "grouped-bar"; rows: (string | number | null)[][]; columns: string[]};
  breakdown?: {label: string; value: string; previous: string; change: string}[];
  read_at: string;
  insight: string;
  kpis: { metric: string; label: string; value: string; previous: string; change: string }[];
  versions: Record<string, number | string>;
  daily: [string, number | null][];
  notes: string[];
};

const muted = "text-[var(--t2)]";
const panel = "rounded-[var(--r3)] border border-[var(--b2)] bg-[var(--bg-1)] p-5";
const day = (iso: string) => new Date(iso + "T00:00:00Z").toLocaleDateString("en-US", {
  day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
});

function Snapshot({ path, workspace }: { path: string; workspace?: string }) {
  const [data, setData] = useState<Briefing>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    // Use the message's original scope for this read only. The API checks
    // the workspace against the saved card and the current agent's grants.
    const headers = workspace ? { "X-Pramanyx-Workspace": workspace } : undefined;
    fetch(getApiBase() + path, { cache: "no-store", signal: controller.signal, headers })
      .then(async res => {
        if (res.status === 409) return setError("This briefing changed. Open the latest version from your Slack DM.");
        if (!res.ok) throw Error();
        setData(await res.json());
      }).catch(() => {
        if (!controller.signal.aborted) setError("Briefing unavailable. Check your account and Slack link, or request a new briefing in your DM.");
      });
    return () => controller.abort();
  }, [path, workspace]);

  if (!data) return <p role="status" className={muted}>{error || "Opening your private briefing…"}</p>;
  const scope = data.settings;
  const focus = data.kpis.find(k => k.metric === scope?.metric)?.label;
  return <>
    <div className="flex flex-wrap justify-between gap-2 text-sm">
      <strong>{day(data.start)} – {day(data.end)} UTC</strong>
      <span className={muted}>Read {data.read_at} · Revision {data.revision}</span>
    </div>
    {scope && <p className={muted}>
      {scope.days} days · {scope.compare === "month" ? "Month over month" : scope.compare === "year" ? "Year over year" : "Previous period"}
      {" · Acquisition · "}{scope.channel || "All channels"} / {scope.country || "All countries"}
    </p>}
    <div className={data.kpis.length === 2 ? "grid gap-3 md:grid-cols-2" : "grid gap-3 md:grid-cols-3"}>
      {data.kpis.map(k => <section key={k.metric} className={panel}>
        <h2 className={muted}><BriefingMetric label={k.label}/></h2>
        <div className="my-2 text-2xl font-semibold tabular-nums">{k.value}</div>
        <div className="flex flex-wrap items-baseline gap-2 text-sm tabular-nums">
          <strong className={k.change.startsWith("-") ? "text-[var(--amb4)]" : "text-[var(--blue4)]"}>{k.change}</strong>
          <span className={muted}>from {k.previous}</span>
        </div>
      </section>)}
    </div>
    <p className={muted}>Compared with {day(data.prior)} – {day(data.prior_end ?? data.daily[6][0])}. Rate changes are in percentage points (pp).</p>
    {data.notes.filter(n => n.includes("withheld") || n.startsWith("Days without")).map(n =>
      <p className="text-[var(--amb4)]" key={n}>{n}</p>)}
    {data.answer && <aside className={panel}>
      <p className={muted}>Based on revision {data.answer.revision}</p>
      <h2 className="my-2 text-lg font-semibold">{data.answer.question}</h2>
      <p>{data.answer.text}</p>
    </aside>}
    <section className={panel}>
      <h2 className="mb-1 text-lg font-semibold">{data.chart?.title ?? "Daily revenue · USD"}</h2>
      <p className={muted}>{data.insight}</p>
      <Chart columns={data.chart?.columns ?? ["date", "revenue"]} rows={data.chart?.rows ?? data.daily}
        chartType={data.chart?.type ?? "line"} heightScale={0.85} />
      <details><summary className="cursor-pointer">Daily revenue figures</summary>
        <table className="mt-3 w-full text-left tabular-nums"><thead><tr><th>Date</th><th className="text-right">Revenue</th></tr></thead>
          <tbody>{data.daily.map(([d, v]) => <tr key={d} className="border-t border-[var(--b2)]">
            <td className="py-1">{day(d)}</td><td className="text-right">{v === null ? "—" : formatPreciseNumber(v, { style: "currency", currency: "USD" }, "en-US")}</td>
          </tr>)}</tbody>
        </table>
      </details>
    </section>
    {!!data.breakdown?.length && <section className={panel}>
      <h2 className="mb-3 text-lg font-semibold">{focus} by {scope?.drill}</h2>
      <div className="overflow-x-auto"><table className="w-full text-right tabular-nums">
        <thead><tr><th className="text-left capitalize">{scope?.drill}</th><th>Selected</th><th>Comparison</th><th>Change</th></tr></thead>
        <tbody>{data.breakdown.map(row => <tr className="border-t border-[var(--b2)]" key={row.label}>
          <td className="py-2 pr-3 text-left">{row.label}</td><td>{row.value}</td><td>{row.previous}</td><td>{row.change}</td>
        </tr>)}</tbody>
      </table></div>
    </section>}
    <footer className={muted}>
      <strong>Approved metrics · {data.schema}</strong>
      <p>{data.kpis.map(k => k.label + " v" + data.versions[k.metric]).join(" · ")}</p>
      {data.notes.filter(n => !n.includes("withheld") && !n.startsWith("Days without")).map(note => <p key={note} className="mt-2">{note}</p>)}
      <p className="mt-3">This is the result saved with your private Slack message. Refresh it in Slack to check for new data.</p>
    </footer>
  </>;
}

export default function WeeklyPage({ params, searchParams }: {
  params: Promise<{id: string}>; searchParams: Promise<{revision?: string; workspace?: string}>;
}) {
  const { id } = use(params);
  const { revision, workspace } = use(searchParams);
  const path = "/me/weekly/" + encodeURIComponent(id) + "?revision=" + encodeURIComponent(revision || "");
  return <main className="h-dvh overflow-y-auto bg-[var(--bg-0)] text-[var(--t1)]">
    <article className="mx-auto max-w-5xl space-y-5 px-4 py-10 text-sm sm:px-8">
      <header>
        <p className="mb-2 text-xs font-semibold uppercase tracking-widest text-[var(--blue4)]">Pramanyx · Private</p>
        <h1 className="text-3xl font-semibold tracking-tight">Executive briefing</h1>
      </header>
      <Snapshot key={path + "/" + workspace} path={path} workspace={workspace} />
    </article>
  </main>;
}

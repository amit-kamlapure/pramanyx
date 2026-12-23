"use client";

import { useState } from "react";
import { Gate, useLoad } from "@/components/record/kit";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { FormDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { TabStrip } from "@/components/ui/tab-strip";
import { getCatalogTree } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { formatPreciseNumber, formatTableNumber, formatTimestamp } from "@/lib/format";
import type { MissionDetail } from "@/lib/record";

type Source = { table: string; key: string; completed: string };
type Receipt = {
  revision: number; version: number; mission: string; received: string; actor: string;
  evidence: string; records: number; missing: number;
};
type Band = { value: number; low: number; high: number };
type Forecast = Receipt & {
  kind: "forecast";
  plan: Source & { assumption: string; change: number; share: number; days: number };
  start: string; windows: { start: string; count: number }[]; baseline: Band; simulated: Band;
  backtest: { held: number; cases: number; mae: number }; coverage: number;
};
type Trial = Receipt & {
  kind: "register" | "advance";
  plan: Source & {
    group: string; started: string; control: string; candidate: string;
    budget: number; max_hours: number; hypothesis: string;
  };
  status: "registered" | "running" | "complete" | "halted"; registration: number;
  count: number; available: number[]; control_hours?: number; candidate_hours?: number; difference?: number;
};
type Entry = Forecast | Trial;
type Book = { audience: string; events: Entry[] };
type Tab = "forecast" | "trial" | "history";
const muted = "text-sm text-[var(--t2)]";
const grid = "grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(min(168px,100%),1fr))]";
const row = "flex flex-wrap items-center gap-2";
const field = "grid min-w-0 gap-1 text-xs text-[var(--t2)]";
const number = (n: number) => formatPreciseNumber(n, { maximumFractionDigits: 2 });

async function request<T>(path: string, body?: object): Promise<T> {
  const result = await fetch(getApiBase() + path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : { cache: "no-store" });
  const data = await result.json();
  if (!result.ok) throw new Error(typeof data.detail === "string" ? data.detail :
    data.detail?.[0]?.msg || "Check access to the mission and source.");
  return data;
}

function Prediction({ entry: e }: { entry: Forecast }) {
  const { plan, backtest } = e;
  return <>
    <div>
      <strong>Observed completions</strong> · {plan.days === 1 ? "Daily" : "Weekly"} totals by start date
      <div className="mt-2 grid grid-cols-3 gap-2 sm:grid-cols-6">
        {e.windows.map(w => <div key={w.start} className="grid gap-1">
          <span className={muted}>{w.start}</span>
          <strong className="text-lg">{formatTableNumber(w.count)}</strong>
        </div>)}
      </div>
    </div>
    <div className={grid}>
      {([["Forecast", e.baseline], ["Simulated alternative", e.simulated]] as const).map(([label, band]) =>
        <Callout key={label} tone={label === "Forecast" ? "blue" : "violet"}>
          <div className="grid gap-1">
            <strong>{label} · {e.start}</strong>
            <div><strong className="text-xl">{number(band.value)}</strong> completions</div>
            <div>{label === "Forecast" ? number(e.coverage * 100) + "% prediction interval" : "Scaled interval"} · {number(band.low)} – {number(band.high)}</div>
          </div>
        </Callout>)}
    </div>
    <div className="grid gap-1">
      <strong>What if {formatTableNumber(plan.share)}% of volume changed by {formatTableNumber(plan.change)}%?</strong>
      <div>{plan.assumption} The remaining volume stays fixed. The same factor scales the forecast and both bounds.</div>
      <div className={muted}>The next {plan.days === 1 ? "day" : "week"} uses the six-window mean and assumes a stable completion rate.
        {" "}Both edge days are excluded. The interval covered {backtest.held} of {backtest.cases} past windows.
        {" "}Mean absolute error was {number(backtest.mae)} completions. Dates follow the source, which may be historical.</div>
    </div>
  </>;
}

function Comparison({ entry: e }: { entry: Trial }) {
  const { plan: p } = e;
  return <>
    <div className="grid gap-1">
      <strong>Trial #{e.registration} · {e.status}</strong>
      <div>{p.hypothesis}</div>
      <div className={muted}>Budget used per group · {e.count} of {p.budget} records. Stop if the candidate mean exceeds {formatTableNumber(p.max_hours)} hours.</div>
    </div>
    <div className={grid}>
      {([["Comparison", p.control, e.control_hours], ["Candidate", p.candidate, e.candidate_hours]] as const).map(([label, name, hours], i) =>
        <Callout key={label} tone={i === 0 ? "grey" : "blue"}>
          <div className="grid gap-1">
            <strong>{label} · {p.group} = {name}</strong>
            <div>{hours == null ? "Awaiting comparison" : <><strong className="text-xl">{number(hours)}</strong> hours to complete</>}</div>
            <div>{e.available[i]} eligible records</div>
          </div>
        </Callout>)}
    </div>
    {e.difference != null && <div>Candidate minus comparison · <strong>{number(e.difference)} hours</strong> on average</div>}
    {e.status === "halted" && <Callout tone="red">
      <strong>Halted on service breach · {formatTableNumber(e.candidate_hours)} hours exceeded the {formatTableNumber(p.max_hours)} hour limit. No further batches can run.</strong>
    </Callout>}
    {e.status === "complete" && <Callout tone="grey">Budget reached. No further batches can run.</Callout>}
    <div className={muted}>Historical comparison of {p.started} to {p.completed}, earliest records first within each group.
      {" "}The stop rule checks the cumulative mean every 10 records per group and at budget. Existing groups cannot establish causality.</div>
  </>;
}

function Result({ entry: e }: { entry: Entry }) {
  return <div className="grid gap-3" data-testid="mission-trial-result">
    {e.kind === "forecast" ? <Prediction entry={e} /> : <Comparison entry={e} />}
    <div className={muted}>
      <div>{e.plan.table} · Key {e.plan.key} · Completed {e.plan.completed} {e.records != null && <>· {formatTableNumber(e.records)} source rows</>}
        {" · "}{e.missing} missing dates excluded{e.kind === "forecast" ? "" : " in selected groups"}</div>
      <div>Mission v{e.version} · Receipt #{e.revision} · {e.actor} · {formatTimestamp(e.received)} · Snapshot {e.evidence.slice(0, 12)}</div>
    </div>
  </div>;
}

function Setup({ conn, forecast, seed, busy, submit }: {
  conn: string; forecast: boolean; seed?: Entry; busy: boolean; submit: (body: object) => void;
}) {
  const tables = useLoad(async () => {
    const tree = await getCatalogTree();
    const catalog = tree.sections.flatMap(s => s.entries).find(c => c.conn_id === conn);
    return catalog?.schemas.flatMap(s => s.tables.map(t => s.name + "." + t.name)) ?? [];
  }, [conn]);
  const [values, set] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries({ days: 1, ...seed?.plan }).map(([k, v]) => [k, String(v)])));
  const { table, key, completed, started, group, hypothesis, control, candidate, assumption } = values;
  const columns = useLoad(() => table ? request<string[]>("/catalog/fabric/columns/" +
    encodeURIComponent(conn) + "?table=" + encodeURIComponent(table)) : Promise.resolve([]), [conn, table]);
  const options = columns.loading ? [] : columns.data ?? [];
  function pick(name: string, label: string, list = options) {
    return <label className={field}>{label}
      <SelectField aria-label={label} value={values[name] || ""} onChange={e => set({
        ...values, ...(name === "table" ? { key: "", completed: "", started: "", group: "" } : {}), [name]: e.target.value,
      })}>
        <option value="">Choose…</option>
        {list.map(c => <option key={c} value={c}>{c}</option>)}
      </SelectField>
    </label>;
  }
  function input(name: string, label: string, numeric = false) {
    return <label className={field}>{label}
      <Input aria-label={label} type={numeric ? "number" : "text"} step={numeric ? "any" : undefined}
        maxLength={["candidate", "control"].includes(name) ? 100 : 400} value={values[name] || ""}
        onChange={e => set({ ...values, [name]: e.target.value })} />
    </label>;
  }
  const days = Number(values.days), share = Number(values.share), change = Number(values.change);
  const budget = Number(values.budget), max_hours = Number(values.max_hours);
  const fields = forecast ? [key, completed] : [key, completed, started, group];
  const valid = fields.every(c => options.includes(c)) && new Set(fields).size === fields.length &&
    (forecast ? assumption?.trim() && share > 0 && share <= 100 && values.change && change >= -100 && change <= 1000 :
      hypothesis?.trim().length >= 3 && candidate?.trim() && control?.trim() && control.trim() !== candidate.trim() &&
      Number.isInteger(budget) && budget >= 1 && budget <= 5000 && max_hours > 0 && max_hours <= 8760);
  return <fieldset className="grid min-w-0 gap-3" disabled={busy}>
    <div className={muted}>Choose one row per record, up to 10,000 rows. Use ISO dates or timestamps.
      {" "}Missing dates are excluded. The source stays read-only.</div>
    <Gate load={tables} what="mission tables">{items => items.length ? <div className={grid}>
      {pick("table", "Source table", items)}
      {pick("key", "Record key")}
      {pick("completed", "Completion date")}
    </div> : <div>No tables available. Check Catalog access.</div>}</Gate>
    {table && !columns.loading && !options.length && <div role="alert">{columns.error || "No available fields. Check access."}</div>}
    {forecast ? <>
      <strong>What if completion volume changes?</strong>
      <div className={grid}>
        <label className={field}>Forecast window
          <SelectField aria-label="Forecast window" value={values.days} onChange={e => set({ ...values, days: e.target.value })}>
            <option value="1">One day</option><option value="7">One week</option>
          </SelectField>
        </label>
        {input("share", "Affected share (%)", true)}
        {input("change", "Volume change (%)", true)}
      </div>
      {input("assumption", "What-if assumption")}
      <div className={muted}>Estimate the next window from six prior windows. Apply the change to the affected share only.</div>
    </> : <>
      {input("hypothesis", "Hypothesis")}
      <div className={grid}>
        {pick("started", "Start date")}
        {pick("group", "Group field")}
        {input("control", "Comparison value")}
        {input("candidate", "Candidate value")}
      </div>
      <div className={grid}>
        {input("budget", "Record budget per group", true)}
        {input("max_hours", "Maximum mean hours to complete", true)}
      </div>
      <div className={muted}>Use two distinct values from the group field. Compare historical records in batches of 10 per group.
        {" "}Halt if the candidate’s cumulative mean exceeds the service limit. Registration fixes the evidence and rules.</div>
    </>}
    <div><Button disabled={!valid || busy} onClick={() => submit({ table, key, completed, ...(forecast ?
      { kind: "forecast", days, share, change, assumption } :
      { kind: "register", started, group, hypothesis, candidate, control, budget, max_hours }) })}>
      {forecast ? "Save forecast and alternative" : "Register trial"}
    </Button></div>
  </fieldset>;
}

export function MissionTrials({ mission, connection, close }: {
  mission: MissionDetail; connection: string; close: () => void;
}) {
  const conn = mission.scope.connections[0];
  const path = "/record/missions/" + encodeURIComponent(mission.id) + "/trials";
  const load = useLoad(() => request<Book>(path), [path]);
  const [tab, select] = useState<Tab>("forecast");
  const [editing, edit] = useState(false);
  const [pending, wait] = useState(false);
  const [error, fail] = useState("");
  const busy = pending || load.loading;
  async function save(body: object) {
    if (!load.data || busy) return;
    fail(""); wait(true);
    try {
      await request<Book>(path, { ...body, audience: load.data.audience, revision: load.data.events.length, conn_id: conn });
      edit(false); load.reload();
    } catch (e) { fail(e instanceof Error ? e.message : String(e)); }
    finally { wait(false); }
  }
  return <FormDialog open onOpenChange={open => { if (!open) close(); }} width={840} busy={pending}
    title="Completion forecasts & trials" description={mission.name + " · " + connection + " · Private to you"}>
    <div className="grid min-w-0 gap-4 text-sm [overflow-wrap:anywhere]">
      <TabStrip<Tab> label="Mission analysis" value={tab} onChange={next => { select(next); edit(false); fail(""); }}
        tabs={[{ id: "forecast", label: "Forecast" }, { id: "trial", label: "Service trial" },
          { id: "history", label: "History", badge: load.data?.events.length }]}
        trailing={<Button variant="ghost" size="xs" disabled={busy} onClick={() => { fail(""); edit(false); load.reload(); }}>Refresh</Button>} />
      {error && <Callout tone="red" role="alert">{error}</Callout>}
      {!load.loading && <Gate load={load} what="trial history">{({ events }) => {
        const entries = [...events].reverse();
        if (tab === "history") return entries.length ? <div className="grid gap-3">{entries.map(e =>
          <details key={e.revision} className="border-b border-[var(--b1)] pb-3">
            <summary className="cursor-pointer">#{e.revision} · {e.kind === "forecast" ? "Forecast · " + e.plan.assumption :
              "Trial #" + e.registration + " · " + e.status} · {formatTimestamp(e.received)}</summary>
            <div className="pt-3"><Result entry={e} /></div>
          </details>)}</div> : <span>No forecasts or trials recorded yet.</span>;
        const forecast = tab === "forecast";
        const latest = entries.find(e => (e.kind === "forecast") === forecast);
        if (!latest || editing) return <>
          <Setup key={tab} forecast={forecast} conn={conn} seed={latest || entries[0]} submit={save} busy={busy} />
          {latest && <Button variant="ghost" disabled={busy} onClick={() => { edit(false); fail(""); }}>Cancel</Button>}
        </>;
        const active = latest.kind !== "forecast" && ["registered", "running"].includes(latest.status)
          && latest.mission === mission.id;
        return <>
          <Result entry={latest} />
          {latest.mission !== mission.id && <Callout tone="amber">This receipt belongs to an earlier mission version.</Callout>}
          <div className={row}>
            {active && <Button disabled={busy} onClick={() => save({ kind: "advance", registration: latest.registration })}>
              Compare next batch
            </Button>}
            <Button disabled={busy} variant="outline" onClick={() => { edit(true); fail(""); }}>
              {forecast ? "Change assumptions" : active ? "Replace trial" : "New trial"}
            </Button>
          </div>
        </>;
      }}</Gate>}
      {busy && <span role="status">Checking source evidence…</span>}
    </div>
  </FormDialog>;
}

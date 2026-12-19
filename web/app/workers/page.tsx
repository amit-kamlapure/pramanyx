"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { MetricInvestigation } from "@/components/agentops/MetricInvestigation";
import { AuthControl } from "@/components/AuthControl";
import { type Connection, getConnections, SignInRequired } from "@/lib/api";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { formatCount, formatPreciseNumber, formatTableNumber, formatTimestamp } from "@/lib/format";
import { installWorkspaceHeader, setActiveWorkspace } from "@/lib/workspace";
import { request, WorkerRequestError, type Board, type Job } from "./workerClient";
import { LoadValidation, useLoadValidation } from "./LoadValidation";

if (typeof window !== "undefined") installAuthFetch(getApiBase());

const muted = { color: "var(--t2)" };
const grid = { gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))" };
const when = (seconds: number) => formatTimestamp(seconds * 1000);

function Maintenance({ board, current, busy, drain }: {
  board: Board; current?: Job; busy: boolean; drain: (worker: string) => void;
}) {
  if (!board.can_drain || !board.workers.length) return null;
  return <section className="grid gap-2 min-w-0" aria-label="Worker maintenance">
    <h2 className="text-lg font-semibold">Worker maintenance</h2>
    <p style={muted}>Draining stops new work and heartbeats across the installation. Another worker can resume after lease expiry if retries remain.</p>
    {board.online === 1 && <p>Draining the last worker will pause processing until one returns.</p>}
    <div className="overflow-x-auto">
      <Table>
        <TableHeader><TableRow>
          <TableHead>Worker</TableHead><TableHead>Activity</TableHead>
          <TableHead>Last heartbeat</TableHead><TableHead>Maintenance</TableHead>
        </TableRow></TableHeader>
        <TableBody>{board.workers.map(worker => {
          const short = worker.id.slice(0, 10);
          const selected = current?.worker === worker.id && current.status === "Running";
          return <TableRow key={worker.id}>
            <TableCell>{short}</TableCell>
            <TableCell>{worker.until ? "Maintenance" : selected ? <strong>Running selected job</strong> : worker.running ? "Running" : "Idle"}</TableCell>
            <TableCell>{when(worker.seen)}</TableCell>
            <TableCell>{worker.until
              ? <span>Until {when(worker.until)} · {worker.until - board.now}s left</span>
              : <Button variant="secondary" disabled={busy} onClick={() => drain(worker.id)}
                aria-label={`Drain worker ${short} for ${board.maintenance_seconds} seconds`}>
                Drain for {board.maintenance_seconds}s
              </Button>}
            </TableCell>
          </TableRow>;
        })}</TableBody>
      </Table>
    </div>
  </section>;
}

function Details({ job, board, cancel, retry, busy }: {
  job: Job; board: Board; cancel: () => void; retry: () => void; busy: boolean;
}) {
  const plan = board.plans.find(p => p.id === job.spec.plan);
  const running = job.status === "Running" || job.status === "Draining";
  const active = job.due !== null;
  const expired = running && job.due !== null && job.due <= board.now;
  const remaining = job.spec.samples - job.samples.length;
  return <section aria-label="Job details" id="worker-job-details" tabIndex={-1} className="grid gap-3 min-w-0">
    <div className="flex flex-wrap items-center gap-3">
      <h2 className="text-lg font-semibold">{plan?.label ?? "Saved job"}</h2>
      <strong role="status">{expired ? "Lease expired" : job.status}</strong>
      {active && <Button variant="destructive" disabled={busy} onClick={cancel}>Cancel job</Button>}
    </div>
    <p style={muted}>Submitted {when(job.created)} · {job.charged} reads reserved · {job.spec.seconds}s per attempt
      {" · "}Plan {job.spec.plan.slice(0, 12)}</p>
    {running && <p>Worker {job.worker?.slice(0, 10)} · Last heartbeat {job.heartbeat && when(job.heartbeat)}
      {" · "}Lease expires {job.due && when(job.due)} · Deadline {job.deadline && when(job.deadline)}</p>}
    {job.status === "Draining" && job.due && !expired && <p role="status">
      Maintenance stopped this attempt. Lease expires in {job.due - board.now}s.
      {job.attempt > job.spec.retries ? " No automatic retries remain." :
        " Another worker can resume from the last saved sample after backoff."}
    </p>}
    {expired && <p role="alert">The old worker cannot publish. An available worker will check the retry budget.</p>}
    {job.status === "Retrying" && job.due && <p>Next attempt eligible at {when(job.due)}</p>}
    {(job.status === "Failed" || job.status === "Cancelled") && plan && !job.withheld && remaining > 0 &&
      <div className="flex flex-wrap items-center gap-2">
        <Button disabled={busy || board.used + remaining > board.hourly} onClick={retry}>Retry job</Button>
        <span style={muted}>Retry only {remaining} unsaved {remaining === 1 ? "sample" : "samples"} with the same limits. Prior reservations still count.
          {board.used + remaining > board.hourly && " Waiting for hourly budget."}</span>
      </div>}
    {job.withheld ? <p role="alert">Values withheld because the approved plan or your access changed.</p> :
      <div className="grid gap-2">
        <h3 className="font-semibold">Saved samples · {job.samples.length} / {job.spec.samples}</h3>
        {job.samples.length > 0 && <div className="overflow-x-auto"><Table>
          <TableHeader><TableRow>
            <TableHead>Sample</TableHead><TableHead>Saved</TableHead><TableHead>Attempt</TableHead>
            <TableHead className="num">Value {plan?.unit}</TableHead>
          </TableRow></TableHeader>
          <TableBody>{job.samples.map((s, i) => <TableRow key={job.id + "-sample-" + i}>
            <TableCell>{i + 1}</TableCell><TableCell>{when(s.at)}</TableCell>
            <TableCell>{s.attempt}</TableCell><TableCell className="num">{s.value}</TableCell>
          </TableRow>)}</TableBody>
        </Table></div>}
      </div>}
    <h3 className="font-semibold">Attempt history</h3>
    <ol className="grid gap-2">{job.events.map((event, i) =>
      <li className="flex flex-wrap gap-2" key={job.id + "-event-" + i}>
        <span style={muted}>{when(event.at)}</span>
        <strong>{event.status}</strong>
        {event.worker && <span>Attempt {event.attempt} · {event.worker.slice(0, 10)}</span>}
        <span>{event.message}</span>
      </li>)}</ol>
  </section>;
}

function Queue({ connection, busy, setBusy, onExpired }: {
  onExpired: () => void;
  connection: string; busy: boolean; setBusy: (busy: boolean) => void;
}) {
  const url = getApiBase() + "/cloud-workers/" + encodeURIComponent(connection);
  const [board, setBoard] = useState<Board>();
  const [problem, setProblem] = useState("");
  const [failure, setFailure] = useState("");
  const [revision, refresh] = useState(0);
  const [choice, choose] = useState("");
  const [samples, setSamples] = useState("1");
  const [seconds, setSeconds] = useState("45");
  const [retries, setRetries] = useState("2");
  const [selected, select] = useState("");
  const validation = useLoadValidation(url);
  const { observe, tracking, submitting } = validation;

  useEffect(() => {
    if (busy) return;
    let live = true;
    let timer: number;
    async function poll() {
      let delay = 5000;
      try {
        const next = await request<Board>(url);
        if (!live) return;
        setProblem("");
        observe(next, performance.now());
        setBoard(next);
        if (tracking || next.jobs.some(j => j.due !== null) || !next.online || next.workers?.some(w => w.until)) delay = 1200;
      } catch (error) {
        if (live) {
          if (error instanceof WorkerRequestError && error.status === 401) {
            onExpired();
            return;
          }
          setBoard(undefined);
          setProblem((error as Error).message);
        }
      } finally {
        if (live) timer = window.setTimeout(poll, delay);
      }
    }
    void poll();
    return () => { live = false; window.clearTimeout(timer); };
  }, [busy, revision, url, observe, tracking, submitting, onExpired]);

  async function mutate(action: () => Promise<void>) {
    setBusy(true);
    setFailure("");
    try { await action(); }
    catch (error) { setFailure((error as Error).message); }
    finally { setBusy(false); refresh(r => r + 1); }
  }

  const plan = choice || board?.plans[0]?.id;
  const current = selected ? board?.jobs.find(j => j.id === selected) : board?.jobs[0];
  const count = Number(samples);
  const minimum = 10 + (count - 1) * (board?.interval ?? 5);
  const valid = Number.isInteger(Number(seconds)) && Number(seconds) >= minimum && Number(seconds) <= 90;
  const maximum = count * (1 + Number(retries));

  async function submit(failed?: Job) {
    const target = failed?.spec.plan ?? plan;
    if (!target) return;
    const spec = failed
      ? { plan: target, samples: failed.spec.samples - failed.samples.length, seconds: failed.spec.seconds, retries: failed.spec.retries }
      : { plan: target, samples: count, seconds: Number(seconds), retries: Number(retries) };
    // Retain the same key across an ambiguous network failure, even on reload.
    const key = "worker-request:" + (failed?.id ?? "") + JSON.stringify(spec);
    // Reopening the same parent, even in a second tab, must recover the
    // original retry receipt. The server scopes these keys to the owner.
    const request_id = failed ? failed.id.slice(0, 32)
      : sessionStorage.getItem(key) || crypto.randomUUID().replaceAll("-", "");
    sessionStorage.setItem(key, request_id);
    const receipt = await request<{ id: string }>(url + "/jobs", { ...spec, request_id });
    select(receipt.id);
    sessionStorage.removeItem(key);
  }

  return <>
    <div className="flex flex-wrap items-center gap-3">
      {board && <p className="flex-1">
        <strong>{formatCount(board.online)} {board.online === 1 ? "worker" : "workers"} online</strong>
        {" · "}{board.shared ? "Shared PostgreSQL queue" : "Local SQLite queue"}
        {" · "}{board.used} / {board.hourly} organisation reads reserved in the last hour
      </p>}
      <Button variant="secondary" disabled={busy} onClick={() => refresh(r => r + 1)}>{problem ? "Retry connection" : "Refresh"}</Button>
    </div>
    {problem && <p role="alert">{problem}</p>}
    {failure && <p role="alert">{failure}</p>}
    {!board && !problem && <p role="status">Checking workers…</p>}
    {board && <>
      {board.local_workers != null && <div className="flex flex-wrap items-center gap-3">
        {board.local_workers < 2 && <Button disabled={busy} onClick={() => void mutate(async () => {
          await request(url + "/local/start", {});
        })}>Start local workers</Button>}
        <span role="status" style={muted}>{board.local_workers === 2
          ? "Two local worker threads started · Schedulers off"
          : "Development only · Start two workers in this API until it shuts down. Other schedulers stay off."}</span>
      </div>}
      {!board.online && <p role="alert">No worker is available. Jobs can wait up to 15 minutes.</p>}
      <Maintenance board={board} current={current} busy={busy} drain={worker => void mutate(async () => {
        await request(url + "/workers/" + worker + "/drain", {});
      })} />
      <section className="grid gap-3 min-w-0" aria-label="New job">
        <h2 className="text-lg font-semibold">Run an approved metric</h2>
        {!board.plans.length ? <p style={muted}>No eligible metrics here. Approve a single-table numeric aggregate in Metrics or choose another connection.</p> : <>
          <SelectField aria-label="Approved metric" disabled={busy} value={plan} onChange={e => choose(e.target.value)}>
            {board.plans.map(p => <option key={p.id} value={p.id}>{p.label} · {p.dataset === "*" ? "Default dataset" : p.dataset} · v{p.version}</option>)}
          </SelectField>
          {choice && !board.plans.some(p => p.id === choice) && <p role="alert">The selected plan changed. Choose a current definition.</p>}
          <div className="grid gap-3 items-end" style={grid}>
            <div className="grid gap-1">
              <span>Samples</span>
              <SelectField aria-label="Samples" disabled={busy} value={samples} onChange={e => setSamples(e.target.value)}>
                {[1, 2, 3, 4, 5].map(n => <option key={n} value={String(n)}>{n}</option>)}
              </SelectField>
            </div>
            <label className="grid gap-1">Seconds per attempt
              <Input type="number" min={minimum} max={90} value={seconds} disabled={busy} onChange={e => setSeconds(e.target.value)} />
            </label>
            <div className="grid gap-1">
              <span>Automatic retries</span>
              <SelectField aria-label="Automatic retries" disabled={busy} value={retries} onChange={e => setRetries(e.target.value)}>
                <option value="0">Off</option>
                {[1, 2, 3].map(n => <option key={n} value={String(n)}>{n}</option>)}
              </SelectField>
            </div>
            <Button disabled={busy || !valid || !board.plans.some(p => p.id === plan) || board.used + count > board.hourly}
              onClick={() => void mutate(() => submit())}>Queue job</Button>
          </div>
          {!valid && <p role="alert">Choose {minimum}–90 whole seconds for this series.</p>}
          {board.used + count > board.hourly && <p role="alert">Insufficient hourly budget for the first attempt.</p>}
          <p style={muted}>Up to {maximum} metric {maximum === 1 ? "read" : "reads"} including retries.
            {board.unit_micros > 0
              ? " Estimated at up to $" + formatPreciseNumber(maximum * board.unit_micros / 1000000, { maximumFractionDigits: 6 }) + " at the current rate."
              : " No read price configured. Warehouse charges may apply."}
            {count > 1 && " Each saved sample is followed by a " + board.interval + "s wait before the next read."}</p>
          {(board.daily_reads > 0 || board.daily_cents > 0) && <p>Organisation daily limits
            {board.daily_reads > 0 && " · " + formatCount(board.daily_reads) + " reads"}
            {board.daily_cents > 0 && " · $" + formatTableNumber(board.daily_cents / 100) + " estimated spend"}
          </p>}
        </>}
      </section>
      {board.local_workers != null && !board.shared && board.unit_micros === 0 &&
        <details><summary>Metric review team</summary>
          <MetricInvestigation connection={connection} />
        </details>}
      <LoadValidation board={board} validation={validation} busy={busy} select={id => {
        select(id);
        window.requestAnimationFrame(() => document.getElementById("worker-job-details")?.focus());
      }}
        settings={{ plan: plan ?? "", samples: count, seconds: Number(seconds), retries: Number(retries) }} />
      <section className="grid gap-3 min-w-0" aria-label="My jobs">
        <h2 className="text-lg font-semibold">My recent jobs</h2>
        {board.jobs.length === 0 ? <p style={muted}>No jobs for this connection yet.</p> :
          <div className="overflow-auto" style={{ maxHeight: 260 }}>
            <Table>
              <TableHeader><TableRow>
                <TableHead>Metric</TableHead><TableHead>Submitted</TableHead><TableHead>Status</TableHead>
                <TableHead>Saved</TableHead><TableHead>Attempts</TableHead>
              </TableRow></TableHeader>
              <TableBody>{board.jobs.map(j => <TableRow key={j.id}>
                <TableCell><Button variant="secondary" aria-pressed={j.id === current?.id} onClick={() => select(j.id)}>
                  {board.plans.find(p => p.id === j.spec.plan)?.label ?? "Unavailable plan"} · {j.id.slice(0, 6)}
                </Button></TableCell>
                <TableCell>{when(j.created)}</TableCell><TableCell>{j.status}</TableCell>
                <TableCell>{j.withheld ? "Withheld" : j.samples.length + " / " + j.spec.samples}</TableCell>
                <TableCell>{j.attempt} / {j.spec.retries + 1}</TableCell>
              </TableRow>)}</TableBody>
            </Table>
          </div>}
      </section>
      {current && <Details job={current} board={board} busy={busy} retry={() => void mutate(() => submit(current))} cancel={() => void mutate(async () => {
        await request(url + "/jobs/" + current.id + "/cancel", {});
      })} />}
    </>}
  </>;
}

export default function WorkersPage() {
  const [connections, setConnections] = useState<Connection[]>([]);
  const [id, choose] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("Loading connections…");
  const [reload, retry] = useState(0);
  const [expired, setExpired] = useState(false);
  const onExpired = useCallback(() => {
    choose("");
    setConnections([]);
    setExpired(true);
    setMessage("Sign in to view workers.");
  }, []);
  useEffect(() => {
    let live = true;
    const params = new URLSearchParams(window.location.search);
    installWorkspaceHeader();
    setActiveWorkspace(params.get("workspace_id") || localStorage.getItem("pramanyx_last_workspace"));
    getConnections().then(all => {
      if (!live) return;
      const choices = all.filter(c => ["duckdb", "postgres", "sqlite"].includes(c.conn_type));
      const asked = params.get("conn");
      const selected = asked === null ? choices[0]?.id : choices.find(c => c.id === asked)?.id;
      setConnections(choices);
      choose(selected ?? "");
      if (selected) setMessage("");
      else if (asked !== null) {
        const unavailable = all.find(c => c.id === asked);
        setMessage(unavailable ? unavailable.name + " is unsupported. Choose a DuckDB, PostgreSQL or SQLite connection."
          : "The requested connection is unavailable in this workspace. Retry or choose another connection.");
      } else setMessage("No DuckDB, PostgreSQL or SQLite connections available in this workspace.");
    }).catch(error => {
      if (live && error instanceof SignInRequired) return onExpired();
      if (live) { choose(""); setConnections([]); setMessage("Could not load connections."); }
    });
    return () => { live = false; setActiveWorkspace(null); };
  }, [reload, onExpired]);
  return <main className="aug-fs-sm" style={{ height: "100dvh", overflow: "auto", background: "var(--bg-0)" }}>
    <div className="mx-auto grid gap-5" style={{ maxWidth: 1040, padding: "32px 5%", gridTemplateColumns: "minmax(0, 1fr)" }}>
      <h1 className="text-2xl font-semibold">Workers</h1>
      {message && <div className="flex flex-wrap items-center gap-3">
        <p role={message === "Loading connections…" ? "status" : "alert"}>{message}</p>
        {expired && <AuthControl />}
        {message !== "Loading connections…" && <Button variant="secondary" onClick={() => {
          setExpired(false);
          setMessage("Loading connections…");
          retry(r => r + 1);
        }}>Retry connection</Button>}
      </div>}
      {connections.length > 0 && <>
        <div className="grid gap-1">
          <label htmlFor="worker-source">Connection</label>
          <SelectField id="worker-source" aria-label="Connection" value={id} disabled={busy} onChange={e => {
            const next = e.target.value;
            choose(next);
            setMessage("");
            const url = new URL(window.location.href);
            url.searchParams.set("conn", next);
            window.history.replaceState(null, "", url);
          }}>
            {!id && <option value="" disabled>Choose a connection</option>}
            {connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </SelectField>
        </div>
        {id && <Queue key={id} onExpired={onExpired} connection={id} busy={busy} setBusy={setBusy} />}
      </>}
    </div>
  </main>;
}

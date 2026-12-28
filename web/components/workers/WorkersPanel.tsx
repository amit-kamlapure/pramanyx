"use client";

import ops from "../agentops/Ops.module.css";
import { Figure } from "../clarity/kit";
import { SectionJump, Status } from "../settings/parts";
import styles from "../settings/Settings.module.css";
import { Loading } from "@/components/ui/states";
import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { MetricInvestigation } from "@/components/agentops/MetricInvestigation";
import { openInApp } from "@/lib/addressOnce";
import { useExperience } from "@/lib/profiles";
import { AuthControl } from "@/components/AuthControl";
import type { Connection } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { formatCount, formatPreciseNumber, formatTableNumber, formatTimestamp } from "@/lib/format";
import { request, WorkerRequestError, type Board, type Command, type Job } from "./workerClient";
import { ScaleTrial } from "./ScaleTrial";
import { WorkflowStudio } from "./WorkflowStudio";
import { LoadValidation, localApi, useLoadValidation } from "./LoadValidation";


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

const usd = (micros: number) => "$" + formatPreciseNumber(micros / 1000000, { maximumFractionDigits: 6 });

function Details({ job, board, control, cancel, retry, busy }: {
  job: Job; board: Board; control: (command: Command) => void; cancel: () => void; retry: () => void; busy: boolean;
}) {
  const plan = board.plans.find(p => p.id === job.spec.plan);
  const running = job.status === "Running" || job.status === "Draining";
  const active = job.due !== null;
  const held = job.status === "Paused" || job.status === "Manual";
  const grant = job.grant;
  const canRun = !busy && !job.withheld && !!grant;
  const expired = running && job.due !== null && job.due <= board.now;
  const remaining = job.spec.samples - job.samples.length;
  const workers = new Map(job.events.filter(e => e.worker).map(e => [e.attempt, e.worker]));
  return <section aria-label="Job details" id="worker-job-details" tabIndex={-1} className="grid gap-3 min-w-0">
    <div className="flex flex-wrap items-center gap-3">
      <h2 className="text-lg font-semibold">{plan?.label ?? "Saved job"}</h2>
      <strong role="status">{expired ? "Lease expired" : job.status}</strong>
      <span style={muted}>Session {job.id.slice(0, 6)} · Revision {job.revision}</span>
    </div>
    {active && !grant && <p>Earlier job without a grant. Stop and resubmit to continue.</p>}
    {active && <div className="flex flex-wrap items-center gap-2" aria-label="Session controls">
      {!held && grant && <Button variant="secondary" disabled={busy} onClick={() => control("pause")}>Pause</Button>}
      {job.status !== "Manual" && <Button variant="secondary" disabled={!canRun} onClick={() => control("takeover")}>Take over</Button>}
      {job.status === "Manual" && <Button disabled={!canRun} onClick={() => control("step")}>Run one step</Button>}
      {held && <Button variant="secondary" disabled={!canRun} onClick={() => control("resume")}>Resume</Button>}
      {job.worker && (held || job.status === "Running") &&
        <Button variant="secondary" disabled={!canRun || board.online < 2} onClick={() => control("handoff")}>Resume on another worker</Button>}
      {grant && <Button variant="destructive" disabled={busy} onClick={() => control("revoke")}>Revoke grant</Button>}
      <Button variant="destructive" disabled={busy} onClick={() => control("stop")}>Stop session</Button>
      {!held && <Button variant="secondary" disabled={busy} onClick={cancel}>Cancel job</Button>}
    </div>}
    {active && !held && <p style={muted}>Cancel job allows a retry with a new grant. Stop session closes it permanently.</p>}
    {active && job.worker && board.online < 2 && <p style={muted}>To hand off this session, bring a second worker online.</p>}
    {held && job.due && <p>Waiting for you until {when(job.due)}. {job.status === "Manual" && "Run one step saves a single sample. "}
      Resume lets workers finish the series.</p>}
    {grant && <div className="grid gap-1">
      <h3 className="font-semibold">Delegated authority{grant.revoked && " · Revoked"}</h3>
      <p>Read approved metric · Recipient {grant.recipient} (private board) · Evidence {plan && "v" + plan.version + " · "}{grant.evidence.slice(0, 12)}</p>
      <p>{grant.reads} / {grant.read_limit} reads used · {grant.limit_micros == null ? "Unpriced" :
        usd(grant.spent_micros) + " / " + usd(grant.limit_micros) + " estimated spend"}</p>
    </div>}
    {!active && <p role="status">{job.events.at(-1)?.message}</p>}
    <p style={muted}>Submitted {when(job.created)} · {job.charged} {job.charged === 1 ? "read" : "reads"} reserved · {job.spec.seconds}s per attempt
    </p>
    {running && <p>Worker {job.worker?.slice(0, 10)} · Last heartbeat {job.heartbeat && when(job.heartbeat)}
      {" · "}Lease expires {job.due && when(job.due)} · Deadline {job.deadline && when(job.deadline)}</p>}
    {job.status === "Draining" && job.due && !expired && <p role="status">
      Maintenance stopped this attempt. Lease expires in {job.due - board.now}s.
      {job.single || job.retried >= job.spec.retries ? " No automatic retries remain." :
        " Another worker can resume from the last saved sample after backoff."}
    </p>}
    {expired && <p role="alert">The old worker cannot publish. An available worker will check the retry budget.</p>}
    {job.status === "Retrying" && job.due && <p>Next attempt eligible at {when(job.due)}</p>}
    {(job.status === "Failed" || job.status === "Cancelled") && plan && !job.withheld && remaining > 0 &&
      <div className="flex flex-wrap items-center gap-2">
        <Button disabled={busy || board.used + remaining > board.hourly} onClick={retry}>Retry job</Button>
        <span style={muted}>Retry only {remaining} unsaved {remaining === 1 ? "sample" : "samples"} with a new grant at the same limits. Prior reservations still count.
          {board.used + remaining > board.hourly && " Waiting for hourly budget."}</span>
      </div>}
    {job.withheld ? <p role="alert">Values withheld because the approved plan or your access changed.</p> :
      <div className="grid gap-2">
        <h3 className="font-semibold">Saved samples · {job.samples.length} / {job.spec.samples}</h3>
        {job.samples.length > 0 && <div className="overflow-x-auto"><Table>
          <TableHeader><TableRow>
            <TableHead>Sample</TableHead><TableHead>Saved</TableHead><TableHead>Attempt</TableHead><TableHead>Worker</TableHead>
            <TableHead className="num">Value {plan?.unit}</TableHead>
          </TableRow></TableHeader>
          <TableBody>{job.samples.map((s, i) => <TableRow key={job.id + "-sample-" + i}>
            <TableCell>{i + 1}</TableCell><TableCell>{when(s.at)}</TableCell>
            <TableCell>{s.attempt}</TableCell><TableCell>{workers.get(s.attempt)?.slice(0, 10)}</TableCell><TableCell className="num">{s.value}</TableCell>
          </TableRow>)}</TableBody>
        </Table></div>}
      </div>}
    <h3 className="font-semibold">Attempt history</h3>
    <ol className="grid gap-2">{job.events.map((event, i) =>
      <li className="flex flex-wrap gap-2" key={job.id + "-event-" + i}>
        <span style={muted}>{when(event.at)}</span>
        <strong>{event.status}</strong>
        {event.actor && <span>{event.actor}</span>}
        {event.worker && <span>Attempt {event.attempt} · {event.worker.slice(0, 10)}</span>}
        <span>{event.message}</span>
      </li>)}</ol>
  </section>;
}

type View = "checks" | "workflows" | "processing";
type Selection = { view?: View; jobId?: string; onJobChange?: (id: string) => void };
const titles = { checks: "Metric checks", workflows: "Workflow studio", processing: "Background processing" };

function Queue({ connection, connectionName, busy, setBusy, onExpired, view = "checks", jobId, onJobChange }: Selection & {
  onExpired: () => void;
  connection: string; connectionName: string; busy: boolean; setBusy: (busy: boolean) => void;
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
  const [reads, setReads] = useState("");
  const [spend, setSpend] = useState("");
  const [ruleJob, setRuleJob] = useState("");
  const [localId, setLocalId] = useState("");
  const selected = jobId || localId;
  const select = onJobChange ?? setLocalId;
  const { allows } = useExperience();
  const admin = view === "processing";
  const studio = view === "workflows";
  function open(tab: string, layer: string, id?: string) {
    openInApp("/?" + new URLSearchParams({ tab, layer, conn: connection, ...(id && { id }) }));
  }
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
        if (tracking || next.jobs.some(j => j.due !== null) || (admin && (!next.online || next.workers?.some(w => w.until)))) delay = 1200;
        if (studio) {
          // Keep an open draft attached to its source when another check finishes.
          const first = next.jobs.find(j => j.status === "Succeeded" && !j.withheld);
          if (first) setLocalId(id => id || first.id);
          delay = 15000;
        }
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
  }, [busy, revision, url, observe, tracking, submitting, onExpired, admin, studio]);

  async function mutate(action: () => Promise<void>) {
    setBusy(true);
    setFailure("");
    try { await action(); }
    catch (error) { setFailure((error as Error).message); }
    finally { setBusy(false); refresh(r => r + 1); }
  }

  const plan = choice || board?.plans[0]?.id;
  const jobs = board?.jobs.filter(j => !studio || (j.status === "Succeeded" && !j.withheld)) ?? [];
  const current = selected ? jobs.find(j => j.id === selected) : jobs[0];
  useEffect(() => {
    if (ruleJob && current?.id === ruleJob)
      document.getElementById("saved-check-rule")?.scrollIntoView?.({block:"start"});
  }, [ruleJob,current?.id]);
  useEffect(() => {
    if (failure) document.getElementById("worker-command-error")?.focus();
    else if (!studio && !admin && selected && current?.id === selected) document.getElementById("worker-job-details")?.focus();
  }, [selected, current?.id, failure, studio, admin]);
  const count = Number(samples);
  const minimum = 10 + (count - 1) * (board?.interval ?? 5);
  const valid = Number.isInteger(Number(seconds)) && Number(seconds) >= minimum && Number(seconds) <= 90;
  const maximum = count * (1 + Number(retries));
  const readLimit = reads === "" ? maximum : Number(reads);
  const estimate = readLimit * (board?.unit_micros ?? 0);
  const limitsValid = Number.isInteger(readLimit) && readLimit >= 0 && readLimit <= maximum &&
    (spend === "" || (/^\d+(\.\d{1,6})?$/.test(spend) && Number(spend) <= 2000));
  const limits = { read_limit: readLimit,
    limit_micros: spend === "" ? (board?.unit_micros ? estimate : undefined) : Math.round(Number(spend) * 1000000) };

  async function submit(failed?: Job) {
    const target = failed?.spec.plan ?? plan;
    if (!target) return;
    const spec = failed
      ? { plan: target, samples: failed.spec.samples - failed.samples.length, seconds: failed.spec.seconds, retries: failed.spec.retries,
          read_limit: Math.min(failed.grant?.read_limit ?? 20, (failed.spec.samples - failed.samples.length) * (1 + failed.spec.retries)),
          limit_micros: failed.grant?.limit_micros ?? undefined }
      : { ...limits, plan: target, samples: count, seconds: Number(seconds), retries: Number(retries) };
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

  if (admin && board && !board.can_drain) return <p role="alert">Deployment administrator access required.</p>;

  return <>
    {admin && board && <Status testId="worker-status">
      <Figure label="Workers online" value={formatCount(board.online)}
        tone={board.online ? undefined : "amber"} sub={board.shared ? "Shared PostgreSQL queue" : "Local SQLite queue"} />
      <Figure label="Reads reserved" value={`${formatCount(board.used)} of ${formatCount(board.hourly)}`}
        sub="Across the organization in the last hour" />
      <Figure label="Recent jobs" value={formatCount(board.jobs.length)} sub={connectionName} />
    </Status>}
    <div className="flex flex-wrap items-center gap-3">
      {studio && <p style={muted} className="flex-1">Choose a completed check to test a rule, review changes or create a private app.</p>}
      {(studio || admin) && allows("schedules") && <Button variant="secondary" onClick={() => open("schedules", "checks", current?.id)}>View metric checks</Button>}
      {board && view === "checks" && <p className="flex-1">
        {board.used} / {board.hourly} organisation reads reserved in the last hour
      </p>}
      {view === "checks" && board?.can_drain && <Button size="xs" variant="outline"
        onClick={() => open("settings", "processing", current?.id)}>Background processing</Button>}
      <Button variant="secondary" disabled={busy} onClick={() => refresh(r => r + 1)}>{problem ? "Retry connection" : studio ? "Refresh checks" : "Refresh"}</Button>
    </div>
    {problem && <p role="alert">{problem}</p>}
    {failure && <p role="alert" id="worker-command-error" tabIndex={-1}>{failure}</p>}
    {!board && !problem && <Loading what="metric checks" />}
    {board && <>
      {admin && board.local_workers != null && <div className={styles.localWorkers}>
        {board.local_workers < 2 && <Button disabled={busy} onClick={() => void mutate(async () => {
          await request(url + "/local/start", {});
        })}>Start local workers</Button>}
        <span role="status" style={muted}>{board.local_workers === 2
          ? "Two local worker threads started · Schedulers off"
          : "For development only. Two workers run until the API shuts down. Other schedulers stay off."}</span>
      </div>}
      {!studio && !board.online && <p role="alert">Background processing is offline. Jobs can wait up to 15 minutes.</p>}
      {studio && jobs.length > 0 && <label className="grid gap-1">Completed check
        <SelectField aria-label="Completed check" value={current?.id ?? ""} onChange={event => select(event.target.value)}>
          {!current && <option value="" disabled>Choose a check</option>}
          {jobs.map(j => <option key={j.id} value={j.id}>
            {board.plans.find(p => p.id === j.spec.plan)?.label} · {when(j.created)} · {j.id.slice(0, 6)}
          </option>)}
        </SelectField>
      </label>}
      {studio && !jobs.length && <p role="status">No completed checks available. Run an approved metric in Schedules &amp; alerts.</p>}
      {selected && !current && <p role="alert">This check is unavailable in the recent jobs for this connection.</p>}
      {admin && <Maintenance board={board} current={current} busy={busy} drain={worker => void mutate(async () => {
        await request(url + "/workers/" + worker + "/drain", {});
      })} />}
      {(view === "checks" || (admin && localApi(url))) && <section className="grid gap-3 min-w-0" aria-label="New job">
        <h2 className={admin ? "aug-section-title" : "text-lg font-semibold"}>{admin ? "Validation settings" : "Run an approved metric"}</h2>
        {!admin && <p style={muted}>Each sample reads the metric again, even if you leave this page.
          Choose a completed check below to test a rule or build an app.</p>}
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
            <label className="grid gap-1">Read limit
              <Input type="number" min={0} max={maximum} placeholder={String(maximum)} value={reads} disabled={busy}
                onChange={e => setReads(e.target.value)} />
            </label>
            <label className="grid gap-1">Spend limit (USD)
              <Input inputMode="decimal" placeholder={board.unit_micros ? String(estimate / 1000000) : "Unpriced"}
                value={spend} disabled={busy} onChange={e => setSpend(e.target.value)} />
            </label>
            {!admin && <Button disabled={busy || !valid || !limitsValid || !board.plans.some(p => p.id === plan) || board.used + count > board.hourly}
              onClick={() => void mutate(() => submit())}>Queue job</Button>}
          </div>
          {!limitsValid && <p role="alert">Use 0–{maximum} whole reads and up to 2,000 USD with at most six decimal places.</p>}
          {spend !== "" && !board.unit_micros && <p role="alert">No configured price. A dollar limit blocks all reads here.</p>}
          <p style={muted}>Each job grants workers permission to read this metric for your private board only.
            Limits include retries and handoffs. An interrupted read still counts.</p>
          {!valid && <p role="alert">Choose {minimum}–90 whole seconds for this series.</p>}
          {board.used + count > board.hourly && <p role="alert">Insufficient hourly budget for the first attempt.</p>}
          <p style={muted}>Up to {readLimit} metric {readLimit === 1 ? "read" : "reads"} including retries.
            {board.unit_micros > 0
              ? " Estimated at up to " + usd(Math.min(estimate, limits.limit_micros ?? estimate)) + " at the current rate."
              : " No read price configured. Warehouse charges may apply."}
            {count > 1 && " Each saved sample is followed by a " + board.interval + "s wait before the next read."}</p>
          {(board.daily_reads > 0 || board.daily_cents > 0) && <p>Organisation daily limits
            {board.daily_reads > 0 && " · " + formatCount(board.daily_reads) + " reads"}
            {board.daily_cents > 0 && " · $" + formatTableNumber(board.daily_cents / 100) + " estimated spend"}
          </p>}
        </>}
      </section>}
      {studio && board.local_workers != null && !board.shared && board.unit_micros === 0 &&
        <details><summary>Metric review team</summary>
          <MetricInvestigation connection={connection} />
        </details>}
      {admin && <LoadValidation board={board} validation={validation} busy={busy || !limitsValid} select={select}
        settings={{ ...limits, plan: plan ?? "", samples: count, seconds: Number(seconds), retries: Number(retries) }} />}
      {!studio && <section className="grid gap-3 min-w-0" aria-label="My jobs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">My recent jobs</h2>
          {view === "checks" && current?.status === "Succeeded" && !current.withheld && allows("agentic-ops") &&
            <Button size="sm" aria-expanded={ruleJob === current.id} onClick={() => {
              select(current.id);
              setRuleJob(ruleJob === current.id ? "" : current.id);
            }}>{ruleJob === current.id ? "Close rule" : "Test a rule"}</Button>}
        </div>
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
                <TableCell>{j.attempt}</TableCell>
              </TableRow>)}</TableBody>
            </Table>
          </div>}
      </section>}
      {!studio && current && <Details job={current} board={board} busy={busy} retry={() => void mutate(() => submit(current))}
        cancel={() => void mutate(async () => {
          await request(url + "/jobs/" + current.id + "/cancel", {});
        })}
        control={command => void mutate(async () => {
          await request(url + "/jobs/" + current.id + "/control", { command, revision: current.revision });
        })} />}
      {admin && board.local_workers != null && current?.status === "Succeeded" && current.grant && !current.withheld &&
        <ScaleTrial key={`scale-${current.id}`} url={url + "/jobs/" + current.id + "/scale"}
          source={[connectionName, board.plans.find(p => p.id === current.spec.plan)?.label, current.id.slice(0, 6)].join(" · ")} />}
      {(studio || (view === "checks" && allows("agentic-ops") && ruleJob === current?.id && current?.status === "Succeeded" && !current.withheld)) && current &&
        <div id="saved-check-rule"><WorkflowStudio autoOpen key={`studio-${current.id}`} connection={connection} url={url + "/jobs/" + current.id + "/studio"} /></div>}
    </>}
  </>;
}

export default function WorkersPanel({ connections, connectionId, onChange, view = "checks", jobId, onJobChange }: Selection & {
  connections: Pick<Connection, "id" | "name" | "conn_type">[];
  connectionId: string;
  onChange: (id: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [expired, setExpired] = useState(false);
  const onExpired = useCallback(() => setExpired(true), []);
  const choices = connections.filter(c => ["duckdb", "postgres", "sqlite"].includes(c.conn_type));
  const selected = choices.find(c => c.id === connectionId);
  const processing = view === "processing";
  const studio = view === "workflows";
  const unsupported = (processing || studio) && !selected && connections.find(c => c.id === connectionId);
  const picker = choices.length > 0 && (
    <SelectField id={processing ? "processing-connection" : studio ? "studio-connection" : undefined} aria-label="Connection" value={selected?.id ?? ""} disabled={busy}
      onChange={event => onChange(event.target.value)}>
      {!selected && <option value="" disabled>Choose a connection</option>}
      {choices.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
    </SelectField>
  );
  return <section aria-label={view === "workflows" ? "Saved checks" : titles[view] + " panel"} className={processing ? styles.processing : studio ? ops.studio : "aug-fs-sm flex-1 min-h-0 overflow-auto"}>
    <div className="mx-auto grid gap-5" style={{ maxWidth: processing ? undefined : 1100, padding: processing ? 0 : "20px 4%", gridTemplateColumns: "minmax(0, 1fr)" }}>
      <div className={processing ? styles.processingHead : "flex flex-wrap items-center gap-4"}>
        <h2 className={processing ? "aug-section-title" : studio ? ops.heading : "text-lg font-semibold"}>{titles[view]}</h2>
        {processing && selected && !expired && <SectionJump />}
        {studio && picker && <label htmlFor="studio-connection" style={muted}>Connection</label>}
        {!processing && picker}
      </div>
      {processing && picker && <div className={styles.connection}>
        <label htmlFor="processing-connection">Connection</label>
        {picker}
      </div>}
      {expired ? <div role="alert">Sign in to view metric checks. <AuthControl /></div>
        : selected ? <Queue key={selected.id} view={view} jobId={jobId} onJobChange={onJobChange} onExpired={onExpired} connection={selected.id}
          connectionName={selected.name} busy={busy} setBusy={setBusy} />
        : <div role="status">
            <p>{!choices.length ? "No supported connections in this workspace."
              : unsupported ? `${unsupported.name} does not support ${studio ? "workflow checks" : "background processing"}.`
              : "Choose a supported connection to see its jobs."}</p>
            {studio && choices.length > 0 && <p style={muted}>Choose a DuckDB, PostgreSQL or SQLite connection to open a completed check.</p>}
            {processing && <p style={muted}>Worker status and job history are available for DuckDB, PostgreSQL and SQLite connections.</p>}
          </div>}
    </div>
  </section>;
}

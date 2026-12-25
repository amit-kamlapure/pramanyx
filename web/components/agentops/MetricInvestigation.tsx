"use client";

import { useEffect, useState } from "react";
import { listUserAgents, type UserAgent } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { getActiveWorkspace } from "@/lib/workspace";
import { LocalRoutingPilot } from "./LocalRoutingPilot";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { request, type Board, type Job } from "@/components/workers/workerClient";

type Plan = Board["plans"][number];
type Ledger = { used: number; limit: number };
const month = () => new Date().toISOString().slice(0, 7);

function ledger(key: string): Ledger {
  const saved = localStorage.getItem(key);
  if (!saved) return { used: 0, limit: 20 };
  const value: Ledger = JSON.parse(saved);
  if (!Number.isSafeInteger(value.used) || !Number.isSafeInteger(value.limit) ||
      value.used < 0 || value.limit < value.used) throw Error("Invalid private budget.");
  return value;
}

function eligible(board: Board, agent?: UserAgent) {
  if (board.shared || board.local_workers == null || board.unit_micros !== 0)
    throw Error("Requires a local, unpriced development queue.");
  return board.plans.filter(p => !agent?.schema_scope || p.dataset === agent.schema_scope);
}

type Finding = { role: string; measure: string; result: string; job: Job };

function review(findings: Finding[]) {
  const [a, b] = findings;
  if (a.measure !== b.measure) return "Reviewer blocked synthesis · different measures";
  if (a.result !== b.result) return "Reviewer blocked synthesis · different values";
  return "Reviewer confirmed " + a.measure + " · " + a.result;
}

// A bounded, deterministic assignment. A agent has no arbitrary SQL,
// model, grant or delivery tools. Reads run under the initiating operator
// through the same approved-plan and execution-time checks as Workers.
export function MetricInvestigation({ connection, agent }: { connection: string; agent?: UserAgent }) {
  const url = getApiBase() + "/cloud-workers/" + encodeURIComponent(connection);
  const workspace = getActiveWorkspace();
  const key = JSON.stringify(["local-investigation", url, workspace, agent?.id, month()]);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [choice, choose] = useState("");
  const [permission, setPermission] = useState("none");
  const [goal, setGoal] = useState("snapshot");
  const [budget, setBudget] = useState<Ledger>();
  const [limit, setLimit] = useState("");
  const [busy, setBusy] = useState(false);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const team = !agent;
  const plan = plans.find(p => p.id === choice);
  useEffect(() => {
    let live = true;
    request<Board>(url).then(board => {
      if (!live) return;
      const available = eligible(board, agent);
      const saved = ledger(key);
      setBudget(saved);
      setLimit(String(saved.limit));
      setPlans(available);
      choose(available[0]?.id ?? "");
      if (!available.length) setError("No approved plan in scope.");
    }).catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [url, key, agent]);

  async function run() {
    if (!plan || busy) return;
    setBusy(true);
    setStatus("");
    setError("");
    setFindings([]);
    const results: Finding[] = [];
    const period = month();
    const target = plan;
    const abort = AbortSignal.timeout(145000);
    const check = async () => {
      if (workspace !== getActiveWorkspace() || !url.startsWith(getApiBase() + "/") || period !== month())
        throw Error("Scope or month changed. Reopen this view.");
      const board = await request<Board>(url, undefined, abort);
      if (!eligible(board, agent).some(p => p.id === target.id)) throw Error("Plan unavailable.");
      if (agent && !(await listUserAgents()).some(a => a.id === agent.id && a.enabled &&
        a.config_rev === agent.config_rev && a.connection_id === connection)) throw Error("Agent changed or paused.");
      return board;
    };
    async function read(role: string, samples: number, change = false) {
      const board = await check();
      if (team && permission !== target.id) throw Error("Read refused · metric outside your delegation.");
      if (!board.online) throw Error("Ask an administrator to check Background processing in Settings.");
      // Reserve before dispatch. Unknown outcomes count until the next month.
      await navigator.locks.request(key, () => {
        const saved = ledger(key);
        if (saved.used + samples > saved.limit) {
          setBudget(saved);
          throw Error("Monthly cap reached. Wait for the next UTC month or explicitly raise the private cap.");
        }
        saved.used += samples;
        localStorage.setItem(key, JSON.stringify(saved));
        setBudget(saved);
      });
      setStatus(role + " · reading");
      const request_id = crypto.randomUUID().replaceAll("-", "");
      const receipt = await request<{id: string}>(url + "/jobs",
        { request_id, plan: target.id, samples, seconds: 45, retries: 0 }, abort);
      while (!abort.aborted) {
        await new Promise(resolve => setTimeout(resolve, 900));
        const current = await request<Board>(url, undefined, abort);
        const job = current.jobs.find(j => j.id === receipt.id && j.spec.request_id === request_id);
        if (!job || job.withheld || job.spec.plan !== target.id) throw Error("Receipt unavailable or access changed.");
        if (job.due !== null) continue;
        if (job.status !== "Succeeded" || job.samples.length !== samples) throw Error("Read " + job.status);
        const values = job.samples.map(s => s.value);
        const result = change ? (values[0] === values[1] ? "unchanged" : "changed") : values[0];
        results.push({ role, measure: change ? "movement" : "total", result, job });
        setFindings([...results]);
        return;
      }
      throw Error("Read timed out. Check Schedules & alerts → Metric checks before submitting again.");
    }
    try {
      if (team) {
        await read("Snapshot reader", 1);
        await read("Verifier", goal === "movement" ? 2 : 1, goal === "movement");
        setStatus(review(results));
      } else if (goal === "watch") {
        for (let i = 1; i <= 4; i++) await read("Observation " + i, 2, true);
        setStatus("Metric check complete");
      } else {
        await read(agent.name, 1);
        setStatus("Assignment complete");
      }
    } catch (e) {
      setStatus("");
      setError((e as Error).message);
    } finally { setBusy(false); }
  }

  return <section className="grid gap-3 max-w-3xl" aria-label="Metric review">
    <h2 className="text-lg font-semibold">{team ? "Independent review" : "Bounded assignment"}</h2>
    <p>{team ? "Browser review with two deterministic roles." : "Deterministic check under your agent’s metric scope."} Personal worker runs · One approved metric · No model calls, writes, retries or fallback. Warehouse charges may apply.</p>
    <fieldset disabled={busy} className="grid gap-3">
      <SelectField aria-label="Metric to check" value={choice} onChange={e => { choose(e.target.value); setPermission("none"); }}>
        {plans.map(p => <option key={p.id} value={p.id}>{p.label} · {p.dataset} · v{p.version}</option>)}
      </SelectField>
      {team && <SelectField aria-label="User delegation" value={permission} onChange={e => setPermission(e.target.value)}>
        <option value="none">No reads</option>
        {plan && <option key={plan.id} value={plan.id}>Read {plan.label} only</option>}
      </SelectField>}
      <SelectField aria-label="Assignment goal" value={goal} onChange={e => setGoal(e.target.value)}>
        <option value="snapshot">{team ? "Compare independent totals" : "Report one total"}</option>
        {team ? <option value="movement">Compare total and movement</option> :
          <option value="watch">Watch for changes · four pairs of reads</option>}
      </SelectField>
      <div className="flex gap-3 items-end flex-wrap">
        <label>Monthly read cap<Input type="number" min={budget?.used} max={120} value={limit} onChange={e => setLimit(e.target.value)} /></label>
        <Button variant="secondary" disabled={!budget || !limit || !Number.isSafeInteger(+limit) || +limit < (budget?.used ?? 0) || +limit > 120}
          onClick={() => void navigator.locks.request(key, () => {
            const saved = ledger(key);
            if (+limit < saved.used) throw Error("Reservations exceed this cap.");
            saved.limit = +limit;
            localStorage.setItem(key, JSON.stringify(saved));
            setBudget(saved);
          }).catch(e => setError(e.message))}>Apply private cap</Button>
        <Button disabled={!plan || !budget || +limit !== budget.limit || agent?.enabled === false}
          onClick={() => void run()}>Run metric check</Button>
      </div>
    </fieldset>
    {budget && <p>Private to this browser · {month()} UTC · {budget.used} / {budget.limit} reads reserved · Includes uncertain submissions</p>}
    {status && <strong role="status">{status}</strong>}
    {error && <p role="alert">{error}</p>}
    <ol aria-label="Read trace" className="grid gap-2">{findings.map(({ job, role, measure, result }) =>
      <li className="rounded border p-3" key={job.id}>
        <strong>{role} · {measure} · {result}</strong>
        <p>Approved metric read · {job.id.slice(0, 12)} · {job.events.map(e => e.status).filter((status, i, all) => i === 0 || status !== all[i - 1]).join(" → ")}</p>
        <p>{job.charged} reserved · {job.samples.map(s => s.value).join(" · ")}</p>
      </li>)}</ol>
    {agent && budget && <LocalRoutingPilot />}
  </section>;
}

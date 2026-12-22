"use client";

import { useRef, useState, useSyncExternalStore } from "react";

import { Card, Chip, MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { Checkbox, Radio } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { getApiBase } from "@/lib/config";
import { formatTimestampWithOffset } from "@/lib/format";
import { getActiveWorkspace, WORKSPACE_EVENT } from "@/lib/workspace";

import { f2, pct } from "./shared";

type Check = {
  errors: string[]; error_count?: number; excluded: string[];
  windows: { split: string; start: string; cutoff: string; positives: number; groups: string[]; segments: Record<string, number> }[];
};
type Receipt = { at: string; receipt: { owner: string; plan: {
  purpose: string; metric: string; capacity: number; min_gain: number; max_ms: number; min_segment: number; max_cost: number;
} } };
type Run = Receipt & { run_id: string; score: number };
type Scores = { reviewed: number; hits: number; precision: number; recall: number; cost: number; segments: Record<string, number | null> };
type Audit = Partial<Receipt> & {
  verified: boolean; keep_current: boolean; reasons: string[]; results?: Record<string, Scores>;
  score?: number; lower?: Record<string, number>; ms?: number; weeks?: number;
};
const header = "id,entity,linked,segment,split,predict,known,label_at,label,current,signal";
const fields = [
  ["capacity", "Weekly reviews", 2, 1, 5000, 1],
  ["false_cost", "Cost per false alarm", 10, 0, 1e9, "any"],
  ["max_cost", "Total false alarm budget", 100, 0, 1e12, "any"],
  ["max_ms", "Batch scoring limit (ms)", 100, 0.000001, 1e6, "any"],
  ["min_gain", "Minimum gain (0–1)", 0.05, 0, 1, "any"],
  ["min_segment", "Minimum segment recall (0–1)", 0.1, 0, 1, "any"],
] as const;

async function post<T>(action: string, body: object): Promise<T> {
  const res = await fetch(`${getApiBase()}/ai-factory/reliability/${action}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) {
    const { detail } = await res.json().catch(() => ({}));
    throw new Error(typeof detail === "string" ? detail : "Unable to complete the check. Review the inputs and workspace.");
  }
  return res.json();
}

function subscribeWorkspace(update: () => void) {
  window.addEventListener(WORKSPACE_EVENT, update);
  return () => window.removeEventListener(WORKSPACE_EVENT, update);
}

export function ReliabilityTab({ allowed }: { allowed: boolean }) {
  const workspace = useSyncExternalStore(subscribeWorkspace, getActiveWorkspace, () => "");
  return <TrialForm key={workspace} allowed={allowed} />;
}

function TrialForm({ allowed }: { allowed: boolean }) {
  const file = useRef<HTMLInputElement>(null);
  const [csv, setCsv] = useState("");
  const [asOf, setAsOf] = useState(() => new Date().toISOString().slice(0, 10));
  const [age, setAge] = useState("7");
  const [check, setCheck] = useState<Check>();
  const [run, setRun] = useState<Run>();
  const [id, setId] = useState("");
  const [score, setScore] = useState("");
  const [audit, setAudit] = useState<Audit>();
  const [authorized, setAuthorized] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const cohort = { csv_text: csv, as_of: asOf, max_age: Number(age) };

  function reset() {
    setCheck(undefined); setRun(undefined); setAuthorized(false); setAudit(undefined);
    setId(""); setScore(""); setError("");
  }
  async function perform(action: () => Promise<void>) {
    setBusy(true); setError(""); setAudit(undefined);
    try { await action(); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }
  return (
    <div className="aug-fs-sm" style={{ display: "grid", gap: 18, overflowWrap: "anywhere", gridTemplateColumns: "minmax(0,1fr)" }}>
      <Card label="Check a customer cohort" right="Private trial · no deployment">
        <p>Paste approved CSV or choose a file. Use one prediction per row, ISO dates, a unique id, a customer entity and an optional reviewed alias in linked.</p>
        <code>{header}</code>
        <p style={MUTED}>Use train, tune and test in time order. Set predict to the forecast date, known to when both scores were available and label_at to the complete outcome date. Label is 0 or 1. Higher current scores receive priority today. The simple rule ranks signal highest first. Extra numeric fields each need a matching field_at date.</p>
        <form onSubmit={e => {
          e.preventDefault(); reset();
          void perform(async () => setCheck(await post<Check>("check", cohort)));
        }}>
          <Textarea aria-label="Cohort CSV" required disabled={busy} value={csv} placeholder={header} rows={5}
            onChange={e => { reset(); setCsv(e.target.value); }} />
          <div style={{ ...ROW, marginTop: 12, alignItems: "end" }}>
            <input hidden type="file" accept=".csv,text/csv" ref={file} aria-label="Cohort file" disabled={busy} onChange={e => {
              const selected = e.target.files?.[0];
              e.target.value = "";
              if (selected) void perform(async () => {
                reset(); setCsv("");
                if (selected.size > 500000) throw new Error("Choose a CSV up to 500 KB.");
                setCsv(await selected.text());
              });
            }} />
            <Button type="button" variant="secondary" disabled={busy} onClick={() => file.current?.click()}>Choose CSV</Button>
            <label>Evidence through<Input type="date" required disabled={busy} value={asOf} onChange={e => { reset(); setAsOf(e.target.value); }} /></label>
            <label>Max input age (days)<Input type="number" min={0} max={3650} required disabled={busy} value={age} onChange={e => { reset(); setAge(e.target.value); }} /></label>
            <Button type="submit" disabled={busy || !csv.trim()}>Check cohort</Button>
          </div>
        </form>
      </Card>
      {check && <Card label="Customer and time splits" right={<Chip tone={check.errors.length ? "amber" : "up"}>{check.errors.length ? "Blocked" : "Ready for review"}</Chip>}>
        {!!check.errors.length && <Callout tone="amber"><div role="alert">
          {check.errors.map((message, i) => <div key={i}>{message}</div>)}
          {(check.error_count ?? 0) > check.errors.length && <div>Showing the first {check.errors.length} of {check.error_count} problems.</div>}
        </div></Callout>}
        <p style={MUTED}>Each linked customer contributes their earliest complete prediction. Labels must mature before the next split, or by the final evidence date.</p>
        {check.windows.map(w => <details key={w.split}>
          <summary><b>{w.split}</b> · from {w.start} {w.split === "test" ? "through" : "until (excluding)"} {w.cutoff} · {w.groups.length} customers · {w.positives} positive</summary>
          <p>{Object.entries(w.segments).map(([s, n]) => `${s} (${n})`).join(" · ")}</p>
          <p>Customer groups · {w.groups.join(", ")}</p>
        </details>)}
        {!!check.excluded.length && <details><summary>{check.excluded.length} excluded rows</summary>
          {check.excluded.map((reason, i) => <div key={i}>{reason}</div>)}</details>}
      </Card>}
      {check && !check.errors.length && !run && <Card label="Agree on the decision before fitting">
        <form onChange={e => {
          if (e.target instanceof HTMLInputElement && e.target.type !== "checkbox") setAuthorized(false);
        }} onSubmit={e => {
          e.preventDefault();
          const data = new FormData(e.currentTarget);
          const limits = Object.fromEntries(fields.map(([name]) => [name, Number(data.get(name))]));
          void perform(async () => {
            const result = await post<Run>("run", { ...cohort, ...limits, authorized, purpose: data.get("purpose"), metric: data.get("metric") });
            setRun(result); setId(result.run_id); setScore(String(result.score));
          });
        }}>
          <label>Approved purpose and outcome window<Input name="purpose" required maxLength={240} disabled={busy} placeholder="Prioritize orders at risk of missing shipment within six days" /></label>
          <p>We recommend recall at weekly capacity. It measures how many positive outcomes the queue catches. Precision measures how often a review finds one. Each false alarm consumes a review and adds cost.</p>
          <div style={ROW}>
            <label><Radio name="metric" value="recall" defaultChecked disabled={busy} /> Recall</label>
            <label><Radio name="metric" value="precision" disabled={busy} /> Precision</label>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,210px),1fr))", gap: 10, marginBlock: 12 }}>
            {fields.map(([name, label, value, min, max, step]) => <label key={name}>{label}
              <Input type="number" name={name} required disabled={busy} min={min} max={max} step={step} defaultValue={value} /></label>)}
          </div>
          <p style={MUTED}>Save the run ID and exact score for later verification. This locks the final customer set. We fit a nearest-centroid model, choose weights on tune, and score all three approaches on the same weekly test queues. Encrypted receipts include predictions and outcomes.</p>
          <div style={ROW}>
            <label><Checkbox checked={authorized} disabled={busy} onChange={e => setAuthorized(e.target.checked)} /> I approve these terms and am authorized to train for this purpose.</label>
            <Button type="submit" disabled={busy || !authorized || !allowed}>Record choice and run</Button>
          </div>
        </form>
      </Card>}
      <Card label="Verify a reported result">
        {run && id.trim() === run.run_id && <p>Registered by {run.receipt.owner} at {formatTimestampWithOffset(run.at)} · {run.receipt.plan.metric} at {run.receipt.plan.capacity} reviews per week · reported {pct(run.score)}</p>}
        <form style={{ ...ROW, alignItems: "end" }} onSubmit={e => {
          e.preventDefault();
          void perform(async () => setAudit(await post<Audit>("verify", { run_id: id.trim(), score: Number(score) })));
        }}>
          <label style={{ flex: "1 1 280px" }}>Run ID<Input required value={id} disabled={busy} onChange={e => { setId(e.target.value); setAudit(undefined); }} /></label>
          <label>Reported score (0–1)<Input type="number" required min={0} max={1} step="any" value={score} disabled={busy} onChange={e => { setScore(e.target.value); setAudit(undefined); }} /></label>
          <Button type="submit" disabled={busy || !id.trim() || !score}>Verify evidence</Button>
          {run && <Button type="button" variant="secondary" disabled={busy} onClick={() => {
            setId(run.run_id); setScore(String(run.score)); setAudit(undefined);
          }}>Restore report</Button>}
        </form>
        {audit && <AuditResult audit={audit} />}
      </Card>
      {busy && <div role="status">Working…</div>}
      {error && <Callout tone="red"><span role="alert">{error}</span></Callout>}
    </div>
  );
}

function AuditResult({ audit }: { audit: Audit }) {
  const plan = audit.receipt?.plan;
  return <div style={{ marginTop: 12 }}>
    <Callout tone={audit.keep_current ? "amber" : "green"}><div role="status">
      <b>{audit.verified ? "Evidence verified" : "Verification failed"} · {audit.keep_current ? "Keep current approach" : "Eligible for human review"}</b>
      {audit.reasons.map((reason, i) => <div key={i}>{reason}</div>)}
    </div></Callout>
    {audit.results && <>
      {plan && <p style={{ marginTop: 10 }}><b>{plan.purpose}</b> · {plan.metric} at {plan.capacity} reviews per week<br />
        Limits agreed before fitting · gain above {pct(plan.min_gain)} · segment recall at least {pct(plan.min_segment)} · false alarm budget {f2(plan.max_cost)} · batch limit {plan.max_ms} ms</p>}
      <p>Recomputed score {audit.score} · {audit.weeks} test {audit.weeks === 1 ? "week" : "weeks"} · batch scoring {audit.ms} ms</p>
      <Table><caption className="sr-only">Held-out comparison</caption><TableHeader><TableRow>
        {["Approach", "Reviews", "Hits", "Recall", "Precision", "False alarm cost", "Segment recall"].map(h => <TableHead key={h}>{h}</TableHead>)}
      </TableRow></TableHeader><TableBody>
        {Object.entries(audit.results).map(([method, r]) => <TableRow key={method}>
          <TableCell>{method}</TableCell><TableCell>{r.reviewed}</TableCell><TableCell>{r.hits}</TableCell>
          <TableCell>{pct(r.recall)}</TableCell><TableCell>{pct(r.precision)}</TableCell><TableCell>{f2(r.cost)}</TableCell>
          <TableCell>{Object.entries(r.segments).map(([s, v]) => `${s} ${pct(v)}`).join(" · ")}</TableCell>
        </TableRow>)}
      </TableBody></Table>
      <p style={{ ...MUTED, marginBlock: 10 }}>95% lower bounds for gain, assuming independent weeks · {Object.entries(audit.lower ?? {}).map(([s, v]) => `vs ${s} ${pct(v)}`).join(" · ")}</p>
      <details><summary>Execution receipt and predictions</summary><pre style={{ whiteSpace: "pre-wrap", maxHeight: 340, overflow: "auto" }} tabIndex={0} aria-label="Recorded evidence">{JSON.stringify(audit, null, 2)}</pre></details>
    </>}
  </div>;
}

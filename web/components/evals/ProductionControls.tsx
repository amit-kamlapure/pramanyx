"use client";

import { useEffect, useState } from "react";
import { Chip, MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { SelectField } from "@/components/ui/select";
import { countNoun, formatDateTime } from "@/lib/format";
import { fastApiError } from "@/lib/api";

export type Gate = {
  verdict: "Passed" | "Blocked" | "Unverified" | "Inconclusive";
  comparable: number; lost: number; recovered: number; floor: number; allowance: number;
};
type Measurement = {
  run: { id: string; at: string; kind?: string; version?: string; verified?: boolean; baseline?: string };
  answers: { case: string; question?: string; status: string }[];
  summary: { gate?: Gate };
};
type Schedule = {
  id: string; enabled: boolean; running: boolean; due: string; last_at: string; outcome: string; report: string;
  baseline: string; hours: number; floor: number; allowance: number; pause_on_failure: boolean;
};
type Routing = {
  live: string; stamp: string; blocked: string; workspace: string; workspace_id: string; connections: number;
  trained?: boolean;
  review?: {
    id: string; action: "Promote" | "Roll back"; requester: string; approved: boolean; can_review: boolean;
    mine: boolean; declined: boolean; report_id: string;
    expires: number; gate: Partial<Gate>; from_version: string; to_version: string;
    from_checkpoint: string; to_checkpoint: string;
  };
  release_report?: string; manual_only: boolean; local_operator: boolean;
  options: { version: string; label: string }[]; rollback: boolean;
  events: { id: string; action: string; at: string; version: string; previous: string }[];
};
type Settings = { live: string; schedule?: Schedule; unavailable: string; signed_in: boolean; deployment?: Routing };
type Props = {
  url: string; agent: string; busy: boolean; reports: Measurement[];
  describe: (index: number) => string;
  submit: (path: string, body: object, ids?: string[]) => void;
};
const grid = { display: "grid", gap: 10, gridTemplateColumns: "minmax(0, 1fr)" };
const version = (id: string) => "Version " + id.slice(0, 8);
const cadence = (n: number) => n === 1 ? "Hourly" : n === 24 ? "Daily" : "Weekly";

export function GateResult({ gate }: { gate: Gate }) {
  return <div style={ROW}>
    <Chip tone={gate.verdict === "Passed" ? "up" : gate.verdict === "Blocked" ? "down" : "amber"}>Regression check · {gate.verdict}</Chip>
    <span>{countNoun(gate.comparable, "comparable case")} · {countNoun(gate.lost, "regression")} · {gate.recovered} recovered</span>
    <span style={MUTED}>Minimum {gate.floor}% · {countNoun(gate.allowance, "regression")} allowed</span>
    {gate.verdict === "Inconclusive" && <span>Reference rows changed or a case was unscored. Review a fresh baseline.</span>}
    {gate.verdict === "Unverified" && <span>The serving version could not be verified for every answer.</span>}
  </div>;
}

export function ProductionControls(props: Props) {
  const [settings, setSettings] = useState<Settings>();
  const [error, setError] = useState("");
  const { url, agent } = props;
  useEffect(() => {
    const controller = new AbortController();
    fetch(url + "/controls?agent_id=" + encodeURIComponent(agent), { signal: controller.signal, cache: "no-store" })
      .then(async res => {
        if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), "Controls unavailable"));
        return res.json();
      }).then(setSettings).catch(e => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [url, agent]);
  if (error) return <span role="alert">{error}</span>;
  if (!settings) return <span style={MUTED}>Reading evaluation controls…</span>;
  return <Controls {...props} settings={settings} />;
}

function VersionDetails({ url, agent, route, candidate }: {
  url: string; agent: string; route: Routing; candidate: string;
}) {
  const [bindings, setBindings] = useState<Record<string, { provider: string; model: string }>>();
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch(url + "/version-details?agent_id=" + encodeURIComponent(agent), { signal: controller.signal, cache: "no-store" })
      .then(res => {
        if (!res.ok) throw new Error();
        return res.json();
      }).then(data => { if (!controller.signal.aborted) setBindings(data); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [url, agent]);
  if (error) return <span role="alert">Version details unavailable. Refresh history to check access.</span>;
  if (!bindings) return <span role="status">Reading version details…</span>;
  const labels = new Map(route.options.map(o => [o.version, o.label]));
  labels.set(route.live, "Live");
  const ids = new Set([route.live, ...labels.keys(), ...Object.keys(bindings)]);
  return <div style={grid}>
    <span style={MUTED}>Configured inference routes. The result of each replay shows whether its version was verified.</span>
    {Array.from(ids).map(id => <div key={id} style={{ ...ROW, overflowWrap: "anywhere" }}>
      <strong>{labels.get(id) ?? "Earlier run"} · {version(id)}</strong>
      {candidate === id && <Chip>Selected</Chip>}
      {bindings[id] ? <span>Provider <code>{bindings[id].provider}</code> · Model <code>{bindings[id].model}</code></span>
        : <span style={MUTED}>Unavailable. Refresh history to update the version list.</span>}
    </div>)}
  </div>;
}

function Controls({ settings, agent, url, busy, reports, describe, submit }: Props & { settings: Settings }) {
  const { deployment: route, schedule, live } = settings;
  const manual = route?.manual_only;
  const request = route?.review;
  const waiting = !!request && !request.declined && (!request.approved || !request.mine);
  const approval = request?.approved && request.mine ? request : undefined;
  const [details, setDetails] = useState(false);
  const released = route?.release_report;
  const latest = released && reports.find(r => r.run.version === live && r.run.baseline === released &&
    (r.run.kind === "Check" || r.run.kind === "Scheduled"));
  const available = reports.filter(r => r.run.kind && (["Replay", "Check", "Scheduled"].includes(r.run.kind)
    || (r.run.kind === "Candidate" && r.run.id === released && r.run.verified && r.summary.gate?.verdict === "Passed")) && r.run.version === live
    && r.answers.every(a => a.status !== "unscored" && a.question));
  const [selected, setSelected] = useState("");
  const baseline = available.find(r => r.run.id === (selected || released)) ?? available[0];
  const [floor, setFloor] = useState(100);
  const [allowance, setAllowance] = useState(0);
  const [hours, setHours] = useState(24);
  const [pause, setPause] = useState(true);
  const [nextTick, setNextTick] = useState(false);
  const [candidate, setCandidate] = useState("");
  const [consent, setConsent] = useState(false);
  const [paid, setPaid] = useState(false);
  const [confirm, setConfirm] = useState("");
  const trial = reports.find(r => r.run.kind === (manual ? "Manual trial" : "Candidate")
    && (!approval?.report_id || r.run.id === approval.report_id));
  const gate = trial?.summary.gate;
  const promotable = !manual && trial?.run.verified && gate?.verdict === "Passed" && trial.run.version !== live &&
    route?.options.some(o => o.version === trial.run.version) && available.some(r => r.run.id === trial.run.baseline && r.run.verified);
  const review = () => { setConsent(false); setPaid(false); setConfirm(""); };
  const rules = { agent_id: agent, baseline: baseline?.run.id, floor, allowance, reviewed: true };
  const ids = baseline?.answers.map(a => a.case);
  const change = { workspace_id: route?.workspace_id, stamp: route?.stamp, confirmed: true };
  const release = approval ? { ...change, review_id: approval.id } : change;
  const running = schedule?.enabled;
  const blocked = Boolean(settings.unavailable);
  const launch = (path: string, body: object, cases?: string[]) => {
    review();
    if (manual) setCandidate("");
    submit(path, body, cases);
  };
  return <section aria-label="Continuous evaluation" style={{ ...grid, borderTop: "1px solid var(--divide)", paddingTop: 12 }}>
    <div style={ROW}>
      <strong>Continuous evaluation</strong>
      <Chip>Live · {version(live)}</Chip>
      <Chip tone={blocked ? "amber" : running ? "up" : "plain"}>
        {blocked ? "Scheduling unavailable" : schedule?.running ? "Running" : running ? cadence(schedule.hours) : "Schedule off"}
      </Chip>
      {running && <Button size="xs" variant="outline" disabled={busy}
        onClick={() => launch("/schedule/" + schedule.id, {})}>Stop schedule</Button>}
    </div>
    {route && (!manual || route.local_operator) && <details onToggle={e => setDetails(e.currentTarget.open)}>
      <summary style={{ cursor: "pointer" }}>Administrator version details</summary>
      {details && <VersionDetails url={url} agent={agent} route={route} candidate={candidate} />}
    </details>}
    {schedule && <div style={grid}>
      <div style={ROW}>
        <span>Baseline {schedule.baseline.slice(-6)} · {schedule.floor}% minimum · {countNoun(schedule.allowance, "regression")} allowed</span>
        {running && !blocked && <span>{schedule.running ? "A check is in progress" : "Next check · " + formatDateTime(schedule.due)}</span>}
        {schedule.outcome && <Chip tone={schedule.outcome === "Passed" ? "up" : "amber"}>{schedule.outcome}</Chip>}
        {schedule.last_at && <span>Last check · {formatDateTime(schedule.last_at)} {schedule.report && "· " + schedule.report.slice(-6)}</span>}
      </div>
      {running && <span style={MUTED}>{schedule.pause_on_failure ? "Pauses if a check does not pass." : "Continues after a scored regression."} Refresh history to see updates. Stopping allows an active answer to finish.</span>}
    </div>}
    {blocked ? <span style={MUTED}>{settings.unavailable}</span> : <span style={MUTED}>
      {settings.signed_in
        ? "Scheduled checks run as you in this workspace, even after sign-out. Each check verifies current membership and permissions."
        : "Scheduled checks run as the local operator while this server is running."}
      {" "}If access cannot be verified, the schedule pauses. Starting a schedule approves recurring query and model costs.
    </span>}
    {!baseline ? <span>Replay the current version above to establish a baseline with a reference for each question.</span> :
      <details open={!!schedule?.running || undefined}>
        <summary style={{ cursor: "pointer" }}>{manual ? "Regression controls · Manual trials only"
          : <>Regression controls and schedule{route && " · Evaluate a candidate"}</>}</summary>
        <div style={{ ...grid, paddingTop: 10 }}>
          <div style={ROW}>
            <strong>Baseline</strong>
            <SelectField aria-label="Check baseline" value={baseline.run.id} disabled={busy} style={{ maxWidth: "100%" }}
              onChange={e => { setSelected(e.target.value); setAllowance(0); review(); }}>
              {available.map(r => <option key={r.run.id} value={r.run.id}>{r.run.id === released ? "Approved release · " : ""}{describe(reports.indexOf(r))}</option>)}
            </SelectField>
            {!baseline.run.verified && <Chip tone="amber">Serving version unverified · cannot promote</Chip>}
          </div>
          {baseline.answers.map(a => <div key={a.case} style={{ overflowWrap: "anywhere" }}>{a.question}</div>)}
          <div style={ROW}>
            <label style={ROW}>Minimum consistency
              <SelectField aria-label="Minimum consistency" value={String(floor)} disabled={busy}
                onChange={e => { setFloor(Number(e.target.value)); review(); }}>
                {[100, 90, 80, 75, 60, 50].map(n => <option key={n} value={String(n)}>{n}%</option>)}
              </SelectField>
            </label>
            <label style={ROW}>Allowed regressions
              <SelectField aria-label="Allowed regressions" value={String(allowance)} disabled={busy}
                onChange={e => { setAllowance(Number(e.target.value)); review(); }}>
                {Array.from({ length: baseline.answers.length + 1 }, (_, n) => <option key={n} value={String(n)}>{n}</option>)}
              </SelectField>
            </label>
          </div>
          <span style={MUTED}>A regression is a prior match that no longer matches. Errors block promotion. Changed references and unverified versions cannot pass.</span>
          <label style={ROW}><Checkbox checked={consent} disabled={busy} onChange={e => setConsent(e.target.checked)} />
            <span style={{ flex: 1 }}>I reviewed these questions and approve replay with live read-only queries and model costs for the action I choose.
              Configured fallback routes may receive requests. Fallback results are rejected.</span>
          </label>
          <div style={ROW}>
            <Button size="xs" disabled={busy || !consent} onClick={() => launch("/check", rules, ids)}>Check now</Button>
            {!running && !manual && !settings.unavailable && <>
              <SelectField aria-label="Check frequency" disabled={busy} value={String(hours)}
                onChange={e => setHours(Number(e.target.value))}>
                {[1, 24, 168].map(n => <option key={n} value={String(n)}>{cadence(n)}</option>)}
              </SelectField>
              <label style={ROW}><Checkbox checked={pause} disabled={busy} onChange={e => setPause(e.target.checked)} />Pause on failure</label>
              <label style={ROW}><Checkbox checked={nextTick} disabled={busy} onChange={e => setNextTick(e.target.checked)} />First check on next tick</label>
              <Button size="xs" disabled={busy || !consent} variant="outline"
                onClick={() => launch("/schedule", { ...rules, hours, pause_on_failure: pause, next_tick: nextTick })}>Start schedule</Button>
            </>}
          </div>
          {route && baseline.run.id !== released && <div style={grid}>
            <strong>{manual ? "Manual candidate trial" : "Evaluate a candidate version"}</strong>
            {!baseline.run.verified && <span>Choose a verified baseline or replay a model-assisted question above to enable a trial.</span>}
            <span style={MUTED}>{manual
              ? "Choose a published option for one replay. See Administrator version details above to identify each option. Trials use your plan allowance and cannot change live routing or run on a schedule."
              : "Only this replay uses the candidate. Choose another configured slot or a saved entry from Settings → Inference."}</span>
            {route.options.length > 0 ? <div style={ROW}>
              <SelectField aria-label="Candidate version" value={candidate} disabled={busy}
                onChange={e => { setCandidate(e.target.value); review(); }}>
                <option value="">{manual ? "Choose a manual-only version" : "Choose a version"}</option>
                {route.options.map(o => <option key={o.version} value={o.version}>{o.label} · {version(o.version)}</option>)}
              </SelectField>
              <label style={ROW}><Checkbox checked={paid} disabled={busy || !candidate} onChange={e => setPaid(e.target.checked)} />
                {manual ? "I approve personal plan usage and possible paid fallback calls for this trial." : "Allow paid candidate calls"}
              </label>
              <Button size="xs" variant="outline" disabled={busy || !candidate || !consent || !baseline.run.verified || (manual && !paid)}
                onClick={() => launch("/candidate", { ...rules, version: candidate, allow_paid: paid, personal_trial: !!manual }, ids)}>
                {manual ? "Run manual trial" : "Run candidate evaluation"}
              </Button>
            </div> : <span>{!manual ? "No alternate version available on this route."
              : !route.local_operator ? "Only the local operator can run a personal trial."
              : "No cached alternative is available. Check your sign-in and published catalogue in Settings → Inference, then refresh history here."}</span>}
          </div>}
        </div>
      </details>}
    {route && <div style={grid}>
      <strong>{manual ? "Manual evaluations" : "Responder deployment"} · {route.workspace}</strong>
      {request && <section aria-label="ML release review" style={grid}>
        <div style={ROW}>
          <strong>{request.action} · MLflow v{request.from_version} → v{request.to_version}</strong>
          <Chip tone={request.approved ? "up" : request.declined ? "down" : "amber"}>
            {request.approved ? "Approved" : request.declined ? "Declined" : "Awaiting ML review"}
          </Chip>
        </div>
        <span>Requested by {request.requester.replace(/^user:/, "")}{!request.declined && <> · Expires {formatDateTime(new Date(request.expires * 1000).toISOString())}</>}</span>
        <span style={{ ...MUTED, overflowWrap: "anywhere" }}>
          Current checkpoint <code>{request.from_checkpoint}</code>
          <br />Proposed checkpoint <code>{request.to_checkpoint}</code>
        </span>
        {request.gate.verdict && <GateResult gate={request.gate as Gate} />}
        {request.mine && !request.declined && !route.blocked && <div style={ROW}>
          <Button size="xs" variant="outline" disabled={busy}
            onClick={() => launch("/model-review", { ...change, request_id: request.id, approve: false, cancel: true })}>
            Cancel release request
          </Button>
        </div>}
        {request.can_review && !route.blocked && <>
          <span>Approval lets the requester apply this change to all Responder jobs in {route.workspace}.</span>
          <div style={ROW}>
            <Button size="xs" disabled={busy} onClick={() => launch("/model-review", { ...change, request_id: request.id, approve: true })}>
              Approve {request.action === "Promote" ? "promotion" : "rollback"}
            </Button>
            <Button size="xs" variant="outline" disabled={busy} onClick={() => launch("/model-review", { ...change, request_id: request.id, approve: false })}>Decline</Button>
          </div>
        </>}
      </section>}
      {released && <div style={grid}>
        {latest && latest.summary.gate ? <>
          <span>Checked against approved release · {formatDateTime(latest.run.at)}</span>
          <GateResult gate={latest.summary.gate} />
          {latest.summary.gate.verdict === "Blocked" && route.rollback &&
            <strong>Review the failed cases before deciding whether to roll back.</strong>}
        </> : <span style={MUTED}>No recent check against this release in your visible history.</span>}
      </div>}
      {trial && trial.run.id !== released && gate && <><span>{manual ? "Latest manual trial" : "Latest candidate"} · {version(trial.run.version ?? "")} · {formatDateTime(trial.run.at)} · Baseline {trial.run.baseline?.slice(-6)}</span>
        <GateResult gate={gate} /></>}
      {route.blocked ? <span style={MUTED}>{route.blocked}</span> : <>
        <span style={MUTED}>Live changes affect new Responder jobs across {countNoun(route.connections, "connection")} in this workspace, including custom agents. Promotion requires a passing candidate and live baseline from the last 24 hours.</span>
        <div style={ROW}>
          {promotable && !waiting && approval?.action !== "Roll back" && <Button variant="outline" size="xs" disabled={busy} onClick={() => { setConfirm("promote"); setPaid(false); }}>Promote version</Button>}
          {route.rollback && !waiting && approval?.action !== "Promote" && <Button variant="outline" size="xs" disabled={busy} onClick={() => setConfirm("rollback")}>Roll back</Button>}
        </div>
        {confirm && <div style={ROW}>
          {route.trained && !request?.approved && <span>A designated ML reviewer must approve this change before you apply it.</span>}
          <strong>{confirm === "promote" ? "Promote " + version(trial?.run.version ?? "") : "Restore the previous routing"} for all Responder jobs in {route.workspace}?</strong>
          {confirm === "promote" && <label style={ROW}><Checkbox checked={paid} disabled={busy} onChange={e => setPaid(e.target.checked)} />Allow paid live calls</label>}
          <Button size="xs" disabled={busy} onClick={() => confirm === "promote"
            ? launch("/promote", { ...release, agent_id: agent, report: trial?.run.id, allow_paid: paid })
            : launch("/rollback", release)}>{route.trained && !request?.approved ? "Request ML review" :
              confirm === "promote" ? "Confirm promotion" : "Confirm rollback"}</Button>
          <Button size="xs" disabled={busy} variant="ghost" onClick={() => setConfirm("")}>Cancel</Button>
        </div>}
      </>}
      {route.events.map(e => <span style={MUTED} key={e.id}>{formatDateTime(e.at)} · {e.action} · {version(e.previous)} → {version(e.version)}</span>)}
    </div>}
  </section>;
}

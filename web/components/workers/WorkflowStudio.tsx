"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTimestamp } from "@/lib/format";
import { openInApp } from "@/lib/addressOnce";
import { getActiveWorkspace } from "@/lib/workspace";
import { request } from "./workerClient";

type Evaluation = {
  id: string; by: string; active: number; previous: number; correct: number; passed: boolean; reason: string;
  cases: { expected: boolean; prior: boolean; candidate: boolean; active: boolean | null }[];
};
type Revision = {
  number: number; goal: string; author: string; method: string; direction: string; limit: string;
  agent?: string; agent_revision?: string; model?: string; based_on?: number;
  evaluation?: Evaluation; rejected?: boolean; automatic?: boolean; training_scores?: Record<string, number>;
  test?: { value: string; flagged: boolean }; activated?: boolean;
};
type App = { title: string; view: string; note: string };
export type RuleResult = {
  schema: string; plan: string; metric_version?: number;
  revision: number; label: string; metric: string; source: string; values: string[];
  model: string; authors: { id: string; name: string; revision: string }[];
  versions: Revision[]; active: number; token: string | null;
  runs: { id: string; version: number; value: string; flagged?: boolean }[];
  events: { action: string; by: string; at: number; version: number; evaluation?: Evaluation; approved?: string }[];
  app: string | null; review?: App & { approval: string };
  releases: (App & { version: number; artifact: string; restored?: number })[];
};
type Result = RuleResult;
type Act = (action: string, fields?: object) => void;
const muted = { color: "var(--t2)" };
const line = "flex flex-wrap items-center gap-2";
const verdict = (flag: boolean) => flag ? "Needs review" : "Within rule";

function ImprovementReview({ item, data, busy, act, search = false }: { item: Revision; data: Result; busy: boolean; act: Act; search?: boolean }) {
  const [labels, setLabels] = useState(() => data.values.map(() => ""));
  const report = search ? undefined : item.evaluation;
  const version = item.number;
  const compareActive = !!report?.active && report.active !== item.based_on;
  const stale = item.automatic && !report && !search;
  return <section className="grid gap-2" aria-label={search ? "Rule search" : `Review improvement v${version}`}>
    {!search && <strong>Review v{version} against v{item.based_on}</strong>}
    {search && <p style={muted}>Compare latest, minimum, maximum and average locally. Keep the same threshold and direction.
      The last sample tests the selected rule. Approval is required before activation.</p>}
    {!search && item.training_scores && <p style={muted}>
      Training matches · {Object.entries(item.training_scores).map(([method, score]) =>
        `${method} ${score}/${data.values.length - 1}`).join(" · ")}.
      {" "}The last sample was held back until {item.method} was selected.
    </p>}
    {stale && <p>The saved comparison expired. Reject this proposal and collect fresh samples.</p>}
    {!report && !search && !stale && <p style={muted}>Choose what should happen after each sample, using all values up to that point.
      The proposal must match every verdict and correct at least one mistake in v{item.based_on}.</p>}
    {!stale && <div className="overflow-x-auto">
      <Table>
        <TableHeader><TableRow>
          <TableHead>Saved values so far</TableHead><TableHead>Expected</TableHead>
          {report && <><TableHead>v{item.based_on}</TableHead>
            {compareActive && <TableHead>Active v{report.active}</TableHead>}
            <TableHead>Proposed v{version}</TableHead></>}
        </TableRow></TableHeader>
        <TableBody>{data.values.map((_, i) => {
          const result = report?.cases[i];
          return <TableRow key={i}>
            <TableCell>{data.values.slice(0, i + 1).join(" · ")}{(search || item.automatic) && i === data.values.length - 1 && " · Final check"}</TableCell>
            {result ? <>
              <TableCell>{verdict(result.expected)}</TableCell><TableCell>{verdict(result.prior)}</TableCell>
              {compareActive && <TableCell>{verdict(!!result.active)}</TableCell>}
              <TableCell>{verdict(result.candidate)}{result.candidate !== result.expected && " · Mismatch"}</TableCell>
            </> : <TableCell>
              <SelectField aria-label={`Expected verdict after sample ${i + 1} for v${version}`} disabled={busy}
                value={labels[i]} onChange={e => setLabels(labels.map((v, j) => i === j ? e.target.value : v))}>
                <option value="">Choose verdict</option>
                <option value="flag">Needs review</option><option value="pass">Within rule</option>
              </SelectField>
            </TableCell>}
          </TableRow>;
        })}</TableBody>
      </Table>
    </div>}
    {report && <p role="status">Matched {report.previous}/{report.cases.length} → {report.correct}/{report.cases.length}
      {" · "}{report.by} · {report.id.slice(0, 12)} · {report.passed ?
        (data.active ? `Approval replaces v${data.active} for future runs.` : "Approval makes this rule active for future runs.") :
        report.reason + (item.automatic ? " Collect fresh samples." : " Retest to revise the expected verdicts.")}</p>}
    <div className={line}>
      {search && <Button disabled={busy || labels.includes("")}
        onClick={() => act("optimize", { version, expected: labels.map(v => v === "flag") })}>Find and test a rule</Button>}
      {!search && !stale && !report && <Button disabled={busy || labels.includes("")}
        onClick={() => act("evaluate", { version, expected: labels.map(v => v === "flag") })}>Evaluate v{version}</Button>}
      {report?.passed && <Button disabled={busy} onClick={() => act("promote", { version, token: report.id })}>
        Approve and activate v{version}</Button>}
      {!search && <Button variant="secondary" disabled={busy} onClick={() => act("reject", { version })}>Reject v{version}</Button>}
    </div>
  </section>;
}

function AppDraft({ data, act, busy, connection }: { data: Result; act: Act; busy: boolean; connection: string }) {
  const live = data.releases.at(-1);
  const [draft, set] = useState<App | undefined>(data.review ?? live);
  const proposal = data.review;
  const approved = proposal && draft && proposal.title === draft.title.trim() &&
    proposal.view === draft.view && proposal.note === draft.note.trim();
  const params = new URLSearchParams({ tab: "dashboards", conn: connection, dashboard: data.app ?? "" });
  const workspace = getActiveWorkspace();
  if (workspace) params.set("workspace_id", workspace);
  return <section className="grid gap-3" aria-label="Generated app">
    <p>Build an editable canvas with a governed metric and an optional note. Only you can open this release.
      Apps checks your access before showing the last saved sample.</p>
    {live && <div className={line}>
      <strong>Private release {live.version} · {live.title}</strong>
      {live.restored && <span>Restored from release {live.restored}</span>}
      <a className="underline" href={"/?" + params} target="_blank" rel="noreferrer">Open in Apps</a>
    </div>}
    {!draft ? <div><Button onClick={() => set({ title: (data.label + " review").slice(0, 80), view: "figure", note: "" })}>
      Generate app</Button></div> : <>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1">App title
          <Input maxLength={80} disabled={busy} value={draft.title} onChange={e => set({ ...draft, title: e.target.value })} />
        </label>
        <div className="grid gap-1">Metric display
          <SelectField aria-label="Metric display" disabled={busy} value={draft.view} onChange={e => set({ ...draft, view: e.target.value })}>
            <option value="figure">Figure</option><option value="table">Table</option>
          </SelectField>
        </div>
      </div>
      <label className="grid gap-1">Canvas note
        <Input maxLength={500} disabled={busy} placeholder="Optional guidance for the reviewer" value={draft.note}
          onChange={e => set({ ...draft, note: e.target.value })} />
      </label>
      <div className="grid gap-2">
        <strong>{draft.title}</strong>
        <p style={muted}>Preview from the last saved sample · {data.metric}</p>
        {draft.view === "figure" ? <p>{data.label} · <strong className="text-2xl">{data.values.at(-1)}</strong></p> :
          <Table><TableHeader><TableRow><TableHead>{data.label}</TableHead></TableRow></TableHeader>
            <TableBody><TableRow><TableCell>{data.values.at(-1)}</TableCell></TableRow></TableBody></Table>}
        {draft.note && <p className="break-words">{draft.note}</p>}
      </div>
      <div className={line}>
        <Button disabled={busy || !draft.title.trim() || !!approved} onClick={() => act("review_app", {title: draft.title, note: draft.note, view: draft.view})}>Review app changes</Button>
        {approved && <Button disabled={busy} onClick={() => act("release_app", { token: proposal.approval })}>Release to my Apps</Button>}
      </div>
      {approved && <div className="grid gap-1" role="status">
        <strong>Review · {proposal.approval.slice(0, 12)}</strong>
        <p>{live?.title ?? "New app"} → {proposal.title} · {live?.view ?? "New display"} → {proposal.view}</p>
        <p className="break-words">Note · {live?.note || "None"} → {proposal.note || "None"}</p>
        <p>Saved sample · {data.metric} · Private · No actions</p>
      </div>}
    </>}
    {data.releases.slice(0, -1).map(r => <div className={line} key={r.artifact}>
      <span>Release {r.version} · {r.title} · {r.view}</span>
      <Button variant="secondary" disabled={busy} onClick={() => { set(r); act("rollback_app", { version: r.version }); }}>
        Roll back app to {r.version}</Button>
    </div>)}
  </section>;
}

export function WorkflowStudio({ url, connection, autoOpen = false }: { url: string; connection: string; autoOpen?: boolean }) {
  const [data, show] = useState<Result>();
  const [busy, wait] = useState(autoOpen);
  const [error, fail] = useState("");
  const [goal, write] = useState("");
  const [prior, revise] = useState(0);
  const [author, choose] = useState("");
  const agent = data?.authors?.find(a => a.id === author);
  const base = data?.versions[prior - 1];
  const changedAgent = !!base?.agent_revision && agent?.revision !== base.agent_revision;
  const [apps, switchTo] = useState(false);
  const [permit, hold] = useState("");
  const [expired, expire] = useState(false);
  const run = data?.runs.at(-1);
  const active = data?.versions.find(v => v.number === data.active);
  const pending = run && run.flagged === undefined;
  useEffect(() => {
    if (!autoOpen) return;
    const controller = new AbortController();
    const { signal } = controller;
    void request<Result>(url, undefined, signal)
      .then(result => { if (!signal.aborted) show(result); })
      .catch(error => { if (!signal.aborted) fail(error.message); })
      .finally(() => { if (!signal.aborted) wait(false); });
    return () => controller.abort();
  }, [url, autoOpen]);

  async function act(action?: string, fields?: object) {
    wait(true);
    fail("");
    try {
      const next = await request<Result>(url, action ? { action, revision: data?.revision, ...fields } : undefined);
      show(next);
      if (action === "improve") { revise(0); write(""); }
      if (next.token) hold(next.token);
      if (next.token || !action || action === "expire") expire(action === "expire");
      if (!action || action === "restore" || action === "start") hold("");
      if (!next.app) switchTo(false);
    } catch (e) {
      fail((e as Error).message);
      if (!action) show(undefined);
    } finally { wait(false); }
  }
  return <section aria-label="Rule testing" className="grid gap-3 min-w-0">
    <div className={line}>
      <Button disabled={busy} variant={data ? "secondary" : "default"} onClick={() => void act()}>
        {data ? "Refresh rule" : busy ? "Loading workflow…" : "Open workflow studio"}</Button>
      {!data && <span style={muted}>Build a review workflow or generate a private app from these samples.</span>}
      {data && <>
        <Button variant="secondary" aria-pressed={!apps} onClick={() => switchTo(false)}>Rule</Button>
        {data.app && <Button variant="secondary" aria-pressed={apps} onClick={() => switchTo(true)}>Create an app</Button>}
        <span style={muted}>Saved inputs · {data.source.slice(0, 10)} · {data.values.join(" · ")}</span>
      </>}
    </div>
    {error && <p role="alert">{error}</p>}
    {data && (apps ? <AppDraft data={data} connection={connection} act={act} busy={busy} /> : <>
      <h3 className="font-semibold">{data.label} · {data.active ? "Active revision " + data.active : "No active revision"}</h3>
      <div className={line}>
        <SelectField aria-label="Workflow author" disabled={busy || !!base?.agent} value={author} onChange={e => choose(e.target.value)}>
          <option value="">Local rule planner</option>
          <option value="coworker">Coworker</option>
          {data.authors?.map(a => <option key={a.id} value={a.id}>{a.name} · {a.revision.slice(0, 8)}</option>)}
        </SelectField>
        {!!prior && <Button variant="ghost" disabled={busy} onClick={() => { revise(0); write(""); }}>Cancel v{prior} revision</Button>}
        <Input className="flex-1" aria-label="Workflow goal" disabled={busy} value={goal} maxLength={500}
          placeholder={author ? "Warn if the highest sample exceeds 50" : "Flag any above 50"} onChange={e => write(e.target.value)} />
        {author ? <Button disabled={busy || !goal.trim() || !data.model || changedAgent || (author !== "coworker" && !agent)}
          onClick={() => void act(prior ? "improve" : "generate", { version: prior, goal, author, agent_revision: agent?.revision ?? "", model: data.model })}>
          {prior ? "Propose and test" : "Ask agent to draft"}</Button> :
          <Button disabled={busy || !goal.trim()} onClick={() => void act(prior ? "improve" : "generate", { version: prior, goal })}>
            {prior ? "Propose and test" : "Draft rule"}</Button>}
      </div>
      {changedAgent && <p role="alert">The original agent revision is unavailable. Start a new workflow draft.</p>}
      <p style={muted}>{author ? data.model ?
        <>One request to {data.model} sends your goal{prior ? " and prior rule" : ""}{agent && " and agent instructions"} without saved samples. Usage may incur charges. Review and test before activation.</>
        : "No governed model available here. Choose the local rule planner or check Coworker access."
        : "Choose any, every, average or latest, followed by above or below a number. The local planner reads saved samples only."}</p>
      {!!data.versions.length && <div className="overflow-x-auto">
        <Table aria-label="Compare workflow revisions">
          <TableHeader><TableRow><TableHead>Revision</TableHead><TableHead>Goal and generated steps</TableHead>
            <TableHead>Saved input test</TableHead><TableHead>Actions</TableHead></TableRow></TableHeader>
          <TableBody>{data.versions.map(v => <TableRow key={v.number}>
            <TableCell>v{v.number}{v.number === data.active && " · Active"}{v.rejected && " · Rejected"}</TableCell>
            <TableCell>{v.based_on && <small>Based on v{v.based_on} · </small>}{v.goal}
              <p style={muted}>{v.author}{v.agent_revision && " · " + v.agent_revision.slice(0, 8)}{v.model && " · " + v.model}</p>
              <p style={muted}>{v.method} → {v.direction} {v.limit} → verdict</p></TableCell>
            <TableCell>{v.test ? v.test.value + " · " + verdict(v.test.flagged) : "Untested"}</TableCell>
            <TableCell>{!v.rejected && <div className={line}>
              {(!v.automatic || v.activated) && <Button variant="secondary" disabled={busy}
                onClick={() => void act("test", { version: v.number })}>Test v{v.number}</Button>}
              {v.test && (!v.automatic || v.activated) && <Button variant="secondary" disabled={busy || !!prior}
                onClick={() => { revise(v.number); choose(v.agent || author); write(""); }}>
                Improve v{v.number}</Button>}
              {v.number !== data.active && (!v.based_on || v.activated) && <Button disabled={busy || !v.test}
                onClick={() => void act(v.activated ? "rollback" : "activate", { version: v.number })}>
                {v.activated ? "Roll back to v" : "Activate v"}{v.number}</Button>}
            </div>}</TableCell>
          </TableRow>)}</TableBody>
        </Table>
      </div>}
      {data.values.length >= 3 && data.active > 0 && !data.versions[data.active - 1]?.agent &&
        !data.versions.some(v => v.automatic && v.based_on === data.active) &&
        <details key={data.active}>
          <summary>Find a better rule for v{data.active}</summary>
          <ImprovementReview item={data.versions[data.active - 1]} data={data} busy={busy} act={act} search />
        </details>}
      {data.versions.filter(v => v.based_on && !v.activated && !v.rejected).map(v =>
        <ImprovementReview key={v.number} item={v} data={data} busy={busy} act={act} />)}
      {active && <div className={line}>
        <strong>{active.method} {active.direction === "above" ? ">" : "<"} {active.limit}</strong>
        <span style={muted}>Equality does not trigger this rule.</span>
        {active.method === "last" && active.test && Number.isFinite(Number(active.limit)) ?
          <Button variant="secondary" onClick={() => openInApp("/?" + new URLSearchParams({
            tab:"monitors", conn:connection, ruleJob:url.split("/").at(-2)!, ruleRevision:String(data.revision),
            rulePlan:data.plan, ruleConnection:connection,
          }))}>Review as a recurring alert</Button> :
          <span style={muted}>Only tested latest-value rules can use a single-reading alert.</span>}
      </div>}
      {data.active > 0 && <div className={line}>
        <Button disabled={busy || pending} onClick={() => void act("start")}>Run to checkpoint</Button>
        <span style={muted}>Each step runs in a new process. Only numeric inputs and the rule cross into it.</span>
      </div>}
      {run && <div className="grid gap-2" aria-label="Isolated run">
        <strong>Run {run.id.slice(0, 8)} · Pinned v{run.version} · {pending ? "Checkpoint saved" : verdict(!!run.flagged)}</strong>
        <p>Step 1 · {data.versions[run.version - 1].method} = {run.value} · Step 2 · {pending ? "Waiting for fresh access" : "Restored and completed"}</p>
        {pending && <div className={line}>
          <Button disabled={busy} onClick={() => void act("authorize")}>Authorize for 60 seconds</Button>
          {expired && <span>Access expired</span>}
          {permit && !expired && <Button disabled={busy} variant="secondary" onClick={() => void act("expire")}>Expire access</Button>}
          <Button disabled={busy} variant="secondary" onClick={() => void act("restore", { token: permit })}>Restore checkpoint</Button>
        </div>}
      </div>}
      {!!data.events.length && <details><summary>Rule history</summary>
        {data.events.toReversed().map((event, i) => <div key={data.events.length - i}>
          {formatTimestamp(event.at * 1000)} · {event.by} · {event.action.replaceAll("_", " ")} {event.version ? "v" + event.version : ""}
          {event.evaluation && <details>
            <summary>{event.evaluation.id.slice(0, 12)} · {event.evaluation.previous} → {event.evaluation.correct}
              {" of "}{event.evaluation.cases.length} matched · {event.evaluation.reason || "Passed"}</summary>
            {event.evaluation.cases.map((c, n) => <p key={n}>
              After sample {n + 1} · Expected {verdict(c.expected)} · Original {verdict(c.prior)}
              {c.active !== null && ` · Active v${event.evaluation?.active} ${verdict(c.active)}`} · Proposed {verdict(c.candidate)}
            </p>)}
          </details>}
          {event.approved && <> · Approved {event.approved.slice(0, 12)}</>}
        </div>)}
      </details>}
    </>)}
  </section>;
}

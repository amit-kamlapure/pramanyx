"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTimestamp } from "@/lib/format";
import { getActiveWorkspace } from "@/lib/workspace";
import { request } from "./workerClient";

type Revision = {
  number: number; goal: string; author: string; method: string; direction: string; limit: string;
  agent_revision?: string; model?: string; based_on?: number;
  test?: { value: string; flagged: boolean }; activated?: boolean;
};
type App = { title: string; view: string; note: string };
type Result = {
  revision: number; label: string; metric: string; source: string; values: string[];
  model: string; authors: { id: string; name: string; revision: string }[];
  versions: Revision[]; active: number; token: string | null;
  runs: { id: string; version: number; value: string; flagged?: boolean }[];
  events: { action: string; by: string; at: number; version: number }[];
  app: string | null; review?: App & { approval: string };
  releases: (App & { version: number; artifact: string; restored?: number })[];
};
type Act = (action: string, fields?: object) => void;
const muted = { color: "var(--t2)" };
const line = "flex flex-wrap items-center gap-2";
const verdict = (flag: boolean) => flag ? "Needs review" : "Within rule";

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

export function WorkflowStudio({ url, connection }: { url: string; connection: string }) {
  const [data, show] = useState<Result>();
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [goal, write] = useState("");
  const [prior, revise] = useState(0);
  const [author, choose] = useState("");
  const agent = data?.authors?.find(a => a.id === author);
  const [apps, switchTo] = useState(false);
  const [permit, hold] = useState("");
  const [expired, expire] = useState(false);
  const run = data?.runs.at(-1);
  const pending = run && run.flagged === undefined;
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
  return <section aria-label="Workflow studio" className="grid gap-3 min-w-0">
    <div className={line}>
      <Button disabled={busy} variant={data ? "secondary" : "default"} onClick={() => void act()}>
        {data ? "Refresh workflow" : "Open workflow studio"}</Button>
      {!data && <span style={muted}>Build a review workflow or generate a private app from these samples.</span>}
      {data && <>
        <Button variant="secondary" aria-pressed={!apps} onClick={() => switchTo(false)}>Workflow</Button>
        {data.app && <Button variant="secondary" aria-pressed={apps} onClick={() => switchTo(true)}>App generator</Button>}
        <span style={muted}>Saved inputs · {data.source.slice(0, 10)} · {data.values.join(" · ")}</span>
      </>}
    </div>
    {error && <p role="alert">{error}</p>}
    {data && (apps ? <AppDraft data={data} connection={connection} act={act} busy={busy} /> : <>
      <h3 className="font-semibold">{data.label} · {data.active ? "Active revision " + data.active : "No active revision"}</h3>
      <div className={line}>
        <SelectField aria-label="Workflow author" disabled={busy || !!prior} value={author} onChange={e => choose(e.target.value)}>
          <option value="">Local rule planner</option>
          <option value="coworker">Coworker</option>
          {data.authors?.map(a => <option key={a.id} value={a.id}>{a.name} · {a.revision.slice(0, 8)}</option>)}
        </SelectField>
        {!!prior && <Button variant="ghost" disabled={busy} onClick={() => { revise(0); write(""); }}>Cancel v{prior} revision</Button>}
        <Input className="flex-1" aria-label="Workflow goal" disabled={busy} value={goal} maxLength={500}
          placeholder={author ? "Warn if the highest sample exceeds 50" : "Flag any above 50"} onChange={e => write(e.target.value)} />
        {author ? <Button disabled={busy || !goal.trim() || !data.model || (author !== "coworker" && !agent)}
          onClick={() => void act(prior ? "improve" : "generate", { version: prior, goal, author, agent_revision: agent?.revision ?? "", model: data.model })}>
          {prior ? "Propose and test" : "Ask agent to draft"}</Button> :
          <Button disabled={busy || !goal.trim()} onClick={() => void act("generate", { goal })}>Generate workflow</Button>}
      </div>
      <p style={muted}>{author ? data.model ?
        <>One request to {data.model} sends your goal{prior ? " and prior rule" : ""}{agent && " and agent instructions"} without saved samples. Usage may incur charges. Review and test before activation.</>
        : "No governed model available here. Choose the local rule planner or check Coworker access."
        : "Choose any, every, average or latest, followed by above or below a number. The local planner reads saved samples only."}</p>
      {!!data.versions.length && <div className="overflow-x-auto">
        <Table aria-label="Compare workflow revisions">
          <TableHeader><TableRow><TableHead>Revision</TableHead><TableHead>Goal and generated steps</TableHead>
            <TableHead>Saved input test</TableHead><TableHead>Actions</TableHead></TableRow></TableHeader>
          <TableBody>{data.versions.map(v => <TableRow key={v.number}>
            <TableCell>v{v.number}{v.number === data.active && " · Active"}</TableCell>
            <TableCell>{v.based_on && <small>Based on v{v.based_on} · </small>}{v.goal}
              <p style={muted}>{v.author}{v.agent_revision && " · " + v.agent_revision.slice(0, 8)}{v.model && " · " + v.model}</p>
              <p style={muted}>{v.method} → {v.direction} {v.limit} → verdict</p></TableCell>
            <TableCell>{v.test ? v.test.value + " · " + verdict(v.test.flagged) : "Untested"}</TableCell>
            <TableCell><div className={line}>
              <Button variant="secondary" disabled={busy} onClick={() => void act("test", { version: v.number })}>Test v{v.number}</Button>
              {data.model && v.test && <Button variant="secondary" disabled={busy || !!prior}
                onClick={() => { revise(v.number); choose(author || "coworker"); write(""); }}>
                Improve v{v.number}</Button>}
              {v.number !== data.active && <Button disabled={busy || !v.test}
                onClick={() => void act(v.activated ? "rollback" : "activate", { version: v.number })}>
                {v.activated ? "Roll back to v" : "Activate v"}{v.number}</Button>}
            </div></TableCell>
          </TableRow>)}</TableBody>
        </Table>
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
      {!!data.events.length && <details><summary>Workflow history</summary>
        {data.events.toReversed().map((event, i) => <p key={data.events.length - i}>
          {formatTimestamp(event.at * 1000)} · {event.by} · {event.action.replaceAll("_", " ")} {event.version ? "v" + event.version : ""}
        </p>)}
      </details>}
    </>)}
  </section>;
}

"use client";

import { useEffect, useState } from "react";

import { Card, Chip, MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { Checkbox } from "@/components/ui/checkbox";
import { askConfirm } from "@/components/ui/confirm";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { formatTimestampWithOffset } from "@/lib/format";

import { f2, pct } from "./shared";

type Request = <T>(key?: string, body?: object) => Promise<T>;
type Command = (cmd: object) => void;
type Summary = { id: string; name: string; owner: string; permitted: string[]; active: number; accuracy: number;
  cost: number; score: { cost: number; total: number } | null; revision: string; reference: string };
type Model = { number: number; revision: string; pending: boolean; approved: boolean; released: boolean;
  stopped?: boolean; retired: boolean; blocked: boolean; count: number; model: Record<string, number>;
  base: string; training: number[]; evaluation?: number; expires?: number;
  score?: { correct: number; prior: number; total: number; fallback: number; cost: number; before: number; reasons: string[] } };
type Stats = { n: number; accuracy: number; low: number; high: number; input: number; label: number; positive: number; fallback: number };
type Report = { stopped: boolean; repair: string; changes: { cohort: string | null; old: Stats | null; new: Stats | null;
  failed: boolean; signals: string[] }[] };
type Task = Summary & { head: string; replayed: boolean; models: Model[]; report: Report | null;
  prediction?: { route: string; cost: number; result: number };
  checks?: { version: number; grant: number; source: string; through: string; stopped: boolean; cases: number }[];
  sources: { grant: number; revoked: boolean; source: string; role: string; through: string;
    held: { immature: number; unreviewed: number }; cases: { id: string; entity: string; cohort: string; predict: string;
      label_at: string; value: number; expected: number }[] }[];
  log: { at: string; action: string; actor: string; revision: string; grant?: number }[] };
type Mode = "create" | "training" | "evaluate" | "monitor";
const labels = { create: "Create task", training: "Add training outcomes", evaluate: "Evaluate candidate", monitor: "Check drift" };
const short = (key: string) => key.slice(0, 10);
const header = "id,entity,cohort,predict,label_at,value,expected,reviewed";
const route = (t: Summary) => !t.cost ? "Routing stopped" : t.active ? `Compact v${t.active} active` : "Reference active";

function Columns({ names }: { names: string[] }) {
  return <TableHeader><TableRow>{names.map(name => <TableHead key={name}>{name}</TableHead>)}</TableRow></TableHeader>;
}

export function Portfolio({ org, request }: { org: string; request: Request }) {
  const [tasks, setTasks] = useState<Summary[]>([]);
  const [task, setTask] = useState<Task>();
  const [mode, setMode] = useState<Mode>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  async function open(key: string, body?: object) {
    setBusy(true);
    setError("");
    try {
      if (key || body) setTask(await request<Task>(key, body));
      else {
        setTasks((await request<{ tasks: Summary[] }>()).tasks);
        setTask(undefined);
      }
      setMode(undefined);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      if (key) {
        setTask(undefined);
        setMode(undefined);
      }
      setTasks([]);
    } finally { setBusy(false); }
  }
  useEffect(() => {
    let live = true;
    request<{ tasks: Summary[] }>().then(index => { if (live) setTasks(index.tasks); })
      .catch(e => { if (live) setError(e.message); })
      .finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [request]);
  const act: Command = command => task && void open(task.id, { task: "local", head: task.head, command });
  const pending = task?.models.find(m => m.pending);
  const select = (next: Mode) => setMode(mode === next ? undefined : next);
  return <div data-testid="task-portfolio" style={{ marginTop: 14 }}>
    <Card label={task?.name ?? "Model portfolio"} right={<Chip>{org} · {task?.owner ?? "Private tasks"}</Chip>}>
      <div style={ROW}>
        {task ? <>
          <Button disabled={busy} variant="secondary" onClick={() => void open("")}>All tasks</Button>
          <Chip tone={task.cost ? "up" : "amber"}>{route(task)}</Chip>
          <span>Revision {short(task.revision)} · Minimum accuracy {task.accuracy}%</span>
          {!!task.cost && <Button variant="secondary" disabled={busy} onClick={() => select("training")}>Add training data</Button>}
          {!!task.active && <Button variant="secondary" disabled={busy} onClick={() => select("monitor")}>Monitor outcomes</Button>}
        </> : <>
          <Button disabled={busy} onClick={() => select("create")}>New task</Button>
          <span style={MUTED}>Local predictions only. Each task belongs to this owner and workspace.</span>
        </>}
        <Button variant="secondary" disabled={busy} onClick={() => void open(task?.id ?? "")}>Refresh</Button>
      </div>
      {error && <Callout tone="amber"><div role="alert">{error} Refresh to reload the portfolio.</div></Callout>}
      {!task && !mode && !error && !busy && (tasks.length ? <>
        <Table><Columns names={["Task · owner", "Permitted sources", "Route · revision", "Reads per case", "Fallback"]} />
          <TableBody>{tasks.map(t => <TableRow key={t.id}>
            <TableCell><Button variant="link" onClick={() => void open(t.id)}>{t.name}</Button><br />{t.owner}</TableCell>
            <TableCell>{t.permitted.join(" · ") || "None"}</TableCell>
            <TableCell>{route(t)}<br />{short(t.revision)}</TableCell>
            <TableCell>{t.score ? f2(t.score.cost / t.score.total) : t.cost || "—"}</TableCell>
            <TableCell>{t.cost ? `Reference · ${short(t.reference)} · ${t.cost} reads` : "Revoked"}</TableCell>
          </TableRow>)}</TableBody></Table>
        <p style={MUTED}>Cost counts model entries read. Compact averages include misses and fallback on held-out cases.</p>
      </> : <p>No local models yet. Create a task with approved examples to start.</p>)}
    </Card>
    {mode && <OutcomeForm key={mode} mode={mode} busy={busy} cancel={() => setMode(undefined)}
      save={fields => mode === "create" ? void open("", { task: "local", ...fields }) :
        act({ action: mode, ...(mode !== "training" && { revision: mode === "evaluate" ? pending?.revision : task?.revision }), ...fields })} />}
    {task && !mode && <>
      {task.report && <DriftAnalysis report={task.report} />}
      {!!task.checks?.length && <Card label="Monitoring history">
        <Table><Columns names={["Version", "Source", "Through", "Cases", "Result"]} />
          <TableBody>{task.checks.slice().reverse().map(c => <TableRow key={c.grant}>
            <TableCell>v{c.version}</TableCell><TableCell>{c.source}</TableCell>
            <TableCell>{c.through}</TableCell><TableCell>{c.cases}</TableCell>
            <TableCell><Chip tone={c.stopped ? "amber" : "up"}>{c.stopped ? "Returned to reference" : "Within limits"}</Chip></TableCell>
          </TableRow>)}</TableBody>
        </Table>
      </Card>}
      {!!task.cost && <Prediction task={task} act={act} busy={busy} />}
      <Card label="Specialization" right={<Chip>{task.replayed ? "Training revision replayed" : "New training revision"}</Chip>}>
        {!task.cost ? <Callout tone="amber">Reference revoked. All predictions and training stopped.</Callout> :
          !task.replayed ? <div style={ROW}>
            <Button disabled={busy} onClick={async () => {
              if (await askConfirm({ title: "Train one local candidate?", confirm: "Authorize replay",
                body: `Use only mature, reviewed training outcomes for ${task.name}. The active route stays in place until evaluation, approval and release.` }))
                act({ action: "replay", authorized: true });
            }}>Replay outcomes</Button>
            <span style={MUTED}>Only repeated values with unanimous labels qualify. All others use the approved reference.</span>
          </div> : !pending && !task.active && <p>Add new training outcomes to prepare another candidate.</p>}
        {task.models.slice().reverse().map(m => <div key={m.revision} style={{ marginBlock: 12 }}>
          <div style={ROW}>
            <strong>Compact v{m.number} · {short(m.revision)}</strong>
            <Chip tone={m.pending || task.active === m.number ? "up" : "plain"}>
              {m.blocked ? "Evidence withheld" : m.retired ? "Retired" : m.stopped ? "Stopped for drift" :
                task.active === m.number ? "Active" : !m.pending ? "Closed" : m.score?.reasons.length ? "Release blocked" :
                m.approved ? "Approved" : m.score ? "Evaluated" : "Awaiting evaluation"}
            </Chip>
            {m.released && !m.retired && !m.blocked && <Button variant="secondary" disabled={busy} onClick={async () => {
              if (await askConfirm({ title: `Retire compact v${m.number}?`, confirm: "Retire version", destructive: true,
                body: `Retire only this version of ${task.name} in ${org}. If active, predictions return to the approved reference.` }))
                act({ action: "retire", revision: m.revision });
            }}>Retire v{m.number}</Button>}
          </div>
          {!m.blocked && <>
            <p>Trained on {m.count} outcomes · Training grants {m.training.join(", ")} · Learned entries {Object.keys(m.model).length} · Compared with {short(m.base)}</p>
            {m.score && <Comparison score={m.score} grant={m.evaluation!} />}
            {m.pending && !m.score && <Button disabled={busy} onClick={() => select("evaluate")}>Add held-out cases</Button>}
            {m.pending && m.score && !m.score.reasons.length && <div style={ROW}>
              <Button disabled={busy} onClick={() => act({ action: m.approved ? "release" : "approve", revision: m.revision })}>
                {m.approved ? "Release model" : "Approve model"}
              </Button>
              <span style={MUTED}>Review expires {formatTimestampWithOffset(new Date(m.expires! * 1000).toISOString())}</span>
            </div>}
          </>}
        </div>)}
      </Card>
      <Card label="Source grants">
        {task.sources.map(s => <div key={s.grant} style={{ ...ROW, marginBlock: 8 }}>
          {s.revoked ? <Chip tone="amber">Grant {s.grant} revoked · evidence withheld</Chip> : <>
            <details style={{ flex: "1 1 450px" }}>
              <summary>Grant {s.grant} · {s.source} · {s.role} through {s.through} · {s.cases.length} eligible · Excluded {s.held.immature} immature and {s.held.unreviewed} unreviewed</summary>
              <Table><Columns names={["ID", "Entity", "Cohort", "Prediction date", "Mature on", "Value", "Outcome"]} />
                <TableBody>{s.cases.map(c => <TableRow key={c.id}><TableCell>{c.id}</TableCell><TableCell>{c.entity}</TableCell>
                  <TableCell>{c.cohort}</TableCell><TableCell>{c.predict}</TableCell><TableCell>{c.label_at}</TableCell>
                  <TableCell>{c.value}</TableCell><TableCell>{c.expected}</TableCell></TableRow>)}</TableBody></Table>
            </details>
            <Button variant="secondary" disabled={busy} onClick={async () => {
              if (await askConfirm({ title: `Revoke ${s.source}?`, confirm: "Revoke", destructive: true,
                body: s.grant === 1 ? "This stops all routing for the task." : "Dependent versions will stop and their evidence will be withheld." }))
                act({ action: "revoke", grant: s.grant });
            }}>Revoke grant {s.grant}</Button>
          </>}
        </div>)}
      </Card>
      <Card label="Task history">
        <Table><Columns names={["Time", "Owner", "Action", "Revision"]} />
          <TableBody>{task.log.slice().reverse().map((e, i) => <TableRow key={i}>
            <TableCell>{formatTimestampWithOffset(e.at)}</TableCell><TableCell>{e.actor}</TableCell>
            <TableCell>{e.action} {e.grant}</TableCell><TableCell title={e.revision}>{short(e.revision)}</TableCell>
          </TableRow>)}</TableBody></Table>
      </Card>
    </>}
  </div>;
}

function OutcomeForm({ mode, save, busy, cancel }: { mode: Mode; save: Command; busy: boolean; cancel: () => void }) {
  const [approved, setApproved] = useState(false);
  const first = mode === "create";
  return <Card label={labels[mode]}>
    <form onChange={e => { if (!(e.target instanceof HTMLInputElement && e.target.type === "checkbox")) setApproved(false); }}
      onSubmit={e => {
        e.preventDefault();
        const data = new FormData(e.currentTarget);
        save({ ...(first && { name: data.get("name"), accuracy: Number(data.get("accuracy")) }),
          source: data.get("source"), through: data.get("through"), csv_text: data.get("csv"), approved });
      }}>
      <div style={ROW}>
        {first && <>
          <label>Task purpose<Input name="name" maxLength={100} required disabled={busy} /></label>
          <label>Minimum accuracy (%)<Input type="number" name="accuracy" min={1} max={100} required disabled={busy} /></label>
        </>}
        <label>Source revision<Input name="source" maxLength={100} required disabled={busy} /></label>
        <label>Evidence through<Input name="through" type="date" required disabled={busy} /></label>
      </div>
      <p>{first ? "The first training grant also serves as the approved fallback. Nearest examples vote, with ties predicting 0. Release requires the agreed overall accuracy and no loss against the current route. Monitoring applies the minimum to each cohort too." :
        mode === "training" ? "This closes any pending review. The reference stays fixed." :
          "Use different entities and a later prediction window. Each held-out batch can be used once."}
        {mode === "monitor" && " Any cohort below the agreed minimum immediately stops compact routing."}</p>
      <p style={MUTED}>Up to 500 rows. Use canonical entity IDs, ISO dates, numeric inputs known at prediction time and 0 or 1 for outcome and review. Only reviewed rows with a complete outcome window qualify.</p>
      <label>Outcome CSV<Textarea name="csv" placeholder={header} rows={6} required disabled={busy} maxLength={50000} /></label>
      <div style={{ ...ROW, marginTop: 10 }}>
        <label><Checkbox disabled={busy} checked={approved} onChange={e => setApproved(e.target.checked)} /> I authorize these reviewed outcomes for {first ? "this task’s reference and training" : mode === "training" ? "local training" : mode === "evaluate" ? "evaluation" : "monitoring"}.</label>
        <Button type="submit" disabled={busy || !approved}>{labels[mode]}</Button>
        <Button type="button" disabled={busy} variant="secondary" onClick={cancel}>Cancel</Button>
      </div>
    </form>
  </Card>;
}

function Prediction({ task, busy, act }: { task: Task; busy: boolean; act: Command }) {
  const [value, setValue] = useState("");
  const p = task.prediction;
  const [tested, setTested] = useState("");
  return <Card label="Local routing">
    <form style={ROW} onSubmit={e => { e.preventDefault(); setTested(value); act({ action: "try", value: Number(value) }); }}>
      <Input aria-label="Input value" type="number" step="any" required disabled={busy} style={{ maxWidth: 135 }}
        placeholder="Input value" value={value} onChange={e => { setValue(e.target.value); setTested(""); }} />
      <Button variant="secondary" type="submit" disabled={busy}>Run prediction</Button>
      {p && tested === value && <strong role="status">{p.route} · Prediction {p.result} · {p.cost} {p.cost === 1 ? "read" : "reads"}</strong>}
    </form>
    <p style={MUTED}>Approved reference {short(task.reference)} · {task.cost} examples. Unseen, rare or conflicting inputs go to the reference.</p>
  </Card>;
}

function Comparison({ score: s, grant }: { score: NonNullable<Model["score"]>; grant: number }) {
  return <>
    <Table><Columns names={[`Held-out grant ${grant}`, "Correct", "Accuracy", "Model reads"]} />
      <TableBody>{[["Current route", s.prior, s.before], ["Compact + fallback", s.correct, s.cost]].map(([name, ok, cost]) =>
        <TableRow key={name}><TableCell>{name}</TableCell><TableCell>{ok}/{s.total}</TableCell>
          <TableCell>{pct(Number(ok) / s.total)}</TableCell><TableCell>{cost}</TableCell></TableRow>)}</TableBody>
    </Table>
    <p>{s.cost < s.before && <Chip tone="up">{pct(1 - s.cost / s.before)} fewer reads</Chip>} Fallback on {s.fallback}/{s.total} cases · One compact lookup plus every reference example read on a miss.</p>
    {s.reasons.length > 0 && <Callout tone="amber">{s.reasons.join(" ")}</Callout>}
  </>;
}

function DriftAnalysis({ report }: { report: Report }) {
  return <Card label="Drift analysis" right={<Chip tone={report.stopped ? "amber" : "up"}>
    {report.stopped ? "Compact routing stopped" : "Within limits"}</Chip>}>
    <p>Release checks overall accuracy. Monitoring also checks each cohort. Wilson 95% intervals show uncertainty. Differences alone cannot establish cause.</p>
    <Table><Columns names={["Cohort", "Window", "Cases", "Accuracy · 95% interval", "Mean input", "Outcome 1", "Predicted 1", "Fallback"]} />
      <TableBody>{report.changes.flatMap(c => [c.old, c.new].map((s, i) =>
        <TableRow key={JSON.stringify([c.cohort, i])}><TableCell>{c.cohort ?? "Overall"} {i === 1 && c.failed && <Chip tone="amber">Below limit</Chip>}</TableCell>
          <TableCell>{i ? "Monitor" : "Evaluation"}</TableCell><TableCell>{s?.n ?? 0}</TableCell>
          <TableCell>{s ? `${pct(s.accuracy)} · ${pct(s.low)}–${pct(s.high)}` : "Unknown"}</TableCell>
          <TableCell>{f2(s?.input)}</TableCell><TableCell>{pct(s?.label)}</TableCell>
          <TableCell>{pct(s?.positive)}</TableCell><TableCell>{pct(s?.fallback)}</TableCell></TableRow>))}</TableBody>
    </Table>
    {report.changes.filter(c => c.failed).map(c => <p key={c.cohort ?? ""}><strong>{c.cohort ?? "Overall"}</strong> · {c.signals.length ? `Changes in ${c.signals.join(", ")}` : "No comparable shift detected"}</p>)}
    {report.stopped && <Callout tone="amber"><strong>No retraining occurred.</strong> {report.repair}</Callout>}
  </Card>;
}

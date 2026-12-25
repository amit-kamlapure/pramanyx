"use client";

import { use, useCallback, useEffect, useRef, useState } from "react";
import {
  installWorkspaceHeader,
} from "@/lib/workspace";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { shellOrigin } from "@/components/discover/host";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { SelectField } from "@/components/ui/select";
import {
  formatCount,
  formatPreciseNumber,
  formatTimestamp,
} from "@/lib/format";
import { read } from "../intelligence/data";
import s from "./team.module.css";

if (typeof window !== "undefined") {
  installAuthFetch(getApiBase());
  installWorkspaceHeader();
}

type Metric = {
  id: string;
  label: string;
  fields: string[];
  additive: boolean;
};
type Recent = { id: string; goal: string; started: number; state: string };
type Schedule = {
  hours: number;
  enabled: boolean;
  running: boolean;
  due: number;
  last_at: number;
  outcome: string;
  id?: string;
  run_id?: string;
};
type Roster = { id: string; name: string; shared: boolean; mine: boolean; stale: boolean; schedule?: Schedule };
const cadence: Record<number, string> = { 1: "Hourly", 24: "Daily", 168: "Weekly" };
const attention: Record<string, string> = {
  missed: "Missed the 15-minute start window. No catch-up run.",
  interrupted: "The worker timed out. Some requests may have incurred usage.",
  blocked: "Check access, department membership, metrics and model settings.",
  failed: "The team could not complete its checks.",
};
type Home = {
  teams: Roster[];
  department: string;
  can_save: boolean;
  schedule_clock: boolean;
  catalog: Metric[];
  revision: string;
  model: string;
  recent: Recent[];
  capacity?: {
    limit: number;
    user_limit: number;
    shared: boolean;
    workers?: number;
    ceiling?: number;
  };
};
type Usage = {
  gateway_retries?: number;
  input_tokens?: number;
  output_tokens?: number;
  duration_ms: number;
  response_id?: string;
};
type Step = {
  state: string;
  usage?: Usage;
  compute?: { worker: string; wait_ms: number; limit: number };
  started?: number;
  finished?: number;
  message?: string;
};
type Task = Step & {
  role: string;
  label: string;
  brief: string;
  reading: { metric_id: string; field: string; op: string; value: number };
  evidence?: {
    value: number;
    unit: string;
    plan_id: string;
    tables: string[];
    sql: string;
  };
};
type Run = Recent & {
  epoch?: number;
  abandoned?: unknown[];
  checkpoint?: number;
  model: string;
  parent: string;
  previous?: string;
  planning: Usage | null;
  team?: string;
  shared_roster?: string;
  scheduled_for?: number;
  mode?: string;
  request_limit: number;
  tasks: Task[];
  review: Step & {
    checks?: { same_number?: boolean; passed: boolean; gap?: number; difference?: number };
  };
  lead: Step & { focus: number; takeaway?: string; follow_up?: string };
  message?: string;
};
const num = (value: number) =>
  formatPreciseNumber(
    value,
    Math.abs(value) > 0 && Math.abs(value) < 0.000001
      ? { notation: "scientific", maximumSignificantDigits: 8 }
      : { maximumFractionDigits: 8 },
  );
const errorText = (e: unknown) =>
  e instanceof Error ? e.message : "Could not load this run.";
const label: Record<string, string> = {
  done: "Verified",
  running: "Working",
  pending: "Waiting",
  paused: "Checkpoint saved",
  interrupted: "Interrupted",
  held: "Held",
  planned: "Ready",
  stopped: "Stopped",
  complete: "Complete",
  clarify: "Needs detail",
};
function example(catalog: Metric[]) {
  const m =
    catalog.find((m) => m.fields.length && m.additive) ||
    catalog.find((m) => m.fields.length);
  if (m) {
    const f = m.fields[0];
    if (!m.additive)
      return (
        "Compare " +
        m.label +
        " for " +
        f +
        " > 50 and " +
        f +
        " <= 50 across all dates."
      );
    return (
      "Reconcile " +
      m.label +
      " for all dates. Check the total, " +
      f +
      " > 50 and " +
      f +
      " <= 50. Do the two groups add up to the total?"
    );
  }
  return catalog.length >= 2
    ? "Check " +
        catalog[0].label +
        " and " +
        catalog[1].label +
        " separately for all dates."
    : "";
}

function cut(t: Task) {
  const r = t.reading;
  return r.field ? [r.field, r.op, r.value].join(" ") : "All records";
}
function followUp(run: Run, home?: Home) {
  if (run.state !== "complete") return "";
  const [a, b] = run.tasks.slice(-2);
  const metric = home?.catalog.find((m) => m.id === a.reading.metric_id);
  if (
    !metric ||
    a.reading.metric_id !== b.reading.metric_id ||
    !a.reading.field ||
    !b.reading.field
  )
    return "";
  const groups = cut(a) + " and " + cut(b);
  if (run.mode === "reconcile")
    return (
      "Compare " +
      metric.label +
      " for " +
      groups +
      " across all dates. How large is the difference?"
    );
  const pairs: Record<string, string> = {
    ">": "<=",
    "<=": ">",
    ">=": "<",
    "<": ">=",
  };
  if (
    run.mode === "compare" &&
    run.lead.follow_up !== "none" &&
    metric.additive &&
    a.reading.field === b.reading.field &&
    a.reading.value === b.reading.value &&
    pairs[a.reading.op] === b.reading.op
  )
    return (
      "Reconcile " +
      metric.label +
      " for all dates. Do " +
      groups +
      " add up to the total?"
    );
  return "";
}
function Reading({ task: t, i }: { task: Task; i: number }) {
  const r = t.reading,
    e = t.evidence;
  return (
    <article data-state={t.state}>
      <div className={s.role}>
        <span className={s.index}>{i + 1}</span>
        <strong>{t.role}</strong>
        <span className={s.status}>{label[t.state]}</span>
      </div>
      <div className={s.name}>{t.label}</div>
      <div>{cut(t)}</div>
      {e && (
        <div className={s.value}>
          {num(e.value)} <small>{e.unit}</small>
        </div>
      )}

      <details>
        <summary>{e ? "View evidence" : "Assignment"}</summary>
        <p>{t.brief}</p>
        <code>{r.metric_id}</code>
        {e && (
          <>
            <p>Sources · {e.tables.join(", ")}</p>
            <pre>{e.sql}</pre>
            <small>Verified plan · {e.plan_id}</small>
          </>
        )}
      </details>
    </article>
  );
}

function Result({ run }: { run: Run }) {
  const checks = run.review.checks;
  const values = run.tasks.map((t) => t.evidence!);
  const focus = run.tasks[run.lead.focus];
  if (run.state !== "complete" || !checks || !focus) return null;
  if (run.mode === "independent") {
    const metrics = Array.from(
      new Map(run.tasks.map((t) => [t.reading.metric_id, t.label])).entries(),
    );
    return (
      <section className={s.result} aria-live="polite">
        <strong>{checks.same_number == null ? "Reviewed findings" : checks.same_number
          ? "The reported numbers match. Their definitions may differ."
          : "The reported numbers differ."}</strong>
        {metrics.map(([id, name]) => (
          <div key={id} className={s.finding}>
            <b>{name}</b>
            {run.tasks
              .filter((t) => t.reading.metric_id === id)
              .map((t) => (
                <span key={t.evidence!.plan_id}>
                  {cut(t)}{" "}
                  <b>
                    {num(t.evidence!.value)} {t.evidence!.unit}
                  </b>
                </span>
              ))}
          </div>
        ))}
      </section>
    );
  }
  return (
    <section className={s.result} aria-live="polite">
      <strong>
        {checks.gap === 0
          ? "The groups reconcile"
          : checks.difference != null
            ? checks.difference === 0
              ? "The readings match"
              : cut(run.tasks[checks.difference > 0 ? 1 : 0]) +
                " exceeds " +
                cut(run.tasks[checks.difference > 0 ? 0 : 1]) +
                " by"
            : "Reviewed findings"}
      </strong>
      <div className={s.answer}>
        {checks.gap === 0
          ? num(values[1].value) +
            " + " +
            num(values[2].value) +
            " = " +
            num(values[0].value)
          : checks.difference != null
            ? num(Math.abs(checks.difference))
            : focus.label + " · " + num(focus.evidence!.value)}{" "}
        <small>{focus.evidence!.unit}</small>
      </div>
      {checks.gap === 0 &&
      values[0].value > 0 &&
      values[1].value >= 0 &&
      values[2].value >= 0 ? (
        <p>
          {cut(run.tasks[1])} accounts for{" "}
          {formatPreciseNumber(values[1].value / values[0].value, {
            style: "percent",
            maximumFractionDigits: 2,
          })}{" "}
          of {run.tasks[0].label}.
        </p>
      ) : (
        run.lead.takeaway && <p>{run.lead.takeaway}</p>
      )}
    </section>
  );
}
function Log({ run }: { run: Run }) {
  const stages = [
    ...(run.planning ? [{ role: "Planning", usage: run.planning, state: "done" }] : []),
    ...run.tasks,
    { role: "Review", ...run.review },
    { role: "Synthesis", ...run.lead },
  ];
  const used = stages.filter(
    (x) =>
      x.state !== "pending" &&
      (x.state !== "stopped" || x.usage || ("started" in x && x.started)),
  );
  const tokens = used.reduce(
    (sum, x) =>
      sum + (x.usage?.input_tokens || 0) + (x.usage?.output_tokens || 0),
    0,
  );
  return (
    <details className={s.log}>
      <summary>
        {used.length + (run.abandoned?.length ?? 0)} of {run.request_limit}{" "}
        requests
        {tokens ? " · " + formatCount(tokens) + " tokens" : ""}
      </summary>
      {used.map(({ role, usage: u }, i) => (
        <div key={i} className={s.row}>
          <strong>{role}</strong>
          {!!u?.gateway_retries && <small>Retried after a service interruption</small>}
          {u?.duration_ms != null && (
            <span>{formatCount(u.duration_ms)} ms</span>
          )}
          {u?.input_tokens != null && (
            <span>
              {formatCount(u.input_tokens)} in ·{" "}
              {formatCount(u.output_tokens || 0)} out
            </span>
          )}
          {i > 0 &&
            (() => {
              const step = used[i];
              const slot = "compute" in step ? step.compute : null;
              return (
                slot && (
                  <small>
                    Worker {slot.worker} · {formatCount(slot.wait_ms)} ms in
                    queue
                  </small>
                )
              );
            })()}
        </div>
      ))}
      {!!run.abandoned?.length && (
        <p>
          {run.abandoned.length} interrupted requests counted against the
          budget.
        </p>
      )}
      <small>Run · {run.id}</small>
    </details>
  );
}

export default function Team({
  searchParams,
}: {
  searchParams: Promise<Record<string, string>>;
}) {
  const q = use(searchParams),
    conn = q.conn || "",
    shell = shellOrigin(q.shell),
    base = "/coworker/teams/" + encodeURIComponent(conn);
  const [home, setHome] = useState<Home>(),
    [goal, setGoal] = useState(""),
    [limit, setLimit] = useState(7);
  const [run, show] = useState<Run>(),
    [parent, follow] = useState<Pick<Run, "id" | "goal">>(),
    [busy, setBusy] = useState(""),
    [error, fail] = useState("");
  const generation = useRef(0);
  const [saving, saveForm] = useState("");
  const [teamName, nameTeam] = useState("");
  const [department, share] = useState("");
  const [savedRun, saved] = useState("");
  const [removing, remove] = useState("");
  const [hours, setHours] = useState(24);
  async function updateSchedule(path = "", body?: object) {
    const id = ++generation.current;
    setBusy("schedule");
    fail("");
    try {
      const updated = await read<Home>(base + path, undefined, body);
      if (id === generation.current) {
        setHome(updated);
        staleSchedule(false);
        if (path) draft();
      }
    } catch (e) {
      if (id === generation.current) fail(errorText(e));
    } finally {
      if (id === generation.current) setBusy("");
    }
  }
  async function updateTeams(path: string, body: object) {
    const id = ++generation.current;
    fail("");
    setBusy("teams");
    try {
      const teams = await read<Roster[]>(base + path, undefined, body);
      if (id === generation.current) {
        setHome(h => h && { ...h, teams });
        saved(saving);
        saveForm("");
        remove("");
        nameTeam("");
        share("");
      }
    } catch (e) {
      if (id === generation.current) fail(errorText(e));
    } finally {
      if (id === generation.current) setBusy("");
    }
  }
  useEffect(() => {
    const invalidate = () => { generation.current++; };
    let live = true,
      received = false;
    function fill(e: MessageEvent) {
      if (
        !received &&
        shell &&
        e.origin === shell &&
        e.source === window.parent &&
        e.data?.type === "pramanyx:team-goal" &&
        e.data.connection === conn &&
        typeof e.data.goal === "string"
      ) {
        received = true;
        setGoal(e.data.goal);
      }
    }
    if (q.draft && !shell) {
      const key = "team-goal:"+q.draft;
      const raw = sessionStorage.getItem(key);
      sessionStorage.removeItem(key);
      if (raw) {
        const saved = JSON.parse(raw);
        if (saved.connectionId === conn && Date.now()-saved.at < 60000) setGoal(saved.goal);
      }
    }
    window.addEventListener("message", fill);
    if (shell)
      window.parent.postMessage(
        { type: "pramanyx:team-ready", connection: conn },
        shell,
      );
    async function loadTeam() {
      if (!conn) throw new Error("Choose a connection in Coworker.");
      const h = await read<Home>(base);
      if (!live) return;
      if (q.run && !shell) {
        if (!/^[a-f0-9]{32}$/.test(q.run)) throw new Error("Invalid team run.");
        const completed = await read<Run>(base + "/" + q.run);
        if (!live) return;
        if (completed.state !== "complete") throw new Error("This team run is not complete.");
        show(completed);
      }
      setHome(h);
    }
    void loadTeam().catch((e) => {
      if (live) fail(errorText(e));
    });
    return () => {
      live = false;
      invalidate();
      window.removeEventListener("message", fill);
    };
  }, [base, conn, shell, q.draft, q.run]);
  const [scheduleStale, staleSchedule] = useState(false);
  const watching = !!home?.department && !!home.teams.some(t => t.shared);
  useEffect(() => {
    if (!watching || busy) return;
    let live = true, reading = false;
    const refresh = async () => {
      if (document.hidden || reading) return;
      reading = true;
      const started = generation.current;
      try {
        const next = await read<Home>(base);
        if (live && started === generation.current) {
          setHome(next);
          staleSchedule(false);
        }
      } catch {
        if (live && started === generation.current) staleSchedule(true);
      } finally {
        reading = false;
      }
    };
    const timer = window.setInterval(refresh, 30000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      live = false;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [base, watching, busy]);
  const remember = useCallback((r: Run) => {
    show(r);
    setHome(
      (h) =>
        h && {
          ...h,
          recent: [
            { id: r.id, started: r.started, state: r.state, goal: r.goal },
            ...h.recent.filter((x) => x.id !== r.id),
          ].slice(0, 25),
        },
    );
  }, []);
  const active = run?.state === "running";
  const settleUntil = run?.state === "stopped"
    ? Math.max(0, ...[...run.tasks, run.review, run.lead].map(
        t => t.started && !t.finished ? t.started * 1000 + 110000 : 0,
      ))
    : 0;
  const rid = run?.id;
  useEffect(() => {
    if (!rid || (!active && settleUntil <= Date.now()) || busy) return;
    let live = true,
      fetching = false;
    const timer = setInterval(async () => {
      if (!active && settleUntil <= Date.now()) { clearInterval(timer); return; }
      if (fetching) return;
      fetching = true;
      try {
        const r = await read<Run>(base + "/" + rid);
        if (live) {
          fail("");
          remember(r);
        }
      } catch (e) {
        if (live) fail(errorText(e));
      } finally {
        fetching = false;
      }
    }, 1300);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [active, settleUntil, busy, base, rid, remember]);
  async function act(name: string, work: (n: number) => Promise<Run>) {
    const n = ++generation.current;
    setBusy(name);
    fail("");
    try {
      const r = await work(n);
      if (n === generation.current) remember(r);
    } catch (e) {
      if (n === generation.current) fail(errorText(e));
    } finally {
      if (n === generation.current) setBusy("");
    }
  }
  const uncertain = run
    ? [...run.tasks, run.review, run.lead].filter((t) => t.state === "running")
        .length
    : 0;
  function start(r: Run, checkpoint = false) {
    const path = base + "/" + r.id;
    const action =
      r.state === "planned"
        ? "/start?distribute=true&checkpoint=" + checkpoint
        : "/resume?epoch=" + r.epoch + "&extra=" + uncertain;
    return act("run", async () => {
      const started = await read<Run>(path + action, undefined, {});
      // Each authenticated request can land on a different replica. The
      // coordinator backfills unclaimed assignments if the window goes away.
      if (started.epoch)
        started.tasks.forEach((task, i) => {
          if (task.state === "pending")
            void read(
              path + "/dispatch/" + i + "?epoch=" + started.epoch,
              undefined,
              {},
            ).catch(() => undefined);
        });
      return started;
    });
  }
  function draft(text = "", prior?: Pick<Run, "id" | "goal">) {
    setGoal(text);
    follow(prior);
    show(undefined);
    fail("");
  }
  const verified = run?.tasks.filter((t) => t.state === "done").length ?? 0;
  const workerCount = new Set(
    run?.tasks.flatMap((t) => (t.compute ? [t.compute.worker] : [])),
  ).size;
  const planned = run?.state === "planned";
  const roster = home?.teams.find(t => t.id === run?.shared_roster);
  const alerts = home?.teams.filter(t => t.schedule && attention[t.schedule.outcome]) ?? [];
  const next = run ? followUp(run, home) : "";
  const suggestion = home && example(home.catalog);
  return (
    <main className={s.page}>
      <div className={s.wrap}>
        <div className={s.row}>
          <strong className={s.title}>
            {run
              ? planned
                ? "Review team plan"
                : label[run.state]
              : parent
                ? "Follow-up"
                : "Team goal"}
          </strong>
          {(run?.model || home?.model) && <small>Model · {run?.model || home?.model}</small>}
          {home && home.recent.length > 0 && (
            <SelectField
              aria-label="Recent goals"
              value=""
              disabled={!!busy}
              onChange={(e) => {
                const id = e.target.value;
                if (id) {
                  follow(undefined);
                  void act("open", () => read<Run>(base + "/" + id));
                }
              }}
            >
              <option value="">Recent goals</option>
              {home.recent.map((r) => (
                <option value={r.id} key={r.id}>
                  {label[r.state]} ·{" "}
                  {formatTimestamp(r.started * 1000, "short")} ·{" "}
                  {r.goal.slice(0, 55)}
                </option>
              ))}
            </SelectField>
          )}
          {(run || parent) && (
            <Button
              disabled={!!busy}
              variant="secondary"
              onClick={() => draft()}
            >
              New goal
            </Button>
          )}
        </div>
        {error && (
          <p role="alert" className={s.warn}>
            {error}
          </p>
        )}
        {watching && scheduleStale && <p className={s.warn} role="alert">
          Schedule status unavailable. Check access and refresh before acting.
        </p>}
        {!!alerts.length && <div role="alert" className={s.warn}>
          <strong>Needs attention · {alerts.map(t => t.name).join(", ")}</strong>
          {(run || parent) && <p>Open Saved teams from New goal to review the schedule.</p>}
        </div>}
        {home && !run && !parent && !!home.teams?.length && (
          <details open={!goal || !!alerts.length}>
            <summary>Saved teams</summary>
            {home.department && <div className={s.row}>
              {!home.schedule_clock && <small className={s.warn}>Department schedule clock is offline.</small>}
              <Button variant="ghost" size="sm" disabled={!!busy} onClick={() => void updateSchedule()}>
                Refresh schedules
              </Button>
            </div>}
            {home.teams.map(t => <div key={t.id} className={s.row} style={q.team === t.id ? {borderLeft:"3px solid var(--accent)", paddingLeft:8} : undefined}>
              <strong>{t.name}</strong>
              <small>{t.shared ? home.department : "Private"}</small>
              {t.stale ? <small>Metrics changed · Plan again</small> :
                <Button size="sm" disabled={!!busy || !home.model}
                  onClick={() => void act("reuse", () => read<Run>(base + "/teams/" + t.id + "/reuse", undefined, {}))}>
                  {t.shared && t.mine && !t.schedule?.enabled ? "Review or schedule" : "Review plan"}
                </Button>}
              {home.can_save && t.mine && (removing === t.id ? <>
                <Button size="sm" disabled={!!busy} onClick={() => void updateTeams("/teams/" + t.id + "/remove", {})}>Confirm removal</Button>
                <Button size="sm" variant="ghost" onClick={() => remove("")}>Cancel</Button>
              </> : <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => remove(t.id)}>Remove</Button>)}
              {t.schedule && <div className={s.schedule}>
                <div className={s.row}>
                  <strong>{cadence[t.schedule.hours]} · {attention[t.schedule.outcome] ? "Needs review" : t.schedule.enabled
                    ? t.schedule.running ? "Running" : "Scheduled" : "Paused"}</strong>
                  {t.schedule.enabled && !t.schedule.running && !attention[t.schedule.outcome] &&
                    <small>Next · {formatTimestamp(t.schedule.due * 1000, "short")}</small>}
                  {!!t.schedule.last_at && <small>Last update · {formatTimestamp(t.schedule.last_at * 1000, "short")}</small>}
                  {t.schedule.run_id && !t.stale &&
                    <Button variant="secondary" size="sm" disabled={!!busy}
                      onClick={() => void act("open", () => read<Run>(base + "/" + t.schedule?.run_id))}>
                      Open last run
                    </Button>}
                  {home.can_save && t.mine && t.schedule.enabled &&
                    <Button variant="secondary" size="sm" disabled={!!busy}
                      onClick={() => void updateSchedule("/teams/" + t.id + "/pause", { schedule_id: t.schedule?.id })}>
                      Pause schedule
                    </Button>}
                </div>
                {attention[t.schedule.outcome] && <p className={s.warn}>
                  {attention[t.schedule.outcome]} Due {formatTimestamp(t.schedule.due * 1000, "short")}.
                  {" "}The owner must review the plan to restart.
                </p>}
              </div>}
            </div>)}
          </details>
        )}
        {!home && !error && <p>Checking approved metrics…</p>}
        {home && !run && (
          <>
            {goal.length > 1100 && (
              <p role="alert" className={s.warn}>
                Shorten your goal to 1,100 characters.
              </p>
            )}
            {parent && <p>Following up on “{parent.goal}”</p>}
            <Textarea
              aria-label="Team goal"
              rows={4}
              maxLength={1100}
              placeholder="Which figures should the team check?"
              value={goal}
              disabled={!!busy}
              onChange={(e) => setGoal(e.target.value)}
            />
            {q.draft && <small>Review the question and generate a fresh plan. No assignment has been scheduled.</small>}
            <div className={s.row}>
              {suggestion && (
                <Button
                  variant="link"
                  disabled={!!busy}
                  onClick={() => setGoal(suggestion)}
                >
                  Try an example
                </Button>
              )}
              <span className={s.spacer} />
              <SelectField
                aria-label="Request limit"
                disabled={!!busy}
                value={String(limit)}
                onChange={(e) => setLimit(Number(e.target.value))}
              >
                {[5, 6, 7].map((n) => (
                  <option key={n} value={n}>
                    Up to {n} requests · {n - 3} specialists
                  </option>
                ))}
              </SelectField>
              <Button
                disabled={
                  !!busy ||
                  !home.model ||
                  !home.catalog.length ||
                  goal.length > 1100 ||
                  goal.trim().length < 4
                }
                onClick={() =>
                  act("plan", () =>
                    read<Run>(base + "/plan", undefined, {
                      goal,
                      request_limit: limit,
                      parent: parent?.id || "",
                      model: home.model,
                      revision: home.revision,
                    }),
                  )
                }
              >
                {busy === "plan" ? "Planning…" : "Plan tasks"}
              </Button>
            </div>
            {home.model ? (
              <p>
                The model receives your goal, metric names, field names,
                assignments and review status. Figures and SQL stay in Pramanyx.
              </p>
            ) : (
              <p className={s.warn}>Check model access in Settings.</p>
            )}
            {home.catalog.length ? (
              <details open={!goal}>
                <summary>
                  {home.catalog.length} approved{" "}
                  {home.catalog.length === 1 ? "metric" : "metrics"} · all dates
                </summary>
                {home.catalog.map((m) => (
                  <div key={m.id} className={s.metric}>
                    <strong>{m.label}</strong>
                    <span>{m.fields.join(", ") || "Total only"}</span>
                  </div>
                ))}
              </details>
            ) : (
              <p>
                No eligible approved metrics on this connection. Choose another
                source in Coworker.
              </p>
            )}
          </>
        )}
        {run && (
          <>
            {run.previous && (
              <details>
                <summary>Previous goal</summary>
                <p>{run.previous}</p>
              </details>
            )}
            <h1>{run.goal}</h1>
            {run.team && <small>{run.team} · Saved plan</small>}
            {run.scheduled_for && <small>Scheduled for {formatTimestamp(run.scheduled_for * 1000, "short")}</small>}
            {planned && !run.scheduled_for && home?.can_save && roster?.mine && roster.shared && !roster.schedule?.enabled &&
              <details className={s.log}>
                <summary>Schedule for {home.department}</summary>
                <p>Review the assignments below. Each run uses your access and up to {run.tasks.length + 2} requests
                  {" "}on {run.model}. Results stay private. Department members with access see the schedule
                  and alerts here. A missed or failed run pauses the schedule.</p>
                {!home.schedule_clock ? <p className={s.warn}>The department schedule clock is offline.</p> :
                  <div className={s.row}>
                    <SelectField aria-label="Repeat department plan" disabled={!!busy} value={String(hours)}
                      onChange={e => setHours(Number(e.target.value))}>
                      {Object.entries(cadence).map(([h, text]) => <option key={h} value={h}>{text}</option>)}
                    </SelectField>
                    <small>First run in {hours === 1 ? "1 hour" : hours === 24 ? "24 hours" : "7 days"}</small>
                    <Button size="sm" disabled={!!busy}
                      onClick={() => void updateSchedule("/" + run.id + "/schedule", { hours, reviewed: true })}>
                      Approve recurring runs
                    </Button>
                  </div>}
              </details>}
            {home?.can_save && (planned || run.state === "complete") && <div className={s.row}>
              {savedRun === run.id && <small role="status">Team saved</small>}
              {saving === run.id ? <>
                <Input aria-label="Team name" placeholder="Team name" maxLength={80} value={teamName}
                  onChange={e => nameTeam(e.target.value)} disabled={!!busy} />
                {home.department && <SelectField aria-label="Share team with" value={department}
                    disabled={!!busy} onChange={e => share(e.target.value)}>
                  <option value="">Only me</option>
                  <option value={home.department}>{home.department}</option>
                </SelectField>}
                {department && <small>Shares the goal, roles, instructions and metric filters with {department}.</small>}
                <Button size="sm" disabled={!!busy || !teamName.trim()}
                  onClick={() => void updateTeams("/" + run.id + "/save-team", { name: teamName.trim(), department })}>Save plan</Button>
                <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => saveForm("")}>Cancel</Button>
              </> : <Button size="sm" variant="secondary" disabled={!!busy} onClick={() => {
                nameTeam(""); share(""); saveForm(run.id);
              }}>Save team</Button>}
            </div>}
            {run.message && <p className={s.warn}>{run.message}</p>}
            <Result run={run} />
            {run.tasks.length > 0 && (
              <>
                <div className={s.row}>
                  <strong>{run.tasks.length} specialists </strong>
                  <span className={s.spacer} />
                  {planned
                    ? "Read only · all dates"
                    : verified + " of " + run.tasks.length + " verified"}
                </div>
                <div className={s.grid} data-size={run.tasks.length}>
                  {run.tasks.map((t, i) => (
                    <Reading key={i} task={t} i={i} />
                  ))}
                </div>
                <div className={s.row}>
                  <strong>Reviewer</strong>
                  {run.review.state === "done"
                    ? "Accepted"
                    : label[run.review.state]}
                  {run.review.checks?.gap != null && (
                    <span>· Gap {num(run.review.checks.gap)}</span>
                  )}
                  <span className={s.spacer} />
                  <strong>Lead</strong>
                  {run.lead.state === "done"
                    ? "Delivered"
                    : label[run.lead.state]}
                </div>
              </>
            )}
            {run.tasks.length > 0 && home?.capacity && (
              <details className={s.log}>
                <summary>
                  Execution · {home.capacity.limit} workspace slots ·{" "}
                  {home.capacity.user_limit} per user
                </summary>
                <p>
                  {home.capacity.shared
                    ? "Shared queue across replicas"
                    : "Local queue"}
                  {home.capacity.workers
                    ? " · " +
                      home.capacity.workers +
                      " workers online, up to " +
                      home.capacity.ceiling
                    : ""}
                </p>
                <p>
                  {verified} saved {verified === 1 ? "reading" : "readings"} ·{" "}
                  {workerCount} {workerCount === 1 ? "worker" : "workers"} used
                </p>
                {run.checkpoint && (
                  <p>
                    Readings saved{" "}
                    {formatTimestamp(run.checkpoint * 1000, "short")} · review
                    reuses these values.
                  </p>
                )}
              </details>
            )}
            <Log run={run} />
            <div className={s.row} aria-live="polite">
              {active && (
                <small>Runs in the background. Reopen from Recent goals.</small>
              )}
              {planned && !busy && (
                <Button
                  variant="secondary"
                  onClick={() =>
                    draft(
                      run.goal,
                      run.parent && run.previous
                        ? { id: run.parent, goal: run.previous }
                        : undefined,
                    )
                  }
                >
                  Revise goal
                </Button>
              )}
              {(active ||
                planned ||
                run.state === "paused" ||
                run.state === "interrupted") && (
                <Button
                  variant="secondary"
                  disabled={!!busy}
                  onClick={() =>
                    act("stop", () =>
                      read<Run>(base + "/" + run.id + "/stop", undefined, {}),
                    )
                  }
                >
                  {planned ? "Discard plan" : "Stop team"}
                </Button>
              )}
              {planned && (
                <Button
                  variant="secondary"
                  disabled={!!busy || home?.model !== run.model}
                  onClick={() => start(run, true)}
                >
                  Pause after readings
                </Button>
              )}
              {(run.state === "paused" || run.state === "interrupted") &&
                (run.epoch ?? 5) < 5 && (
                  <Button
                    disabled={!!busy || home?.model !== run.model}
                    onClick={() => start(run)}
                  >
                    {busy === "run"
                      ? "Resuming…"
                      : uncertain
                        ? "Resume · allow " + uncertain + " extra requests"
                        : run.state === "paused"
                          ? "Resume review"
                          : "Resume unfinished work"}
                  </Button>
                )}
              {planned && (
                <Button
                  disabled={!!busy || home?.model !== run.model}
                  onClick={() => start(run)}
                >
                  {busy === "run" ? "Starting…" : "Run team"}
                </Button>
              )}
              {["complete", "held", "clarify", "interrupted"].includes(
                run.state,
              ) && (
                <>
                  <Button onClick={() => draft(next, run)}>Follow up</Button>
                  {shell && (
                    <Button
                      variant="secondary"
                      onClick={() =>
                        window.parent.postMessage(
                          {
                            type: "pramanyx:team-draft",
                            connection: conn,
                            text: next || run.goal,
                          },
                          shell,
                        )
                      }
                    >
                      Draft in chat
                    </Button>
                  )}
                </>
              )}
              {run.state === "stopped" && (
                <span>
                  Stopped. Requests already sent may still count toward usage.
                </span>
              )}
            </div>
          </>
        )}
      </div>
    </main>
  );
}

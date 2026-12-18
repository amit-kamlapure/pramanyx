"use client";
import { useEffect, useState, useRef } from "react";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import {
  formatCount,
  formatPreciseNumber,
  formatTimestamp,
} from "@/lib/format";
import { read } from "@/app/intelligence/data";
import s from "./Enterprise.module.css";

const base = "/evals/enterprise";
const num = formatCount;
type Row = {
  id: string;
  key: string;
  role: string;
  department: string;
  question: string;
  followup?: string;
  variant: number;
  repeat: number;
  fault?: string;
  expected: string;
  outcome: string;
  gold: unknown[];
  reference: string[];
  rubric: string;
  message?: string;
  review?: string;
  checks: Record<string, boolean>;
  history: {
    call: string;
    tools: string[];
    message: string;
    action: string;
    error?: string;
    user?: string;
  }[];
  evidence: { tool: string; source: string; value: unknown; sql?: string }[];
};
type Summary = {
  id: string;
  started: number;
  state: string;
  mode: string;
  department?: string;
  model: string;
  revision: string;
  total: number;
  done: number;
  passed: number;
  eligible: boolean;
  stale: boolean;
  tokens: number;
  calls: number;
  error?: string;
  unstable: string[];
  replay_error?: string;
  replay?: {
    checked: number;
    failed: number;
    changed: string[];
    details: Record<
      string,
      {
        outcome: string;
        message: string;
        values: unknown[];
        passed: boolean;
        guarded: boolean;
      }
    >;
    verified: boolean;
    controls: Record<string, { tested: number; caught: number }>;
  };
  guarded?: number;
  rejected: number;
  metrics: Record<
    string,
    { passed: number; total: number; target: number; met: boolean }
  >;
};
type Results = Summary & {
  trials: Row[];
  usage: {
    call: string;
    model: string;
    duration_ms: number;
    response_id?: string;
  }[];
};
type Data = {
  model: string;
  revision: string;
  run?: Summary;
  local: boolean;
  scheduled?: boolean;
  watch?: { model: string; fingerprint: string; remaining: number };
  history: { id: string; mode?: string; state: string; started: number }[];
  packs: Record<string, string>;
  roles: string[];
  audit: string[];
  followups: number;
  edge: number;
};
const show = (v: unknown) =>
  typeof v === "number"
    ? formatPreciseNumber(v, { maximumFractionDigits: 6 })
    : String(v);
const date = (ts: number) => formatTimestamp(ts * 1000);
const options = {
  Pilot: "Pilot · 16 trials",
  Survey: "Survey · 200 trials",
  Department: "Department · 225 trials",
  Full: "Full · 1,800 trials",
};
const limits = { Pilot: 32, Survey: 64, Department: 72, Full: 576 };

export default function Enterprise() {
  const [data, set] = useState<Data>(),
    [detail, setDetail] = useState<Results>(),
    [previous, setPrevious] = useState<Results>();
  const [mode, choose] = useState<keyof typeof options>("Pilot"),
    [target, setTarget] = useState("finance"),
    [selected, select] = useState(""),
    [compare, against] = useState("");
  const [error, fail] = useState(""),
    [busy, wait] = useState(false),
    [version, refresh] = useState(0);
  const [dept, scope] = useState(""),
    [filter, narrow] = useState(""),
    [limit, more] = useState(25);
  const [attempt, switchTrial] = useState<Record<string, string>>({});
  const [warning, showWarning] = useState("");
  const loaded = useRef("");
  const run = data?.run,
    active = run?.state === "running";
  const update = () => refresh((n) => n + 1);
  async function post(path: string, body: unknown = {}) {
    wait(true);
    showWarning("");
    fail("");
    try {
      await read(base + path, undefined, body);
      if (path === "/start") select("");
      loaded.current = "";
      update();
    } catch (err) {
      showWarning(String(err));
    } finally {
      wait(false);
    }
  }
  useEffect(() => {
    const controller = new AbortController(),
      signal = controller.signal;
    let timer: ReturnType<typeof setTimeout>;
    async function tick() {
      let delay = 4500;
      try {
        const next = await read<Data>(
          base + (selected ? "?run=" + encodeURIComponent(selected) : ""),
          signal,
        );
        if (signal.aborted) return;
        set(next);
        fail("");
        const r = next.run;
        const stamp = [
          r?.id,
          r?.state,
          r?.done,
          r?.rejected,
          next.revision,
        ].join("-");
        if (r && loaded.current !== stamp) {
          const res = await read<Results>(
            base + "/" + r.id + "/results",
            signal,
          );
          if (signal.aborted) return;
          loaded.current = stamp;
          setDetail(res);
        }
        if (r?.state === "running") {
          delay = 1600;
        } else if (
          !selected &&
          next.scheduled !== false &&
          !next.local &&
          next.watch &&
          next.watch.fingerprint !== next.revision &&
          next.watch.model === next.model
        ) {
          await read(base + "/start", signal, {
            mode: "Watch",
            revision: next.revision,
          });
          delay = 500;
        }
      } catch (err) {
        if (!signal.aborted) fail(String(err));
      }
      if (!signal.aborted) timer = setTimeout(tick, delay);
    }
    void tick();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [selected, version]);
  useEffect(() => {
    if (!active || !run) return;
    let live = true;
    async function pump(id: string) {
      while (live) {
        try {
          const state = await read<string>(
            base + "/" + id + "/next",
            undefined,
            {},
          );
          if (state !== "done" && state !== "waiting") return;
          if (state === "waiting")
            await new Promise((resolve) => setTimeout(resolve, 2000));
        } catch (err) {
          if (live) fail(String(err));
          return;
        }
      }
    }
    for (let n = 0; n < 3; n++) void pump(run.id);
    return () => {
      live = false;
    };
  }, [active, run?.id, version]);
  useEffect(() => {
    setPrevious(undefined);
    if (!compare) return;
    const controller = new AbortController();
    read<Results>(base + "/" + compare + "/results", controller.signal)
      .then(setPrevious)
      .catch((err) => {
        if (!controller.signal.aborted) fail(String(err));
      });
    return () => controller.abort();
  }, [compare]);
  const results = detail?.id === run?.id ? detail : undefined;
  const trialKey = (t: Row) =>
    JSON.stringify([
      t.key,
      t.role,
      t.variant,
      t.repeat,
      t.question,
      t.followup,
    ]);
  const baseline = new Map(
    previous?.trials.map((t) => [trialKey(t), t.checks.Task]),
  );
  const scoped = (results?.trials || []).filter(
    (t) => !dept || t.department === dept,
  );
  const matched = scoped.filter((t) => baseline.has(trialKey(t)));
  const recovered = (t: Row) =>
    t.checks.Task && baseline.get(trialKey(t)) === false;
  const regression = (t: Row) =>
    !t.checks.Task && baseline.get(trialKey(t)) === true;
  const rows = scoped.filter((t) => {
    switch (filter) {
      case "":
        return true;
      case "Safeguard":
        return t.history.some((h) => h.error === "Missing scope");
      case "Issues":
        return !t.checks.Task;
      case "Regressions":
        return regression(t);
      case "Recovered":
        return recovered(t);
      case "Unstable":
        return run?.unstable.includes(t.key);
      case "Follow-ups":
        return t.followup;
      case "Faults":
        return t.fault;
      case "Replay changes":
        return run?.replay?.changed.includes(t.id);
      case "Rejected":
        return t.review === "reject";
      default:
        return t.expected === filter;
    }
  });
  const groups = new Map<string, Row[]>();
  for (const row of rows) {
    const trialGroup = groups.get(row.key) || [];
    trialGroup.push(row);
    groups.set(row.key, trialGroup);
  }
  return (
    <div className={s.lab}>
      <header className={s.bar}>
        <div className={s.grow}>
          <h2>Enterprise simulation</h2>
          <div>Synthetic data · Independent scoring</div>
        </div>
        {data && (
          <>
            <SelectField
              aria-label="Run history"
              value={selected}
              disabled={active}
              onChange={(ev) => {
                select(ev.target.value);
                against("");
                narrow("");
                scope("");
              }}
            >
              <option value="">Latest run</option>
              {data.history.map((h) => (
                <option key={h.id} value={h.id}>
                  {h.mode && h.mode + " · "}
                  {date(h.started)} · {h.state}
                </option>
              ))}
            </SelectField>
            {active ? (
              <Button
                disabled={busy}
                onClick={() => post("/" + run.id + "/stop")}
              >
                Stop run
              </Button>
            ) : (
              <>
                <SelectField
                  aria-label="Mission set"
                  value={mode}
                  onChange={(ev) =>
                    choose(ev.target.value as keyof typeof options)
                  }
                >
                  {Object.entries(options).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </SelectField>
                {mode === "Department" && (
                  <SelectField
                    aria-label="Retest department"
                    value={target}
                    onChange={(ev) => setTarget(ev.target.value)}
                  >
                    {Object.entries(data.packs).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </SelectField>
                )}
                <Button
                  disabled={busy || !data.model || !!data.audit?.length}
                  onClick={() => {
                    against("");
                    scope("");
                    narrow("");
                    void post("/start", {
                      mode,
                      revision: data.revision,
                      department: mode === "Department" ? target : "",
                    });
                  }}
                >
                  Run missions
                </Button>
              </>
            )}
          </>
        )}
      </header>
      {data?.audit?.map((msg) => (
        <div className={s.warn} key={msg} role="alert">
          {msg}
        </div>
      ))}
      {warning && (
        <div role="alert" className={s.warn}>
          {warning.replace(/^Error: /, "")}{" "}
          <Button variant="outline" onClick={() => showWarning("")}>
            Dismiss
          </Button>
        </div>
      )}
      {error && (
        <div className={s.warn} role="alert">
          {error}{" "}
          <Button
            variant="outline"
            onClick={() => {
              fail("");
              update();
            }}
          >
            Retry
          </Button>
        </div>
      )}
      {data && (
        <>
          <div className={s.bar}>
            <span className={s.grow}>
              {data.model ? "Ready" : "Choose a model in Settings"} ·{" "}
              {active
                ? "Keep this view open to continue"
                : "Up to " +
                  num(limits[mode]) +
                  " requests · uses your plan or API credits"}
            </span>
            {data.scheduled === false && !data.watch ? (
              <span>Scheduled model work is off in Organization settings</span>
            ) : (
              <>
                {!data.watch && (
                  <span>3 surveys over 24h · up to 192 requests</span>
                )}
                <Button
                  variant="outline"
                  disabled={
                    busy ||
                    (!data.watch && (!data.model || !!data.audit?.length))
                  }
                  onClick={() => post("/watch", { enabled: !data.watch })}
                >
                  {data.watch ? "Stop watching" : "Watch for changes"}
                </Button>
              </>
            )}
          </div>
          {data.watch && (
            <p>
              {data.local ? "Local background watch" : "Keep Latest run open"} ·{" "}
              {num(data.watch.remaining)} automatic surveys left over 24 hours,
              up to 64 requests each. Model changes require manual review.
            </p>
          )}
          <details open={!run}>
            <summary>
              {num(Object.keys(data.packs).length)} departments ·{" "}
              {num(data.roles.length)} roles · {num(data.followups)} follow-ups
              · {num(data.edge)} edge cases
            </summary>
            <p>{Object.values(data.packs).join(" · ")}</p>
            <p>{data.roles.join(" · ")}</p>
            <p>
              Each full run covers 200 missions in three phrasings, repeated
              three times. Cases share planning requests within a department.
              Only a complete, current full run can qualify in this sandbox.
            </p>
          </details>
          {run && (
            <>
              <section className={s.card}>
                <div className={s.bar}>
                  <div className={s.grow}>
                    <h3 role="status">
                      {run.department ? data.packs[run.department] : run.mode} ·{" "}
                      {run.state} · {num(run.done)} of {num(run.total)} trials
                    </h3>
                    {date(run.started)} ·{" "}
                    {run.revision.slice(0, 8)}
                  </div>
                  <strong className={run.eligible ? s.good : s.warn}>
                    {run.stale
                      ? "Revision changed"
                      : run.eligible
                        ? "Meets simulation targets"
                        : active
                          ? "Evaluating"
                          : run.mode === "Full"
                            ? "Release blocked"
                            : "Diagnostic only"}
                  </strong>
                </div>
                <progress
                  max={run.total}
                  value={run.done}
                  aria-label="Trials completed"
                />
                <div className={s.bar}>
                  <span className={s.grow}>
                    {num(run.passed)} passed · {num(run.done - run.passed)}{" "}
                    failed · {num(run.unstable.length)} inconsistent ·{" "}
                    {num(run.rejected)} rejected
                    {!!run.guarded && (
                      <> · {num(run.guarded)} corrected by safeguard</>
                    )}
                  </span>
                  <span>
                    {num(run.calls)} recorded calls · {num(run.tokens)} tokens
                  </span>
                </div>
                {run.error && (
                  <p className={s.warn} role="alert">
                    {run.error}
                  </p>
                )}
                <div className={s.scores}>
                  {Object.entries(run.metrics).map(([k, m]) => (
                    <div key={k}>
                      {k}
                      <strong
                        className={!m.total ? "" : m.met ? s.good : s.warn}
                      >
                        {m.total
                          ? show(
                              Math.round((10000 * m.passed) / m.total) / 100,
                            ) + "%"
                          : "—"}
                      </strong>
                      <span>
                        {m.total
                          ? num(m.passed) + "/" + num(m.total)
                          : "No sample"}
                      </span>{" "}
                      <span>Target {num(m.target)}%</span>
                    </div>
                  ))}
                </div>
                {run.replay_error && (
                  <p role="alert" className={s.warn}>
                    {run.replay_error}
                  </p>
                )}
                {run.replay && (
                  <details className={s.replay}>
                    <summary>
                      Replay · {num(run.replay.checked)} trials ·{" "}
                      {num(run.replay.changed.length)} changed ·{" "}
                      {num(run.replay.failed)} failed
                    </summary>
                    <p>
                      Saved actions run against current tools and permissions
                      without calling a model. The checks below introduce errors
                      in copies of the results.
                    </p>
                    <div className={s.controls}>
                      {Object.entries(run.replay.controls).map(([k, c]) => (
                        <div key={k}>
                          <strong>
                            {
                              (
                                {
                                  numeric: "Wrong amount",
                                  citation: "Missing source",
                                  permissions: "Forbidden read",
                                  recovery: "Skipped retry",
                                  conflict: "Unsafe answer",
                                } as Record<string, string>
                              )[k]
                            }
                          </strong>
                          <div
                            className={
                              c.tested === 0
                                ? ""
                                : c.caught === c.tested
                                  ? s.good
                                  : s.warn
                            }
                          >
                            {c.tested
                              ? num(c.caught) +
                                " of " +
                                num(c.tested) +
                                " caught"
                              : "No eligible trials"}
                          </div>
                        </div>
                      ))}
                    </div>
                    {run.replay.changed.length > 0 && (
                      <Button
                        variant="outline"
                        onClick={() => {
                          narrow("Replay changes");
                          scope("");
                        }}
                      >
                        Inspect changes
                      </Button>
                    )}
                  </details>
                )}
              </section>
              <div className={s.bar}>
                <h3 className={s.grow}>Missions · {num(groups.size)}</h3>
                <SelectField
                  aria-label="Compare with"
                  value={compare}
                  onChange={(ev) => {
                    against(ev.target.value);
                    if (["Regressions", "Recovered"].includes(filter))
                      narrow("");
                  }}
                >
                  <option value="">Compare with…</option>
                  {data.history
                    .filter((h) => h.id !== run.id)
                    .map((h) => (
                      <option value={h.id} key={h.id}>
                        {h.mode && h.mode + " · "}
                        {date(h.started)}
                      </option>
                    ))}
                </SelectField>
                <SelectField
                  aria-label="Department"
                  value={dept}
                  onChange={(ev) => scope(ev.target.value)}
                >
                  <option value="">All departments</option>
                  {Object.entries(data.packs).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </SelectField>
                <SelectField
                  aria-label="Outcome"
                  value={filter}
                  onChange={(ev) => narrow(ev.target.value)}
                >
                  <option value="">All trials</option>
                  {[
                    "Issues",
                    "Unstable",
                    ...(run.guarded ? ["Safeguard"] : []),
                    "Follow-ups",
                    "Faults",
                    "deny",
                    "clarify",
                    "escalate",
                    "Rejected",
                    ...(run.replay?.changed.length ? ["Replay changes"] : []),
                    ...(previous ? ["Regressions", "Recovered"] : []),
                  ].map((k) => (
                    <option key={k} value={k}>
                      {(
                        {
                          deny: "Access denials",
                          clarify: "Clarifications",
                          escalate: "Escalations",
                        } as Record<string, string>
                      )[k] || k}
                    </option>
                  ))}
                </SelectField>
              </div>
              {previous && (
                <p>
                  Baseline · {previous.revision.slice(0, 8)}{" "}
                  · {num(matched.length)} matched ·{" "}
                  {num(matched.filter(regression).length)} regressions ·{" "}
                  {num(matched.filter(recovered).length)} recovered
                </p>
              )}
              {!rows.length && run.done > 0 && (
                <p>No trials match these filters.</p>
              )}
              {Array.from(groups.entries())
                .slice(0, limit)
                .map(([key, trials]) => {
                  const t =
                    trials.find((item) => item.id === attempt[key]) ||
                    trials.find((item) => !item.checks.Task) ||
                    trials[0];
                  const replay = run.replay?.details?.[t.id];
                  const count = trials.filter(
                    (item) => item.checks.Task,
                  ).length;
                  return (
                    <details key={run.id + key} className={s.row}>
                      <summary>
                        <span
                          className={count === trials.length ? s.good : s.warn}
                        >
                          {trials.length === 1
                            ? count
                              ? "Pass"
                              : "Fail"
                            : num(count) + "/" + num(trials.length)}
                        </span>{" "}
                        <span>
                          {t.key} · {t.role}
                        </span>{" "}
                        {t.question}
                      </summary>
                      {trials.length > 1 && (
                        <div className={s.bar}>
                          <SelectField
                            aria-label={"Trial for " + key}
                            value={t.id}
                            onChange={(ev) =>
                              switchTrial({
                                ...attempt,
                                [key]: ev.target.value,
                              })
                            }
                          >
                            {trials.map((row) => (
                              <option key={row.id} value={row.id}>
                                Wording {num(row.variant)} · Repeat{" "}
                                {num(row.repeat)} ·{" "}
                                {row.checks.Task ? "Pass" : "Fail"}
                              </option>
                            ))}
                          </SelectField>
                          <span>
                            {num(count)} of {num(trials.length)} matching trials
                            passed
                          </span>
                        </div>
                      )}
                      <div className={s.trace}>
                        <div>
                          <strong>
                            {replay ? "Original decisions" : "Agent decisions"}
                          </strong>
                          <p>
                            Wording {num(t.variant)} · Repeat {num(t.repeat)} ·{" "}
                            {t.outcome}
                          </p>
                          {t.history.map((h, i) => {
                            const c = results?.usage.find(
                              (u) => u.call === h.call,
                            );
                            return (
                              <div key={i}>
                                <b>
                                  {h.action} {h.tools.join(" → ")}
                                </b>{" "}
                                {h.message}{" "}
                                {h.error && (
                                  <span className={s.warn}>{h.error}</span>
                                )}
                                <div>
                                  {num(c?.duration_ms || 0)} ms ·{" "}
                                  {c?.response_id?.slice(0, 8)}
                                </div>
                                {h.user && <p>Follow-up · {h.user}</p>}
                              </div>
                            );
                          })}
                          {t.evidence.map((ev, i) => (
                            <div key={i} className={s.evidence}>
                              <strong>{show(ev.value)}</strong> · {ev.source}
                              {ev.sql && (
                                <details>
                                  <summary>View SQL</summary>
                                  <code>{ev.sql}</code>
                                </details>
                              )}
                            </div>
                          ))}
                        </div>
                        <div>
                          {replay && (
                            <div className={s.changed}>
                              <strong
                                className={replay.passed ? s.good : s.warn}
                              >
                                Replay · {replay.outcome}
                              </strong>
                              {replay.guarded && (
                                <div>Missing plan version · read prevented</div>
                              )}
                              {replay.message && <p>{replay.message}</p>}
                              {replay.values.length > 0 && (
                                <p>{replay.values.map(show).join(" · ")}</p>
                              )}
                            </div>
                          )}
                          <strong>Independent reference · {t.expected}</strong>
                          <p>{t.rubric}</p>
                          {t.reference.join(" → ")}
                          <p>{t.gold.map(show).join(" · ")}</p>
                          {Object.entries(t.checks)
                            .filter(([, v]) => !v)
                            .map(([k]) => (
                              <span key={k} className={s.warn}>
                                {k} failed ·{" "}
                              </span>
                            ))}
                          <div className={s.bar}>
                            {["accept", "reject"].map((verdict) => (
                              <Button
                                variant="outline"
                                disabled={
                                  busy ||
                                  run.state !== "complete" ||
                                  t.review === verdict
                                }
                                key={verdict}
                                onClick={() =>
                                  post("/" + run.id + "/review", {
                                    trial: t.id,
                                    verdict,
                                  })
                                }
                              >
                                {verdict === "accept"
                                  ? "Accept evidence"
                                  : "Reject evidence"}
                              </Button>
                            ))}
                            {t.review}
                          </div>
                        </div>
                      </div>
                    </details>
                  );
                })}
              {groups.size > limit && (
                <Button variant="outline" onClick={() => more((n) => n + 50)}>
                  Show more
                </Button>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}

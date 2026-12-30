"use client";

import { useEffect, useState } from "react";
import { ReferenceChecks } from "./ReferenceChecks";
import { AnswerComparison } from "./AnswerComparison";
import { Button } from "@/components/ui/button";
import { getTraces, type SessionEvent, type TraceDetail, type TraceSummary } from "@/lib/api";
import { fmtMs } from "@/lib/cost";
import { getApiBase } from "@/lib/config";
import { formatCount as count, pct } from "@/lib/format";

type WindowState = { scope: "question"; active: boolean; remaining: number; trace_id: string };

async function capture(method: "GET" | "POST" | "DELETE", run: TraceDetail): Promise<WindowState> {
  const response = await fetch(`${getApiBase()}/obs/prompt-capture?question_only=true`, {
    method, cache: "no-store",
    ...(method === "POST" ? {
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: run.question, conn_id: run.conn_id,
        calls: 20, minutes: 10, reason: `Inspect model usage for a repeat of ${run.trace_id}` }),
    } : {}),
  });
  if (!response.ok) throw new Error(response.status === 403 ? "Capture requires an administrator."
    : `Could not ${method === "GET" ? "check" : "change"} capture (${response.status}).`);
  const state = await response.json();
  if (state.scope !== "question") throw new Error("Restart the updated API to enable single-run capture.");
  return state;
}

function CaptureControl({ run }: { run: TraceDetail }) {
  const [state, setState] = useState<WindowState>();
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, refresh] = useState(0);
  useEffect(() => {
    let live = true;
    if (busy || problem) return;
    const check = () => capture("GET", run).then(s => {
      if (live) { setState(s); setProblem(""); }
    }).catch(e => { if (live) setProblem(e.message); });
    void check();
    const timer = state?.active ? setInterval(check, 5000) : undefined;
    return () => { live = false; clearInterval(timer); };
  }, [run, state?.active, busy, revision, problem]);
  async function toggle() {
    setBusy(true);
    try { setState(await capture(state?.active ? "DELETE" : "POST", run)); }
    catch (e) { setProblem((e as Error).message); }
    finally { setBusy(false); }
  }
  if (problem) return <div role="status">{problem} <Button variant="ghost" size="xs"
    onClick={() => { setProblem(""); refresh(v => v + 1); }}>Refresh</Button></div>;
  if (!state) return null;
  return <div className="flex items-center flex-wrap gap-2 aug-fs-xs" style={{ color: "var(--t2)" }}>
    <Button size="xs" variant="secondary" disabled={busy} onClick={toggle}>
      {state.active ? "Stop capture" : "Capture next matching run"}
    </Button>
    <span role="status">{state.active
      ? `Capture on · ${state.trace_id ? "Run " + state.trace_id : "Waiting for your matching question"} · ${state.remaining} calls left`
      : "Records prompts and responses when you repeat this question on this connection. Up to 20 calls or 10 minutes."}</span>
  </div>;
}

function block(title: string, value: unknown) {
  if (value == null) return null;
  return <div className="my-3 min-w-0">
    <strong>{title}</strong>
    <pre className="aug-fs-xs my-1" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere",
      lineHeight: 1.6, maxHeight: "38vh", overflowY: "auto" }}>
      {typeof value === "string" ? value : JSON.stringify(value, null, 2)}
    </pre>
  </div>;
}

function callLabel(event: SessionEvent) {
  const p = event.payload ?? {};
  const caller = String(p.caller ?? event.role ?? event.name ?? "Model").replace(/^pramanyx\.(agent\.)?/, "");
  if (caller === "tool_loop:<lambda>") {
    if (p.capture_format === "responses") {
      try {
        const tool = JSON.parse(String(p.response)).tool_calls?.[0]?.function?.name;
        if (tool) return `Analyst · ${tool}`;
      } catch { /* A truncated response may end mid-argument. */ }
    }
    return "Analyst";
  }
  if (caller === "contribution:recognize") return "Interpret comparison";
  if (caller === "investigate:<lambda>") return "Interpret question";
  if (caller === "explore:build_analysis_ledger") return "Define metrics and entities";
  if (caller === "investigate:_run_synth") return "Draft answer";
  if (caller === "investigate:ada_synthesize") return "Write answer";
  if (caller === "actions.propose:propose_actions") return "Propose actions";
  return caller;
}

function exchange(event: SessionEvent) {
  const p = event.payload ?? {};
  if (!event.content_captured) return <p>Content was not recorded for this call.</p>;
  const truncated = Object.keys(p).some(k => k.endsWith("_truncated") && p[k]);
  const wire = p.capture_format === "responses";
  let request, reply;
  if (wire && !truncated) {
    try {
      request = JSON.parse(String(p.user_prompt));
      reply = JSON.parse(String(p.response));
    } catch { request = undefined; }
  }
  return <div className="aug-fs-sm min-w-0">
    <div className="aug-fs-xs" style={{ color: "var(--t2)" }}>
      {event.model} · {String(p.caller ?? event.role ?? "")}
      {typeof p.cached_tokens === "number" && ` · ${count(p.cached_tokens)} cached input tokens`}
      {typeof p.reasoning_tokens === "number" && ` · ${count(p.reasoning_tokens)} reasoning tokens within output`}
    </div>
    {truncated && <p>Capture truncated. Some text is missing.</p>}
    {!!event.credentials_masked && <p>Credentials have been masked.</p>}
    {!wire && <p>Application capture only. Provider formatting may differ.</p>}
    {block("System instructions", p.system_prompt)}
    {request && Array.isArray(request.input) ? <>
      {request.input.map((item: Record<string, unknown>, i: number) =>
        <div key={`${event.seq}-input-${i}`}>{block(`Input ${i + 1} · ${item.role ?? item.type}`, item.content ?? item)}</div>)}
      <details><summary className="cursor-pointer">Full request including tools and settings</summary>
        {block("Request body", { ...request, ...(p.system_prompt ? { instructions: p.system_prompt } : {}) })}</details>
    </> : block(wire ? "Request excluding instructions" : "User prompt", p.user_prompt)}
    {block("Response", reply?.tool_calls ? reply : reply?.content ?? p.response)}
  </div>;
}

// Absent call records alone cannot establish zero usage. Require the
// completed analyst's explicit receipt and the executed query.
function checkedWithoutModel(run: TraceDetail) {
  return run.ok && !run.events.some(e => e.kind === "llm_call") &&
    run.events.some(e => e.name === "ask.analyst" && e.ok && e.payload?.checked_comparison === true) &&
    run.events.some(e => e.name === "sql.execute" && e.ok && e.kind === "tool_call_result");
}

function RunTiming({ run, previous }: { run: TraceDetail; previous?: TraceSummary }) {
  const intake = run.timeline?.nodes.find(n => n.name === "ada_intake")?.offset_ms;
  const sql = run.events.filter(e => e.kind === "tool_call_result" && e.name === "sql.execute");
  const models = run.events.filter(e => e.kind === "llm_call");
  const elapsed = (items: SessionEvent[]) => items.every(e => e.duration_ms != null)
    ? fmtMs(items.reduce((sum, e) => sum + (e.duration_ms ?? 0), 0)) : "—";
  if (intake == null || !run.ok) return null;
  return <div className="flex flex-wrap gap-x-4 gap-y-1 mt-2 aug-fs-xs" style={{ color: "var(--t2)" }}>
    <span>Before intake {previous?.before_intake_ms != null && `${fmtMs(previous.before_intake_ms)} → `}{fmtMs(intake)}</span>
    {sql.length > 0 && <span>SQL {elapsed(sql)}</span>}
    {(models.length > 0 || checkedWithoutModel(run)) && <span>Model {previous?.model_ms != null &&
      `${fmtMs(previous.model_ms)} → `}{elapsed(models)}</span>}
  </div>;
}

/** Compare only matching completed runs. Use index totals so reading this
 * trace never fetches the prompt payloads of any other run. */
function TokenComparison({ run }: { run: TraceDetail }) {
  const [previous, setPrevious] = useState<TraceSummary>();
  const [error, setError] = useState(false);
  const first = run.events[0];
  const user = run.events.find(e => e.user_id)?.user_id;
  useEffect(() => {
    if (!run.ok || !first?.at || !run.conn_id || !run.question || run.question.length >= 2000) return;
    let live = true;
    // The connection is attached to the ask event. Filtering individual
    // events by connection before grouping drops the model usage rows.
    getTraces({ user_id: user || undefined, status: "ok", limit: 100, until: first.at })
      .then(({ traces }) => {
        if (!live) return;
        setPrevious(traces.find(t => t.trace_id !== run.trace_id && t.ok && t.started < first.at &&
          t.question === run.question && t.conn_id === run.conn_id && (t.user_id || "") === (user || "") &&
          (t.agent_id || "") === (run.agent_id || "") && t.llm_calls > 0));
      })
      .catch(() => { if (live) setError(true); });
    return () => { live = false; };
  }, [run, first, user]);
  if (error) return <p role="status">Could not load prior token usage.</p>;
  if (!previous) return <RunTiming run={run} />;
  const calls = run.events.filter(e => e.kind === "llm_call" && !e.payload?.refused);
  if (previous.calls_without_usage || !previous.total_tokens || previous.prompt_tokens == null ||
      previous.completion_tokens == null || (!calls.length && !checkedWithoutModel(run)) ||
      calls.some(e => e.total_tokens == null || e.prompt_tokens == null || e.completion_tokens == null)) {
    return <p>Usage is incomplete for this comparison.</p>;
  }
  const input = calls.reduce((n, c) => n + (c.prompt_tokens ?? 0), 0);
  const output = calls.reduce((n, c) => n + (c.completion_tokens ?? 0), 0);
  const change = input + output - previous.total_tokens;
  const saved = previous.duration_ms != null && run.duration_ms != null ? previous.duration_ms - run.duration_ms : null;
  return <section aria-label="Token comparison" className="my-3" style={{ fontVariantNumeric: "tabular-nums" }}>
    <strong>{change === 0 ? "Same token count" :
      `${count(Math.abs(change))} ${change < 0 ? "fewer" : "more"} tokens (${pct(Math.abs(change) / previous.total_tokens, 1)})`}</strong>
    <div style={{ color: "var(--t2)" }} className="aug-fs-xs">Compared with the previous completed model run of this question</div>
    {saved != null && saved !== 0 && !!previous.duration_ms && <div className="mt-1">
      {fmtMs(Math.abs(saved))} {saved > 0 ? "faster" : "slower"} ({pct(Math.abs(saved) / previous.duration_ms, 1)})
    </div>}
    <div className="overflow-x-auto">
    <table aria-label="Before and after usage" className="w-full text-right aug-fs-sm mt-2">
      <thead className="aug-fs-xs" style={{ color: "var(--t2)" }}><tr>
        <th className="text-left">Trace</th><th>Calls</th><th>Input</th><th>Output</th><th>Total</th><th>Time</th>
      </tr></thead>
      <tbody>
        <tr><th className="text-left font-normal">Before · {previous.trace_id}</th>
          <td>{count(previous.llm_calls)}</td><td>{count(previous.prompt_tokens)}</td>
          <td>{count(previous.completion_tokens)}</td><td>{count(previous.total_tokens)}</td>
          <td>{previous.duration_ms != null ? fmtMs(previous.duration_ms) : "—"}</td></tr>
        <tr><th className="text-left font-normal">After · {run.trace_id}</th>
          <td>{count(calls.length)}</td><td>{count(input)}</td><td>{count(output)}</td>
          <td><strong>{count(input + output)}</strong></td>
          <td><strong>{run.duration_ms != null ? fmtMs(run.duration_ms) : "—"}</strong></td></tr>
      </tbody>
    </table>
    </div>
    <RunTiming run={run} previous={previous} />
  </section>;
}

export function TracePrompts({ run }: { run: TraceDetail }) {
  const calls = run.events.filter(e => e.kind === "llm_call");
  const checked = checkedWithoutModel(run);
  const sum = (k: "prompt_tokens" | "completion_tokens" | "total_tokens") =>
    (calls.length || checked) && calls.every(e => e[k] != null) ? count(calls.reduce((n, e) => n + (e[k] ?? 0), 0)) : "—";
  return <div className="aug-fs-sm" style={{ overflowY: "auto", minHeight: 0, flex: 1, padding: "12px 20px" }}>
    <div className="mb-3"><strong>{sum("total_tokens")} tokens</strong> · {sum("prompt_tokens")} input · {sum("completion_tokens")} output
      <div className="aug-fs-xs" style={{ color: "var(--t2)" }}>
        {checked ? "Verified directly from the query result. No model prompt was sent."
          : calls.length ? `${calls.filter(e => e.content_captured).length} of ${calls.length} calls captured`
          : "No model calls recorded."} · {run.trace_id}
      </div>
    </div>
    <ReferenceChecks run={run} key={`references-${run.trace_id}`} />
    <AnswerComparison run={run} key={`answers-${run.trace_id}`} />
    <TokenComparison key={run.trace_id} run={run} />
    {run.question && run.conn_id && <CaptureControl run={run} />}
    <div className="mt-3" style={{ fontVariantNumeric: "tabular-nums" }}>
      {calls.map((e, i) => {
        const caller = callLabel(e);
        return <details key={e.seq} className="py-2">
          <summary className="cursor-pointer" style={{ overflowWrap: "anywhere" }}>
            <strong>{i + 1}. {caller}</strong>
            <span className="aug-fs-xs inline-block ml-2" style={{ color: "var(--t2)" }}>
              {count(e.prompt_tokens)} in + {count(e.completion_tokens)} out = {count(e.total_tokens)}
            </span>
          </summary>
          {exchange(e)}
        </details>;
      })}
    </div>
  </div>;
}

"use client";

import { useState } from "react";
import { Loading } from "@/components/ui/states";
import { Button } from "@/components/ui/button";
import { getTraces, traceRunId, type TraceDetail, type TraceSummary } from "@/lib/api";
import { formatCount } from "@/lib/format";

import { evidence } from "./answerEvidence";

type Result = { run: TraceSummary; match?: boolean; message: string };

function usage(t: TraceSummary, n: number | undefined) {
  return t.llm_calls && !t.calls_without_usage && n != null ? formatCount(n) : "—";
}

export function AnswerComparison({ run }: { run: TraceDetail }) {
  const [choices, setChoices] = useState<TraceSummary[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [results, setResults] = useState<Result[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const user = run.events.find(e => e.user_id)?.user_id;
  if (!run.ok || !traceRunId(run) || !run.conn_id || !run.question) return null;

  async function choose() {
    setBusy(true);
    setError("");
    try {
      const { traces } = await getTraces({ user_id: user || undefined, limit: 100 });
      const scoped = traces.filter(t => t.question && t.trace_id !== run.trace_id &&
        t.conn_id === run.conn_id && (t.user_id || "") === (user || "") && (t.agent_id || "") === (run.agent_id || ""));
      if (!scoped.length) throw new Error("No other recent questions on this connection.");
      setChoices(scoped);
      setSelected(scoped.slice(0, 5).map(t => t.trace_id));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  async function compare() {
    setBusy(true);
    setError("");
    try {
      const ref = await evidence(traceRunId(run));
      const picks = choices.filter(t => selected.includes(t.trace_id)).reverse();
      setResults(await Promise.all(picks.map(async t => {
        if (!t.ok) return { run: t, message: t.ok === false ? "Failed" : "Unfinished" };
        try {
          const other = await evidence(traceRunId(t));
          const match = JSON.stringify(ref.tables) === JSON.stringify(other.tables);
          return { run: t, match, message: match ? `${ref.cells}/${ref.cells} cells` : "Differs" };
        } catch (e) { return { run: t, message: (e as Error).message }; }
      })));
    } catch (e) { setError(`Reference · ${(e as Error).message}`); }
    finally { setBusy(false); }
  }

  const matches = results.filter(r => r.match).length;
  const fast = results.filter(r => r.run.duration_ms != null && r.run.duration_ms < 10000 && r.run.ok).length;
  const rows = results.map(({ run: t, message }) => {
    const previous = choices.find(p => p.ok && p.started < t.started && p.question === t.question && t.question.length < 2000);
    return { t, message, previous };
  });
  const seconds = (ms: number | null) => ms == null ? "—" : (ms / 1000).toFixed(2) + "s";
  const current = results.map(r => r.run);
  const totals = (runs: TraceSummary[]) => runs.every(r => usage(r, r.total_tokens) !== "—")
    ? formatCount(runs.reduce((sum, r) => sum + (r.total_tokens ?? 0), 0)) : "—";
  const prior = rows.flatMap(r => r.previous ? [r.previous] : []);
  return <section className="my-3 aug-fs-sm" aria-label="Compare answers">
    {!choices.length ? <Button size="xs" variant="secondary" onClick={choose} disabled={busy}>
      Compare answers
    </Button> : <>
      <div className="flex items-center gap-2 flex-wrap">
        <strong>{results.length ? `${matches}/${results.length} matched · ${fast}/${results.length} under 10s` : "Choose runs to compare"}</strong>
        {results.length > 0 && <Button size="xs" variant="ghost" onClick={() => setResults([])}>Edit selection</Button>}
        <Button size="xs" variant="ghost" disabled={busy}
          onClick={() => { setChoices([]); setResults([]); setError(""); }}>Close</Button>
      </div>
      <details className="aug-fs-xs my-1" style={{ color: "var(--t2)" }}>
        <summary className="cursor-pointer">Reference · {run.trace_id} · Cited result cells and column names</summary>
        {run.question}
      </details>
      {!results.length ? <>
        <Button size="xs" variant="secondary" disabled={busy || !selected.length} onClick={compare}>
          Compare {selected.length} selected
        </Button>
        <div className="overflow-y-auto mt-2" style={{ maxHeight: "35vh" }}>
          {choices.map(t => <label key={t.trace_id} className="flex items-start py-1 gap-2 cursor-pointer">
            <input type="checkbox" checked={selected.includes(t.trace_id)} disabled={busy}
              onChange={e => setSelected(e.target.checked ? [...selected, t.trace_id] : selected.filter(id => id !== t.trace_id))} />
            <span>{t.trace_id} · {t.question}</span>
          </label>)}
        </div>
      </> : <div className="overflow-x-auto">
        <div className="aug-fs-xs my-2">
          Total tokens · {prior.length === rows.length && <>{totals(prior)} → </>}<strong>{totals(current)}</strong>
          {prior.length > 0 && <span style={{ color: "var(--t2)" }}> · Prior runs of the same wording appear below each result.</span>}
        </div>
        <table className="w-full text-right aug-fs-xs" style={{ fontVariantNumeric: "tabular-nums", minWidth: 445 }} aria-label="Answer accuracy and usage">
          <thead style={{ color: "var(--t2)" }}><tr>
            <th className="text-left">Question</th><th>Match</th><th>Time</th><th>Calls</th><th>Input</th><th>Output</th><th>Tokens</th>
          </tr></thead>
          {rows.map(({ t, message, previous }, i) => <tbody key={t.trace_id} className="align-top">
            <tr>
              <td className="text-left pt-2"><details><summary className="cursor-pointer">
                <span className="inline-block align-bottom truncate" style={{ maxWidth: "clamp(115px, 19vw, 300px)" }} title={t.question}>{i + 1}. {t.question}</span></summary>
                <div style={{ maxWidth: 285, overflowWrap: "anywhere" }}>{t.trace_id} · {t.question}
                  {t.answer && <p className="mt-1">{t.answer}</p>}</div></details></td>
              <td className="pt-2">{message}</td>
              <td className="pt-2">{seconds(t.duration_ms)}</td>
              <td className="pt-2">{t.llm_calls}</td>
              <td className="pt-2">{usage(t, t.prompt_tokens)}</td><td className="pt-2">{usage(t, t.completion_tokens)}</td>
              <td className="pt-2 font-semibold">{usage(t, t.total_tokens)}</td>
            </tr>
            {previous && <tr style={{ color: "var(--t2)" }}>
              <td className="text-left" colSpan={2}>Prior · {previous.trace_id}</td>
              <td>{seconds(previous.duration_ms)}</td><td>{previous.llm_calls}</td>
              <td>{usage(previous, previous.prompt_tokens)}</td><td>{usage(previous, previous.completion_tokens)}</td>
              <td>{usage(previous, previous.total_tokens)}</td>
            </tr>}
          </tbody>)}
        </table>
        <p className="aug-fs-xs mt-2" style={{ color: "var(--t2)" }}>
          Expand a question for its trace ID. Matches compare data only, using all tables when no results are cited. A dash means unverified usage or time.
        </p>
      </div>}
    </>}
    {busy && <Loading what="answers" />}
    {error && <p role="alert">{error}</p>}
  </section>;
}

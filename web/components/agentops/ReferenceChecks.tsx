"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { formatCount } from "@/lib/format";
import { getTraces, traceRunId, type TraceDetail, type TraceSummary } from "@/lib/api";
import { evidence } from "./answerEvidence";

type Reference = { baseline?: string; label: string; columns: string[]; rows: unknown[][] };
type Check = { previous?: TraceSummary; run: TraceSummary; label: string; outcome: string; matched: boolean; reference: Reference };

function same(actual: unknown, expected: unknown) {
  if (typeof expected !== "number") return expected === actual;
  if (typeof actual !== "number" && !(typeof actual === "string" && /^-?\d+(\.\d+)?$/.test(actual))) return false;
  return Number.isFinite(expected) && Math.abs(Number(actual) - expected) < 0.000001;
}

// Match whole labelled rows, once each. Omitted columns are never scored.
export function checkReference(tables: string[], ref: Reference) {
  const { columns, rows } = ref;
  if (!Array.isArray(columns) || !columns.length || !columns.every(k => typeof k === "string") ||
    new Set(columns).size !== columns.length || !Array.isArray(rows) || !rows.length ||
    !rows.every(r => Array.isArray(r) && r.length === columns.length &&
      r.every(v => v === null || ["string","number","boolean"].includes(typeof v)))) {
    throw new Error("Invalid reference columns or rows");
  }
  return tables.some(t => {
    const [names, encoded]: [string[], string[]] = JSON.parse(t);
    const ids = columns.map(c => names.indexOf(c));
    if (ids.includes(-1) || new Set(names).size !== names.length || rows.length !== encoded.length) return false;
    const remaining = encoded.map(r => JSON.parse(r) as unknown[]);
    return rows.every(row => {
      const pos = remaining.findIndex(r => row.every((value, i) => same(r[ids[i]], value)));
      if (pos < 0) return false;
      remaining.splice(pos, 1);
      return true;
    });
  });
}

export function ReferenceChecks({ run }: {run: TraceDetail}) {
  const [items, setItems] = useState<TraceSummary[]>([]);
  const [checks, setChecks] = useState<Check[]>([]);
  const [input, setInput] = useState("");
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const user = run.events.find(e => e.user_id)?.user_id;
  if (!run.question || !run.conn_id) return null;
  async function load() {
    setBusy(true);
    setError("");
    try {
      const {traces} = await getTraces({user_id:user || undefined,limit:100});
      const list = traces.filter(t => t.question && t.conn_id === run.conn_id &&
        (t.user_id || "") === (user || "") && (t.agent_id || "") === (run.agent_id || ""));
      if (!list.length) throw new Error("No recent questions in this scope.");
      setItems(list);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function verify() {
    setBusy(true);
    setError("");
    try {
      const refs: Record<string, Reference> = JSON.parse(input);
      const entries = Object.entries(refs);
      if (!entries.length || entries.length > 20 || entries.some(([id, ref]) => !items.some(t => t.trace_id === id)
        || !ref || typeof ref.label !== "string" || !ref.label.trim())) throw new Error("Use 1–20 listed trace IDs with a label, columns and rows.");
      for (const [,ref] of entries) checkReference([], ref);
      setChecks(await Promise.all(entries.map(async ([id, reference]) => {
        const t = items.find(r => r.trace_id === id)!;
        const previous = reference.baseline ? items.find(r => r.trace_id === reference.baseline &&
          r.question === t.question && r.started < t.started && r.ok) : undefined;
        if (reference.baseline && !previous) throw new Error("Choose an earlier completed run with the same question for the baseline.");
        let matched = false;
        let outcome = t.ok === false ? "Failed" : "Incomplete";
        if (t.ok) {
          try {
            const data = await evidence(traceRunId(t));
            matched = checkReference(data.tables, reference);
            outcome = matched ? reference.rows.length * reference.columns.length + " cells ✓" : "Differs";
          } catch (e) { outcome = (e as Error).message; }
        }
        return {run:t,label:reference.label,matched,outcome,reference,previous};
      })));
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  const fast = checks.filter(({run:t}) => t.ok && t.duration_ms != null && t.duration_ms < 10000).length;
  const usage = (t:TraceSummary, value?: number) => t.llm_calls && !t.calls_without_usage && value != null ? formatCount(value) : "—";
  const known = checks.every(({run:t}) => usage(t,t.total_tokens) !== "—");
  const prior = checks.flatMap(c => c.previous ? [c.previous] : []);
  const comparable = prior.length === checks.length && prior.every(t => usage(t,t.total_tokens) !== "—");
  const seconds = (t:TraceSummary) => t.duration_ms == null ? "—" : (t.duration_ms/1000).toFixed(2)+"s";
  return <section aria-label="Reference checks" className="my-2 aug-fs-sm">
    {!items.length ? <Button size="xs" variant="secondary" disabled={busy} onClick={load}>Check against reference data</Button> :
    <>
      <div className="flex items-center gap-2 flex-wrap">
        <strong>{checks.length ? `${checks.filter(c=>c.matched).length}/${checks.length} matched · ${fast}/${checks.length} under 10s` : "Check recent answers"}</strong>
        {!!checks.length && <Button size="xs" variant="ghost" onClick={()=>setChecks([])}>Edit checks</Button>}
        <Button size="xs" variant="ghost" onClick={()=>{setItems([]);setChecks([]);setError("");setInput("");}} disabled={busy}>Close</Button>
      </div>
      {!checks.length ? <>
        <div className="overflow-y-auto my-2 aug-fs-xs" style={{maxHeight:"24vh"}}>
          {items.map(t=><div key={t.trace_id} className="py-1"><strong>{t.trace_id}</strong> · {t.question}</div>)}
        </div>
        <p className="aug-fs-xs">Paste independent results as JSON by trace ID. Include all rows and the columns to compare. Optionally include “baseline” with an earlier trace ID for the same question. Checks stay in this tab.</p>
        <textarea className="w-full my-2 p-2 aug-fs-xs" style={{background:"var(--bg-0)",color:"var(--t1)"}} rows={3}
          aria-label="Reference rows" value={input} onChange={e=>setInput(e.target.value)}
          placeholder={JSON.stringify({[items[0].trace_id]:{label:"Sales",columns:["period","sales"],rows:[["Q1",100]]}})}/>
        <Button size="xs" variant="secondary" onClick={verify} disabled={busy || !input.trim()}>Check results</Button>
      </> : <>
        <div className="my-2 aug-fs-xs" style={{color:"var(--t2)"}}>Match checks the supplied result cells. Expand a question to see the reference.
          {known && <strong> · {comparable && <>{formatCount(prior.reduce((n,t)=>n+(t.total_tokens ?? 0),0))} → </>}{formatCount(checks.reduce((n,c)=>n+(c.run.total_tokens ?? 0),0))} total tokens</strong>}</div>
        <div className="overflow-x-auto">
        <table aria-label="Reference accuracy and usage" className="w-full text-right aug-fs-xs" style={{fontVariantNumeric:"tabular-nums",minWidth:430}}>
          <thead style={{color:"var(--t2)"}}><tr><th className="text-left">Question</th><th>Match</th><th>Time</th><th>Calls</th><th>Input</th><th>Output</th><th>Tokens</th></tr></thead>
          {checks.map(({run:t,label,outcome,reference,previous})=><tbody key={t.trace_id}><tr className="align-top">
            <td className="text-left py-2"><details><summary className="cursor-pointer">{label}</summary>
              <div className="my-1" style={{maxWidth:250,overflowWrap:"anywhere"}}>{t.trace_id} · {t.question}
              <p className="my-1">{t.answer}</p>{reference.columns.join(" · ")}
              {reference.rows.map((row,i)=><div key={i}>{row.join(" · ")}</div>)}</div></details></td>
            <td className="py-2">{outcome}</td><td className="py-2">{seconds(t)}</td>
            <td className="py-2">{t.llm_calls}</td><td className="py-2">{usage(t,t.prompt_tokens)}</td><td className="py-2">{usage(t,t.completion_tokens)}</td>
            <td className="py-2 font-semibold">{usage(t,t.total_tokens)}</td></tr>
            {previous && <tr style={{color:"var(--t2)"}}>
              <td className="text-left pb-1" colSpan={2} title={previous.answer}>Before · {previous.trace_id}</td>
              <td>{seconds(previous)}</td><td>{previous.llm_calls}</td>
              <td>{usage(previous,previous.prompt_tokens)}</td><td>{usage(previous,previous.completion_tokens)}</td>
              <td>{usage(previous,previous.total_tokens)}</td>
            </tr>}
          </tbody>)}
        </table></div>
      </>}
    </>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

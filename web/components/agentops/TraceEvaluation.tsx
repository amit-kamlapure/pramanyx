"use client";

import { Loading } from "@/components/ui/states";
import { createContext, useContext, useEffect, useRef, useState, type CSSProperties } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import type { components } from "@/lib/api.gen";
import type { TraceSummary } from "@/lib/api";
import { FormDialog } from "@/components/ui/dialog";
import { formatCount, formatTimestamp } from "@/lib/format";
import { getApiBase } from "@/lib/config";

type View = components["schemas"]["EvaluationView"];
type Baseline = components["schemas"]["Baseline"];
type Result = components["schemas"]["Comparison"];
type Settings = components["schemas"]["BaselineSettings"];
const row: CSSProperties = { display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 };
const muted = { color: "var(--t2)" };
const tones = { passed: "var(--grn4)", failed: "var(--red4)", unknown: "var(--amb4)" };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(getApiBase() + path, { ...init, cache: "no-store" });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `Evaluation unavailable (${res.status})`);
  }
  return res.json();
}

function Report({ result }: { result: Result }) {
  const cell: CSSProperties = { padding: "7px 10px 7px 0", verticalAlign: "top" };
  return (
    <div style={{ marginBlock: 12, overflowWrap: "anywhere" }}>
      <div style={row} role="status">
        <strong style={{ color: tones[result.status], textTransform: "capitalize" }}>{result.status}</strong>
        <strong>{result.name} v{result.version}</strong>
        <span className="aug-fs-xs" style={muted}>{formatTimestamp(result.created_at)}</span>
      </div>
      <table style={{ width: "100%", textAlign: "left", tableLayout: "fixed", marginTop: 10 }}>
        <thead style={muted}><tr>{["Check", "Expected", "Recorded", "Result"].map(h => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{result.checks.map(c => (
          <tr key={c.label} style={{ borderBottom: "1px solid var(--b1)" }}>
            <td style={cell}>{c.label}</td>
            {[c.expected, c.actual].map((value, i) => (
              <td key={i} style={cell}>{value.replaceAll(".", ".\u200b").replaceAll("_", "_\u200b")}</td>
            ))}
            <td style={{ ...cell, color: tones[c.status] }}>{c.status}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

export const EvaluationPage = createContext<{ rows: TraceSummary[]; select: (id: string) => void } | null>(null);

type RunResult = { status: Result["status"] | "unavailable"; reason: string };

function BatchReview({ base, rows, onClose }: {
  base: Baseline; rows: TraceSummary[]; onClose: (id?: string) => void;
}) {
  // Freeze membership at review time. Never run against a new page after a filter changes.
  const [page] = useState(() => rows.filter(t => t.trace_id !== base.source.trace_id));
  const [picked, setPicked] = useState(() => new Set(page.map(t => t.trace_id)));
  const [results, setResults] = useState<Map<string, RunResult>>(new Map());
  const [running, setRunning] = useState(false);
  const stop = useRef(false);
  useEffect(() => () => { stop.current = true; }, []);
  const complete = results.size === picked.size && results.size > 0;

  async function run() {
    if (running || complete) return;
    stop.current = false;
    setRunning(true);
    for (const id of picked) {
      if (stop.current) break;
      if (results.has(id)) continue;
      let outcome: RunResult;
      try {
        const report = await request<Result>("/traces/" + encodeURIComponent(id) + "/evaluations/" +
          encodeURIComponent(base.id), { method: "POST" });
        const issue = report.checks.find(c => c.status === report.status && c.status !== "passed");
        outcome = { status: report.status, reason: issue ? `${issue.label} · ${issue.actual} (expected ${issue.expected})` : "" };
      } catch (e) {
        outcome = { status: "unavailable", reason: e instanceof Error ? e.message : "Unavailable" };
      }
      setResults(prev => new Map(prev).set(id, outcome));
    }
    setRunning(false);
  }

  return (
    <FormDialog open busy={running} title={`Compare with ${base.settings.name} v${base.version}`}
      onOpenChange={open => { if (!open) onClose(); }}>
      <div className="aug-fs-sm" style={{ display: "grid", gap: 12 }}>
        <p style={muted}>Selected traces on this page, excluding the baseline.</p>
        <strong role="status">{!complete ? "Release review pending" :
          [...results.values()].some(r=>r.status!=="passed") ? "Hold release · resolve failed or missing checks" :
          !base.settings.expected_number && !base.settings.match_values ? "Hold release · add an answer check" :
          "Selected regression checks passed"}</strong>
        <div role="status" style={row}>
          {results.size ? <>
            <strong>{results.size} of {picked.size} checked</strong>
            {(["passed", "failed", "unknown", "unavailable"] as const).map(status => {
              const count = Array.from(results.values()).filter(r => r.status === status).length;
              return count ? <span key={status} style={{ color: status === "unavailable" ? "var(--amb4)" : tones[status] }}>
                {count} {status}
              </span> : null;
            })}
          </> : <strong>{picked.size} selected</strong>}
          <div style={{ marginLeft: "auto" }}>
            {running ? <Button size="xs" variant="outline" onClick={() => { stop.current = true; }}>Stop after current trace</Button>
              : complete ? <Button size="xs" variant="outline" onClick={() => onClose()}>Done</Button>
              : <Button size="sm" disabled={!picked.size} onClick={run}>{results.size ? "Resume" : "Evaluate selected"}</Button>}
          </div>
        </div>
        <div style={{ maxHeight: "50vh", overflowY: "auto" }}>
          {page.map(t => {
            const outcome = results.get(t.trace_id);
            return (
              <div key={t.trace_id} style={{ ...row, paddingBlock: 10, borderTop: "1px solid var(--b1)" }}>
                <label style={{ ...row, flex: "1 1 230px", minWidth: 0 }}>
                  <input type="checkbox" disabled={running || !!results.size} checked={picked.has(t.trace_id)}
                    onChange={e => {
                      const next = new Set(picked);
                      if (e.target.checked) next.add(t.trace_id);
                      else next.delete(t.trace_id);
                      setPicked(next);
                    }} />
                  <div style={{ flex: 1, overflowWrap: "anywhere" }}>
                    {t.question || t.trace_id}
                    <div style={muted} className="aug-fs-xs">{formatTimestamp(t.started)} · {t.trace_id.slice(0, 10)}</div>
                  </div>
                </label>
                {outcome && <>
                  <span style={{ color: outcome.status === "unavailable" ? "var(--amb4)" : tones[outcome.status] }}>{outcome.status}</span>
                  {outcome.status !== "unavailable" && <Button size="xs" variant="outline" disabled={running}
                    onClick={() => onClose(t.trace_id)}>Open result</Button>}
                  {outcome.reason && <div style={{ flexBasis: "100%", overflowWrap: "anywhere" }}>{outcome.reason}</div>}
                </>}
              </div>
            );
          })}
        </div>
      </div>
    </FormDialog>
  );
}

export function TraceEvaluation({ traceId, selected, onSelect }: {
  traceId: string; selected: string; onSelect: (id: string) => void;
}) {
  const page = useContext(EvaluationPage);
  const [batch, setBatch] = useState(false);
  const root = "/traces/" + encodeURIComponent(traceId);
  const [view, setView] = useState<View>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [draft, setDraft] = useState<Settings>();
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let active = true;
    setError("");
    request<View>(root + "/evaluations").then(data => {
      if (active) setView(data);
    }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [root, refresh]);

  const base = view?.baselines.find(b => b.id === selected) ?? view?.baselines[0];
  const latest = view?.baselines.find(b => b.settings.name.toLowerCase() === base?.settings.name.toLowerCase());
  const source = view?.current;
  const eligible = source?.outcome === "passed" && !source.errors && !source.incomplete && !source.null_projections;
  const result = view?.history.find(r => r.baseline_id === base?.id);
  const others = view?.history.filter(r => r.id !== result?.id) ?? [];
  function edit(parent?: Baseline) {
    setError("");
    setNotice("");
    setDraft(parent ? { ...parent.settings, previous_id: parent.id } : {
      name: "", match_tools: true, match_sql_rows: false, match_values: false,
    });
  }
  async function submit() {
    if (busy || !view) return;
    setError("");
    setNotice("");
    setBusy(true);
    try {
      if (draft) {
        const created = await request<Baseline>(root + "/baselines", {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft),
        });
        setView({ ...view, baselines: [created, ...view.baselines] });
        onSelect(created.id);
        setDraft(undefined);
        setNotice(`Saved v${created.version}. Select another trace to compare.`);
      } else if (base) {
        const report = await request<Result>(root + "/evaluations/" + encodeURIComponent(base.id), { method: "POST" });
        setView({ ...view, history: [report, ...view.history].slice(0, 20) });
        onSelect(base.id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not evaluate this trace.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="Trace evaluation" className="aug-fs-sm" style={{ padding: "0 16px 16px", overflowY: "auto" }}>
      <p style={{ ...muted, marginBottom: 12 }}>Compare recorded runs without rerunning tools.</p>
      {source && !!source.sql_calls && (
        <div role="status" style={{ marginBottom: 14, borderLeft: "3px solid " +
          (source.null_projections ? tones.failed : source.null_projections == null ? tones.unknown : tones.passed),
          paddingLeft: 10 }}>
          <strong>{source.sql_calls === 1 ? "1 SQL query" : `${source.sql_calls} SQL queries`}
            {source.sql_rows != null && ` · ${formatCount(source.sql_rows)} rows`}</strong>
          <div>{source.null_projections
            ? "SQL supplied a constant NULL. Review the query before trusting a missing value."
            : source.null_projections == null ? "Could not check every recorded query for constant NULLs."
            : "No constant NULL fields detected."}</div>
        </div>
      )}
      {error && <div role="alert" style={{ ...row, color: "var(--red4)" }}>{error}
        <Button size="xs" variant="ghost" onClick={() => { setDraft(undefined); setRefresh(n => n + 1); }}>Refresh</Button>
      </div>}
      {!view && !error && <Loading inline what="baselines" />}
      {notice && <p role="status" style={{ color: "var(--grn4)" }}>{notice}</p>}
      {view && source && <>
        {draft ? (
          <form onSubmit={e => { e.preventDefault(); void submit(); }}>
            <fieldset disabled={busy} style={{ display: "grid", gap: 12, minWidth: 0 }}>
              <label>Baseline name
                <Input required autoFocus maxLength={80} readOnly={!!draft.previous_id} value={draft.name}
                  onChange={e => setDraft({ ...draft, name: e.target.value })} />
              </label>
              <label style={row}>
                <input type="checkbox" checked={draft.match_tools} onChange={e => setDraft({ ...draft, match_tools: e.target.checked })} />
                Require the same tools in order
              </label>
              {view.values_available && <label>Reviewed numeric answer (one cell)
                <Input inputMode="decimal" placeholder="Optional reference value" value={draft.expected_number??""}
                  onChange={e=>setDraft({...draft,expected_number:e.target.value||null})}/>
              </label>}
              <label>Estimated model cost cap (USD)
                <Input type="number" min="0" max="100000" step="any" placeholder="No cap" value={draft.max_cost_usd??""}
                  onChange={e=>setDraft({...draft,max_cost_usd:e.target.value===""?null:Number(e.target.value)})}/>
              </label>
              {(view.values_available || draft.match_values) && (
                <label>
                  <span style={row}>
                    <input type="checkbox" checked={!!draft.match_values} onChange={e => setDraft({ ...draft, match_values: e.target.checked })} />
                    Match saved values exactly
                  </span>
                  <span className="aug-fs-xs" style={muted}>Same connection and column order. Ignores row order and column names. Requires both saved answers.</span>
                </label>
              )}
              {(source.sql_rows != null || draft.match_sql_rows) && (
                <label style={row}>
                  <input type="checkbox" checked={!!draft.match_sql_rows} onChange={e => setDraft({ ...draft, match_sql_rows: e.target.checked })} />
                  {source.sql_rows != null ? `Require exactly ${source.sql_rows} rows from one query` : "Require a single query with a recorded row count"}
                </label>
              )}
              <div style={row}>
                {(["max_ms", "max_tokens"] as const).map(key => (
                  <label key={key} style={{ flex: "1 1 140px" }}>
                    {key === "max_ms" ? "Max duration (ms)" : "Max model tokens"}
                    <Input type="number" min={key === "max_ms" ? 1 : 0} step={1} value={draft[key] ?? ""} placeholder="No limit"
                      onChange={e => setDraft({ ...draft, [key]: e.target.value === "" ? null : Number(e.target.value) })} />
                  </label>
                ))}
              </div>
              <div style={row}>
                <Button type="submit" size="sm" disabled={busy || !draft.name.trim()}>
                  {draft.previous_id ? "Save new version" : "Save baseline"}
                </Button>
                <Button type="button" size="sm" variant="ghost" onClick={() => { setDraft(undefined); setError(""); }}>Cancel</Button>
              </div>
            </fieldset>
          </form>
        ) : <>
          {base && <>
            <div style={row}>
              <SelectField aria-label="Evaluation baseline" value={base.id} style={{ flex: 1, minWidth: 130 }} disabled={busy}
                onChange={e => { onSelect(e.target.value); setNotice(""); setError(""); }}>
                {view.baselines.map(b => <option key={b.id} value={b.id}>{b.settings.name} · v{b.version}</option>)}
              </SelectField>
              <Button size="sm" disabled={busy} onClick={submit}>{base.source.trace_id === traceId ? "Check baseline" : "Compare trace"}</Button>
            </div>
            <div className="aug-fs-xs" style={{ ...muted, marginBlock: 8, overflowWrap: "anywhere" }}>
              {base.source.trace_id === traceId ? "This trace" : `Source ${base.source.trace_id.slice(0, 10)}`}
              {" · "}{base.settings.match_tools ? base.source.tools.join(" → ") || "No tool calls" : "Any tool order"}
              {base.settings.max_ms != null && ` · ≤ ${base.settings.max_ms} ms`}
              {base.settings.max_tokens != null && ` · ≤ ${base.settings.max_tokens} tokens`}
              {base.settings.match_sql_rows && ` · ${base.source.sql_rows} rows`}
              {base.settings.expected_number ? " · Reviewed number" : base.settings.match_values ? " · Exact values" : " · Values unchecked"}
            </div>
          </>}
          {eligible ? <div style={row}>
            <Button size="xs" variant={base ? "outline" : "default"} disabled={busy} onClick={() => edit()}>New baseline</Button>
            {base && latest?.id === base.id && <Button size="xs" disabled={busy} variant="ghost" onClick={() => edit(base)}>New version from this trace</Button>}
          </div> : <p style={muted}>{source.null_projections
            ? "A trace with a NULL placeholder cannot be a baseline."
            : "Only a successful run with complete tool records can be a baseline."}</p>}
          {base && page && page.rows.some(t => t.trace_id !== base.source.trace_id) && (
            <Button size="xs" variant="ghost" disabled={busy} style={{ marginTop: 8 }}
              onClick={() => { onSelect(base.id); setBatch(true); }}>Compare multiple traces…</Button>
          )}
          {batch && base && page && <BatchReview rows={page.rows} base={base} onClose={id => {
            setBatch(false);
            setNotice("");
            if (id && id !== traceId) page.select(id);
            else setRefresh(n => n + 1);
          }} />}
          {result && <Report result={result} />}
          {others.length > 0 && <details>
            <summary style={{ cursor: "pointer" }}>Other recent comparisons ({others.length})</summary>
            {others.map(r => <Report key={r.id} result={r} />)}
          </details>}
        </>}
      </>}
    </section>
  );
}

"use client";

import { useRef, useState } from "react";

import { Chip, MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { getApiBase } from "@/lib/config";

import { f2, pct } from "./shared";

type Kind = "forecast" | "prompts";
interface Trial {
  method: string; pid: number; quality: number; cost?: number; precision?: number; ms: number; units: number;
  denied: string[]; misses?: string[]; regressions?: string[];
}
export interface Study {
  id: string; revision: string; terms: { source: string; target: string; kind: Kind; budget: number };
  results: Trial[]; choice: string; cases: number; spent: number; stopped: string[]; skipped: boolean; reasons: string[];
}

export async function requestStudy<T>(path: string, body?: object): Promise<T> {
  const response = await fetch(getApiBase() + "/ai-factory/studies" + path, body
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
    : { cache: "no-store" });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    throw new Error(typeof detail === "string" ? detail : "Review the required fields, numbers and CSV size.");
  }
  return response.json();
}

const names: Record<string, string> = {
  current: "Current rule", signal: "Signal rule", centroid: "Nearest centroid", logistic: "Logistic regression",
  rule: "Keyword rule", original: "Original prompt", revision: "Revised prompt", none: "No candidate",
};
const grid = { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,185px),1fr))", gap: 12 };
const methods = ["centroid", "logistic", "signal"];
const header = "id,entity,linked,segment,split,predict,known,label_at,label,current,signal";

export function StudyForm({ kind, question = "", onSaved }: { kind: Kind; question?: string; onSaved?: () => void }) {
  const [csv, setCsv] = useState("");
  const [approved, setApproved] = useState(false);
  const [selected, setSelected] = useState(methods);
  const [result, setResult] = useState<Study>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const forecast = kind === "forecast";
  const horizon = Number(question.match(/(\d+)\s*[- ]?days?\b/i)?.[1]) || 60;
  function invalidate() {
    setApproved(false); setResult(undefined); setError("");
  }
  async function submit(data: FormData) {
    setBusy(true); setError(""); setResult(undefined);
    const values = Object.fromEntries(data.entries());
    const fields = forecast ? ["horizon", "capacity", "false_cost", "max_cost"] : [];
    const limits = Object.fromEntries([...fields, "budget", "min_gain", "max_ms"].map(k => [k, Number(data.get(k))]));
    try {
      const reply = await requestStudy<Study>("", { ...values, ...limits, kind, approved, csv_text: csv,
        ...(forecast ? { methods: selected } : {}) });
      setResult(reply); setApproved(false); onSaved?.();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }
  function limit(name: string, label: string, value: number, max: number, min = 0, step = "any") {
    return <label>{label}<Input type="number" name={name} defaultValue={value} min={min} max={max} step={step} required /></label>;
  }
  return <div className="aug-fs-sm" style={{ display: "grid", gap: 14, minWidth: 0 }}>
    <form onSubmit={e => { e.preventDefault(); void submit(new FormData(e.currentTarget)); }}
      onChange={e => { if (!(e.target instanceof HTMLInputElement && e.target.type === "checkbox")) invalidate(); }}>
      <fieldset disabled={busy} style={{ border: 0, margin: 0, padding: 0, display: "grid", gap: 12, minWidth: 0 }}>
        {forecast && <label>Forecast question<Input name="question" defaultValue={question} maxLength={600} minLength={3}
          placeholder="Which customers are likely to leave in the next 60 days?" required /></label>}
        <div style={grid}>
          <label>Approved source and revision<Input name="source" maxLength={160} required placeholder="Orders snapshot and date" /></label>
          <label>Positive outcome<Input name="target" maxLength={240} minLength={3} required
            placeholder={forecast ? "No repeat order within the forecast window" : "Route for review"} /></label>
        </div>
        {forecast ? <>
          <div style={grid}>
            {limit("horizon", "Outcome window (days)", horizon, 3650, 1, "1")}
            <label>Evidence through<Input type="date" required name="as_of" defaultValue={new Date().toISOString().slice(0, 10)} /></label>
            {limit("capacity", "Reviews per week", 2, 5000, 1, "1")}
            {limit("false_cost", "Cost per false alarm", 10, 1e9)}
            {limit("max_cost", "False alarm budget", 100, 1e12)}
          </div>
          <p style={MUTED}>Use the Reliability CSV with approved point-in-time inputs up to seven days old. The current rule ranks current highest first. Only training and validation are used for fitting and selection. Without matching mature labels, we record why training was skipped.</p>
          <div style={ROW}>Parallel trials after the current rule
            {methods.map(method => <label key={method}><Checkbox checked={selected.includes(method)} onChange={e => {
              invalidate(); setSelected(e.target.checked ? [...selected, method] : selected.filter(v => v !== method));
            }} /> {names[method]}</label>)}
          </div>
        </> : <>
          <p style={MUTED}>Classify validation text locally. The approved rule checks for any listed word. Each prompt gives examples to two unigram language models, one per label. The more likely label wins, with ties going to 0. A newly missed case vetoes a prompt revision.</p>
          <label>Approved rule keywords<Input name="rule" required maxLength={300} placeholder="delayed overdue" /></label>
          <div style={grid}>
            <label>Original prompt<Textarea name="original" required maxLength={4000} rows={3} placeholder={"1|late shipment\n0|on time"} /></label>
            <label>Revised prompt<Textarea name="revision" required maxLength={4000} rows={3} placeholder={"1|delayed delivery\n0|arrived early"} /></label>
          </div>
          <p style={MUTED}>Enter one example per line, starting with 0| or 1|. Supply separate validation cases with both labels.</p>
        </>}
        <div style={{ ...ROW, justifyContent: "space-between" }}>
          <code style={{ overflowWrap: "anywhere" }}>{forecast ? header : "id,text,label"}</code>
          <input type="file" ref={file} accept=".csv,text/csv" hidden aria-label="Study data file" onChange={async e => {
            const chosen = e.target.files?.[0]; e.target.value = "";
            if (!chosen) return;
            setBusy(true); setCsv(""); invalidate();
            try {
              if (chosen.size > (forecast ? 500000 : 100000)) throw new Error("File exceeds the study size limit.");
              setCsv(await chosen.text());
            } catch (err) { setError(String(err)); }
            finally { setBusy(false); }
          }} />
          <Button type="button" size="sm" variant="secondary" onClick={() => file.current?.click()}>Choose study CSV</Button>
        </div>
        <Textarea aria-label="Study CSV" required={!forecast} value={csv} rows={3} onChange={e => setCsv(e.target.value)}
          placeholder={forecast ? "Paste a cohort or leave blank to record a data gap." : "Paste validation cases."} />
        <div style={grid}>
          {limit("budget", "Shared credit limit", forecast ? 40 : 500, 10000000, 1, "1")}
          {limit("min_gain", "Minimum gain (0–1)", 0.05, 1)}
          {limit("max_ms", "Batch limit (ms)", 500, 60000, 0.000001)}
        </div>
        <p style={MUTED}>{forecast ? "One local credit per validation prediction. Compare recall at weekly capacity." :
          "One local credit per input word, including the rule or prompt on every case. Compare accuracy."} Whole trials are reserved in order before parallel execution. Credits measure local work, with no provider charges.</p>
        <div style={ROW}>
          <label><Checkbox checked={approved} onChange={e => setApproved(e.target.checked)} /> I approve the baseline, target, inputs and limits for this private study.</label>
          <Button size="sm" type="submit" disabled={!approved || busy || (forecast && !selected.length)}>
            {busy ? "Working…" : forecast ? "Assess forecast" : "Compare prompts"}
          </Button>
        </div>
      </fieldset>
    </form>
    {error && <Callout tone="red"><span role="alert">{error}</span></Callout>}
    {result && <StudyResult study={result} />}
  </div>;
}

export function StudyResult({ study }: { study: Study }) {
  const forecast = study.terms.kind === "forecast";
  return <section aria-label="Study decision" style={{ display: "grid", gap: 10, overflowWrap: "anywhere", minWidth: 0 }}>
    <Callout tone={study.skipped || study.stopped.length ? "amber" : "blue"}><div role="status">
      <b>{study.skipped ? "Training skipped" : names[study.choice]} · Revision {study.revision.slice(0, 12)}</b>
      <div>{study.terms.source} · {study.terms.target}</div>
      {study.reasons.map((reason, i) => <div key={i}>{reason}</div>)}
    </div></Callout>
    {!study.skipped && <>
      <div style={ROW}>
        <Chip>{study.cases} validation cases</Chip><b>{study.spent} of {study.terms.budget} credits reserved</b>
        {!!study.stopped.length && <span>Stopped before {study.stopped.map(m => names[m]).join(", ")}</span>}
      </div>
      {!!study.results.length && <>
        <Table><caption className="sr-only">Validation trials</caption><TableHeader><TableRow>
          {["Method", forecast ? "Recall" : "Accuracy", forecast ? "Precision" : "Missed cases", forecast ? "False alarm cost" : "Regressions", "Credits", "Batch ms", "Worker PID"].map(v => <TableHead key={v}>{v}</TableHead>)}
        </TableRow></TableHeader><TableBody>
          {study.results.map(r => <TableRow key={r.pid + r.method}>
            <TableCell>{names[r.method]}</TableCell><TableCell>{pct(r.quality)}</TableCell>
            <TableCell>{forecast ? pct(r.precision) : r.misses?.join(", ") || "None"}</TableCell>
            <TableCell>{forecast ? f2(r.cost) : r.regressions?.join(", ") || "—"}</TableCell>
            <TableCell>{r.units}</TableCell><TableCell>{r.ms}</TableCell><TableCell>{r.pid}</TableCell>
          </TableRow>)}
        </TableBody></Table>
        <p style={MUTED}>Workers receive no validation answers, final test or approval authority. Only predictions and measurements can return. No deployment or customer contact.</p>
        <details><summary>Worker access checks</summary>{study.results.map(r => <div key={r.pid + r.method}>PID {r.pid} · denied {r.denied.join(" and ")} · no final test · no approval</div>)}</details>
      </>}
    </>}
    <details><summary>Study receipt and model parameters</summary>
      <pre style={{ whiteSpace: "pre-wrap", maxHeight: 320, overflow: "auto" }}>{JSON.stringify(study, null, 2)}</pre>
    </details>
  </section>;
}

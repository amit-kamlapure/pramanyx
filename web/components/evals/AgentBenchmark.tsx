"use client";

import { useEffect, useRef, useState } from "react";
import { Card, Chip, MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { fastApiError, type Connection } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { getActiveWorkspace, WORKSPACE_EVENT } from "@/lib/workspace";
import { AUTH_EXPIRED_EVENT } from "@/lib/auth";
import { countNoun, formatCount, formatDateTime, pct } from "@/lib/format";
import { ProductionEvals } from "./ProductionEvals";

type Question = { id: string; source: string; forms: Record<string, string>; schema: string };
type Catalog = { agents: { id: string; name: string; revision: string }[]; cases: Question[]; limit: number };
type Evidence = { fingerprint?: string; sql: string; count?: number; columns?: string[]; sample?: (string | null)[][] };
type Answer = {
  event: "answer"; case: string; form: string; question: string; iteration: number;
  status: "pass" | "fail" | "error" | "unscored"; reason: string; actual?: Evidence;
  trace?: string; guards?: string[]; duration_ms?: number; generation_ms?: number; changed?: boolean;
  tokens?: { calls: number; input_tokens: number; output_tokens: number };
};
type Start = { connection: string; agent_id: string; scorer: string; event: "start"; id: string; at: string; agent: string; iterations: number; revision: string; total: number; cases: Question[] };
type Summary = { unsaved?: boolean; event: "complete"; scored: number; pass_rate: number | null; stable: number; repeated: number };
type Message = Start | Answer | { event: "withheld" } | { event: "reference"; case: string; evidence: Evidence } | Summary;
type Report = { run: Start; references: Record<string, Evidence>; answers: Answer[]; summary?: Summary; complete: boolean };
const names: Record<string, string> = {
  original: "Original", show: "Show me", lowercase: "Lowercase", courtesy_suffix: "Add thanks", question_mark: "Add question mark",
  trailing_punctuation: "Drop punctuation", whitespace: "Extra spaces", custom: "Alternate",
};
const labels = { pass: "Pass", fail: "Fail", error: "Error", unscored: "Unscored" };
const endpoint = (conn: string) => `${getApiBase()}/evals/benchmark/${encodeURIComponent(conn)}`;
async function checked(res: Response) {
  if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), `Benchmark unavailable (${res.status})`));
  return res;
}

async function readRun(response: Response, update: (report: Report) => void) {
  const reader = response.body?.pipeThrough(new TextDecoderStream()).getReader();
  if (!reader) throw new Error("No benchmark response");
  let buffer = "";
  let report: Report | undefined;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    const lines = (buffer + value).split("\n");
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      if (!line.trim()) continue;
      const msg: Message = JSON.parse(line);
      if (msg.event === "withheld") throw new Error("Data access rules withheld this evidence. The run stopped without saving.");
      if (msg.event === "start") report = { run: msg, references: {}, answers: [], complete: false };
      else if (report && msg.event === "reference") report = { ...report, references: { ...report.references, [msg.case]: msg.evidence } };
      else if (report && msg.event === "answer") report = { ...report, answers: [...report.answers, msg] };
      else if (report && msg.event === "complete") report = { ...report, summary: msg, complete: report.answers.length === report.run.total };
      if (report) update(report);
    }
  }
  if (!report?.complete) throw new Error("The stream ended early. Only received answers are shown.");
}

type BenchmarkProps = { connections: Connection[]; connId?: string; workspaceId: string };

export function AgentBenchmark(props: BenchmarkProps) {
  // Never render the previous workspace's data while the transport changes scope.
  const [workspace, setWorkspace] = useState(getActiveWorkspace);
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const sync = () => setWorkspace(getActiveWorkspace());
    const expire = () => setExpired(true);
    const accountChanged = (event: StorageEvent) => {
      if (!event.key || event.key === "pramanyx_signed_in") expire();
    };
    sync();
    window.addEventListener(WORKSPACE_EVENT, sync);
    window.addEventListener(AUTH_EXPIRED_EVENT, expire);
    window.addEventListener("storage", accountChanged);
    return () => {
      window.removeEventListener(WORKSPACE_EVENT, sync);
      window.removeEventListener(AUTH_EXPIRED_EVENT, expire);
      window.removeEventListener("storage", accountChanged);
    };
  }, []);
  if (expired || workspace !== props.workspaceId) return null;
  return <>
    <ProductionEvals connections={props.connections} connId={props.connId} />
    <BenchmarkPanel {...props} />
  </>;
}

function BenchmarkPanel({ connections, connId }: BenchmarkProps) {
  const [connection, setConnection] = useState(connections.find(c => c.id === connId)?.id ?? connections[0]?.id ?? "");
  const [agent, setAgent] = useState("");
  const [data, setData] = useState<Catalog>();
  const [tick, setTick] = useState(0);
  const [selected, setSelected] = useState("");
  const [variants, setVariants] = useState(["lowercase"]);
  const [custom, setCustom] = useState("");
  const [iterations, setIterations] = useState(1);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<Report>();
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => {
    if (!connection) return;
    let live = true;
    setData(undefined);
    setError("");
    setSelected("");
    setCustom("");
    fetch(`${endpoint(connection)}?agent_id=${encodeURIComponent(agent)}`).then(checked).then(r => r.json())
      .then((d: Catalog) => { if (live) { setData(d); setSelected(d.cases[0]?.id ?? ""); } })
      .catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [agent, connection, tick]);

  const cases = data?.cases.filter(q => selected === "all" || q.id === selected) ?? [];
  const forms = [...new Set(cases.flatMap(q => Object.keys(q.forms)))].filter(k => k !== "original");
  const extra = custom.trim();
  const duplicate = cases.some(q => Object.entries(q.forms).some(([key, value]) =>
    (key === "original" || variants.includes(key)) && value === extra));
  const count = (cases.reduce((n, q) => n + 1 + variants.filter(k => q.forms[k]).length, 0) + (extra ? 1 : 0)) * iterations;
  const limit = data?.limit ?? 0;

  async function run() {
    if (!data || busy) return;
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setError("");
    setReport(undefined);
    try {
      const response = await checked(await fetch(endpoint(connection), {
        method: "POST", signal: abort.signal, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ agent_id: agent, revision: data.agents.find(a => a.id === agent)?.revision ?? "",
          cases: cases.map(q => q.id), variants, iterations, custom: extra }),
      }));
      await readRun(response, setReport);
    } catch (e) {
      setError(abort.signal.aborted ? "Stopped. An answer already in progress may finish." : e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }

  return <Card label="Agent benchmark" right={<Button size="xs" variant="ghost" disabled={busy}
    onClick={() => setTick(t => t + 1)}>Refresh questions</Button>}>
    <div className="aug-fs-sm" style={{ display: "grid", gap: 12, gridTemplateColumns: "minmax(0, 1fr)" }}>
      <span style={MUTED}>Run the production SQL agent against a live reference. Each answer can spend model tokens. Release checks stay unchanged.</span>
      <div style={ROW}>
        <SelectField aria-label="Benchmark connection" value={connection} disabled={busy}
          onChange={e => { setConnection(e.target.value); setAgent(""); setReport(undefined); }}>
          {connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </SelectField>
        {data && <SelectField aria-label="Benchmark agent" value={agent} disabled={busy}
          onChange={e => { setAgent(e.target.value); setReport(undefined); }}>
          <option value="">Quick answer</option>
          {data.agents.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
        </SelectField>}
        {data && data.cases.length > 0 && <SelectField aria-label="Benchmark question" value={selected} disabled={busy}
          style={{ maxWidth: "100%" }} onChange={e => { setSelected(e.target.value); setCustom(""); }}>
          {data.cases.length > 1 && <option value="all">All {data.cases.length} questions</option>}
          {data.cases.map(q => <option key={q.id} value={q.id}>{q.source} · {q.forms.original}</option>)}
        </SelectField>}
      </div>
      {!data && !error && <span>{connection ? "Reading questions…" : "Choose a connection."}</span>}
      {data && !data.cases.length && <span>Choose an agent with certified questions or add a suite case with a question and SQL.</span>}
      {cases.length > 0 && <>
        <div style={{ ...ROW, gap: 16 }}>
          <strong>Original</strong>
          {forms.map(k => <label key={k} style={ROW}><Checkbox checked={variants.includes(k)} disabled={busy}
            onChange={e => setVariants(v => e.target.checked ? [...v, k] : v.filter(x => x !== k))} />{names[k]}</label>)}
        </div>
        {cases.length === 1 && <Input aria-label="Alternate question" value={custom} maxLength={500} disabled={busy}
          onChange={e => setCustom(e.target.value)} placeholder="Optional · ask the same question in your own words" />}
        <div style={ROW}>
          <SelectField aria-label="Repetitions" value={iterations} disabled={busy} onChange={e => setIterations(Number(e.target.value))}>
            {[1, 2, 3].map(n => <option key={n} value={n}>{n}× each wording</option>)}
          </SelectField>
          <Button size="xs" onClick={run} disabled={busy || count > limit || duplicate}>Run benchmark</Button>
          {busy && <Button size="xs" variant="outline" onClick={() => controller.current?.abort()}>Stop</Button>}
          <span style={MUTED}>{formatCount(count)} {count === 1 ? "answer" : "answers"} · {limit} maximum</span>
          {duplicate && <span role="alert">Enter a different wording.</span>}
          {count > limit && <span role="alert">Select fewer questions or repetitions.</span>}
          <details><summary style={{ cursor: "pointer" }}>Preview questions</summary>
            {cases.flatMap(q => Object.entries(q.forms).filter(([k]) => k === "original" || variants.includes(k))
              .map(([k, v]) => <div key={q.id + k} style={{ whiteSpace: "pre-wrap" }}>{names[k]} · {v}</div>))}
            {extra && <div>Alternate · {extra}</div>}
          </details>
        </div>
      </>}
      {error && <div role="alert" style={{ color: "var(--red4)" }}>{error}</div>}
      {busy && !report && <span role="status">Starting benchmark…</span>}
      {report?.summary?.unsaved && <span role="alert">Report could not be saved. This result is available only until you leave.</span>}
      <History key={report?.run.id ?? "saved"} live={report} busy={busy} />
    </div>
  </Card>;
}

function Results({ report }: { report: Report }) {
  const { run, answers, references, complete, summary } = report;
  const [issues, setIssues] = useState(false);
  const passed = answers.filter(a => a.status === "pass").length;
  const compared = answers.filter(a => a.changed !== undefined);
  const [downloadError, setDownloadError] = useState("");
  async function download() {
    setDownloadError("");
    try {
      const res = await checked(await fetch(reportUrl(run.connection, run.id) + "/export", { cache: "no-store" }));
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await res.blob());
      a.download = `benchmark-${run.id}.json`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    } catch (e) {
      setDownloadError(e instanceof Error ? e.message : "Download unavailable");
    }
  }
  return <section aria-label="Benchmark results" style={{ display: "grid", gap: 8, minWidth: 0 }}>
    <div style={ROW}>
      <strong role="status">{complete ? "Complete" : "Partial"} · {answers.length} of {countNoun(run.total, "answer")}</strong>
      {summary && <strong title="Errors count against the pass rate. Unscored references are excluded.">
        {summary.pass_rate == null ? "No score" : `${pct(summary.pass_rate, 1)} pass rate`}</strong>}
      <Chip tone="up">{passed} passed</Chip>
      <Chip tone="down">{answers.filter(a => a.status === "fail").length} failed</Chip>
      <Chip tone="amber">{countNoun(answers.filter(a => a.status === "error").length, "error")}</Chip>
      <Chip>{answers.filter(a => a.status === "unscored").length} unscored</Chip>
      <span>{compared.length ? `${compared.filter(a => a.changed).length} of ${compared.length} changed from original` : "No comparable variants yet"}</span>
      {complete && !summary?.unsaved && <Button size="xs" variant="outline" onClick={download}>Download evidence</Button>}
      {downloadError && <span role="alert">{downloadError}</span>}
    </div>
    {summary && run.iterations > 1 && <div>{summary.stable} of {countNoun(summary.repeated, "comparable wording")} returned the same rows every time · {run.total / run.iterations - summary.repeated} could not be compared</div>}
    <div style={{ ...MUTED, overflowWrap: "anywhere" }}>{run.agent} {run.revision && `· revision ${run.revision}`} · {run.at} · {run.id}</div>
    <span style={MUTED}>Rows can be in any order. Numbers round to two decimals, fractions to four. Errors count against the score.</span>
    <label style={ROW}><Checkbox checked={issues} onChange={e => setIssues(e.target.checked)} />Only issues</label>
    {issues && answers.length > 0 && answers.every(a => a.status === "pass" && !a.changed) && <span>No issues in the answers received.</span>}
    {answers.filter(a => !issues || a.status !== "pass" || a.changed).map(a =>
      <details key={`${a.case}-${a.iteration}-${a.form}`} style={{ borderTop: "1px solid var(--divide)", paddingTop: 8 }}>
        <summary style={{ cursor: "pointer", overflowWrap: "anywhere" }}>
          <Chip tone={a.status === "pass" ? "up" : a.status === "fail" ? "down" : "amber"}>{labels[a.status]}</Chip>
          {" "}{names[a.form]} · #{a.iteration} · <strong style={{ whiteSpace: "pre-wrap" }}>{a.question}</strong>
          {a.changed && " · Changed"} {a.duration_ms != null && ` · ${formatCount(a.duration_ms)} ms`}
        </summary>
        <p style={{ overflowWrap: "anywhere" }}>{a.reason}</p>
        {a.form !== "original" && <p>Original · {run.cases.find(q => q.id === a.case)?.forms.original}</p>}
        {a.duration_ms != null && <p style={MUTED}>{a.trace && `Trace ${a.trace} · `}{a.tokens ? `${countNoun(a.tokens.calls, "model call")} · ${formatCount(a.tokens.input_tokens)} input / ${formatCount(a.tokens.output_tokens)} output tokens` : "Tokens unavailable"}
          {a.generation_ms != null && ` · Generation ${formatCount(a.generation_ms)} ms`}
          {!!a.guards?.length && ` · Guards · ${a.guards.join(", ")}`}</p>}
        <div style={{ display: "grid", gap: 16, gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,320px),1fr))" }}>
          <Sample label="Reference" evidence={references[a.case]} />
          <Sample label="Agent" evidence={a.actual} />
        </div>
      </details>)}
  </section>;
}

function Sample({ label, evidence }: { label: string; evidence?: Evidence }) {
  return <div style={{ minWidth: 0 }}>
    <strong>{label} SQL</strong>
    <pre className="aug-fs-sm" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{evidence?.sql || "Unavailable"}</pre>
    {evidence?.sample && <><span style={MUTED}>{evidence.count} {evidence.count === 1 ? "row" : "rows"} · sample up to 5 rows and 8 columns</span>
      <pre className="aug-fs-sm" style={{ overflowX: "auto" }}>{[evidence.columns, ...evidence.sample].map(row =>
        row?.map(v => v ?? "NULL").join("  |  ")).join("\n")}</pre></>}
  </div>;
}

type Entry = {
  id: string; created_at: string; connection_id: string; connection: string; agent_id: string; agent: string;
  total: number; passed: number; scored: number;
};
const reportUrl = (conn: string, id: string) => `${endpoint(conn)}/reports/${encodeURIComponent(id)}`;
function caption(row: Entry) {
  return [formatDateTime(row.created_at), row.connection, row.agent,
    row.scored ? `${row.passed}/${row.scored} passed` : "Unscored", row.id.slice(0, 8)].join(" · ");
}

function History({ live, busy }: { live?: Report; busy: boolean }) {
  const [rows, setRows] = useState<Entry[]>();
  const [selected, setSelected] = useState("");
  const [baseline, setBaseline] = useState("");
  const [opened, setOpened] = useState<Report[]>();
  const [error, setError] = useState("");
  const [reading, setReading] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const saved = live?.complete && !live.summary?.unsaved ? live.run.id : "";
  useEffect(() => {
    if (busy) return;
    let active = true;
    setError("");
    fetch(`${getApiBase()}/evals/benchmark-history`, { cache: "no-store" }).then(checked).then(r => r.json())
      .then(({ reports }: { reports: Entry[] }) => {
        if (!active) return;
        setRows(reports);
        setSelected(reports.find(r => r.id === saved)?.id ?? reports[0]?.id ?? "");
        setBaseline("");
      }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [busy, saved, refresh]);

  const current = rows?.find(r => r.id === selected);
  const older = current && rows ? rows.slice(rows.indexOf(current) + 1).filter(r =>
    r.connection_id === current.connection_id && r.agent_id === current.agent_id) : [];
  const previous = older.find(r => r.id === baseline) ?? older[0];

  async function inspect(pair: boolean) {
    if (!current || reading) return;
    setError("");
    setOpened([]);
    setReading(true);
    try {
      // Both sides are re-authorized on every comparison, even if one is open.
      const reports = await Promise.all((pair && previous ? [current, previous] : [current]).map(async r =>
        (await checked(await fetch(reportUrl(r.connection_id, r.id), { cache: "no-store" }))).json() as Promise<Report>));
      setOpened(reports);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not read saved evidence"); }
    finally { setReading(false); }
  }
  const shown = opened === undefined ? live : opened[0];
  return <>
    {!busy && <section aria-label="Benchmark history" style={{ display: "grid", gap: 8, minWidth: 0, borderTop: "1px solid var(--divide)", paddingTop: 12 }}>
      <div style={ROW}>
        <strong>Benchmark history</strong>
        <span style={MUTED}>Your last 100 completed runs in this workspace</span>
        <Button size="xs" variant="ghost" disabled={reading}
          onClick={() => { setRows(undefined); setOpened([]); setRefresh(n => n + 1); }}>Refresh history</Button>
      </div>
      {error && <div role="alert" style={{ color: "var(--red4)" }}>{error}</div>}
      {!rows && !error && <span>Reading history…</span>}
      {rows?.length === 0 && <span>No saved benchmarks in this workspace.</span>}
      {current && rows && <>
        <div style={ROW}>
          <span style={{ ...MUTED, minWidth: 65 }}>Selected</span>
          <SelectField aria-label="Saved benchmark" value={selected} disabled={reading} style={{ maxWidth: "100%" }}
            onChange={e => { setSelected(e.target.value); setBaseline(""); setOpened([]); setError(""); }}>
            {rows.map(r => <option key={r.id} value={r.id}>{caption(r)}</option>)}
          </SelectField>
          <Button size="xs" variant="outline" disabled={reading} onClick={() => inspect(false)}>Open report</Button>
        </div>
        {previous ? <div style={ROW}>
          <span style={{ ...MUTED, minWidth: 65 }}>Earlier</span>
          <SelectField aria-label="Earlier benchmark" value={previous.id} disabled={reading} style={{ maxWidth: "100%" }}
            onChange={e => { setBaseline(e.target.value); setOpened([]); setError(""); }}>
            {older.map(r => <option key={r.id} value={r.id}>{caption(r)}</option>)}
          </SelectField>
          <Button size="xs" variant="outline" disabled={reading} onClick={() => inspect(true)}>Compare runs</Button>
        </div> : <span style={MUTED}>No earlier run for this agent and connection.</span>}
      </>}
    </section>}
    {reading && <span role="status">Checking evidence access…</span>}
    {shown && opened?.[1] && <Comparison before={opened[1]} after={shown} />}
    {shown && <Results key={shown.run.id} report={shown} />}
    {opened?.[1] && <details key={opened[1].run.id}>
      <summary style={{ cursor: "pointer" }}>Earlier report and evidence</summary>
      <Results report={opened[1]} />
    </details>}
  </>;
}

function Comparison({ before, after }: { before: Report; after: Report }) {
  const key = (a: Answer) => JSON.stringify([a.case, a.form, a.question, a.iteration]);
  const old = new Map(before.answers.map(a => [key(a), a]));
  const pairs = after.answers.flatMap(a => {
    const prior = old.get(key(a));
    if (!prior || before.run.scorer !== after.run.scorer) return [];
    const first = before.references[a.case]?.fingerprint;
    const last = after.references[a.case]?.fingerprint;
    const excluded = !first || !last ? "Reference unavailable" : first !== last ? "Reference changed" : "";
    return [{ a, prior, excluded }];
  });
  const valid = pairs.filter(p => !p.excluded);
  const matched = new Set(pairs.map(p => key(p.a)));
  const unmatched = [
    ...after.answers.filter(a => !matched.has(key(a))).map(a => ({ a, label: "Added" })),
    ...before.answers.filter(a => !matched.has(key(a))).map(a => ({ a, label: "Removed" })),
  ];
  const lost = valid.filter(p => p.prior.status === "pass" && p.a.status !== "pass").length;
  const gained = valid.filter(p => p.prior.status !== "pass" && p.a.status === "pass").length;
  const score = (which: "a" | "prior") => pct(valid.filter(p => p[which].status === "pass").length / valid.length, 1);
  return <section aria-label="Run comparison" style={{ display: "grid", gap: 8 }}>
    <div style={ROW}>
      <strong>Earlier → selected</strong>
      <span>{before.run.id.slice(0, 8)} → {after.run.id.slice(0, 8)}</span>
      {valid.length > 0 ? <>
        <Chip tone="accent">{score("prior")} → {score("a")} on {countNoun(valid.length, "matched attempt")}</Chip>
        <Chip tone={lost ? "down" : "plain"}>{lost} regressed</Chip>
        <Chip tone={gained ? "up" : "plain"}>{gained} improved</Chip>
      </> : <span>No comparable attempts.</span>}
    </div>
    <span style={MUTED}>Matched by case, wording and repetition with the same reference result · {after.answers.length - pairs.length} added · {before.answers.length - pairs.length} removed · {pairs.length - valid.length} excluded</span>
    {before.run.revision !== after.run.revision && <span>Agent revision changed · {before.run.revision} → {after.run.revision}</span>}
    {unmatched.map(({ a, label }) => <div style={ROW} key={label + key(a)}>
      <Chip>{label} · {labels[a.status]}</Chip>
      <span style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{names[a.form]} · #{a.iteration} · {a.question}</span>
    </div>)}
    {pairs.map(({ a, prior, excluded }) => <div style={ROW} key={key(a)}>
      <Chip tone={excluded || prior.status === a.status ? "plain" : a.status === "pass" ? "up" : "amber"}>
        {labels[prior.status]} → {labels[a.status]}
      </Chip>
      <span style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{names[a.form]} · #{a.iteration} · {a.question}</span>
      <span style={MUTED}>{excluded || (prior.duration_ms != null && a.duration_ms != null &&
        `${formatCount(prior.duration_ms)} → ${formatCount(a.duration_ms)} ms`)}</span>
    </div>)}
  </section>;
}

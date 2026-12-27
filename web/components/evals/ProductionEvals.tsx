"use client";

import { useEffect, useRef, useState } from "react";
import { useFromAddress } from "@/lib/addressOnce";
import { Card, Chip, MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { SelectField } from "@/components/ui/select";
import { type Connection, fastApiError } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { countNoun, formatCount, formatDateTime, formatSeconds, pct } from "@/lib/format";
import { ProductionControls, GateResult, type Gate } from "./ProductionControls";

type Turn = { id: string; question: string; at: string; revision: string };
const evidence = {
  verified: "The selected version generated this query or chose its parts.",
  governed: "The platform supplied the query from governed rules. This answer cannot verify a model version.",
  fallback: "A fallback route was used. This case cannot count toward promotion.",
  mismatch: "The recorded route or SQL version differed from the selection. Check routing in Settings.",
  missing_trace: "Call records are missing or incomplete. Check tracing before replaying.",
  no_call: "No model call was recorded. A rule-based answer can still match.",
  unattributed: "No successful call could be linked to query generation for this answer.",
  incomplete: "A complete, permitted result is required to verify this version.",
  legacy: "This report lacks per-question routing evidence. Replay to check how the query was produced.",
};
type Answer = {
  case: string; status: "pass" | "fail" | "error" | "unscored";
  verification?: keyof typeof evidence;
  reason: string; duration_ms?: number; reference?: number; question?: string;
};
type Report = {
  run: { id: string; at: string; revision: string; kind?: string; version?: string; baseline?: string; verified?: boolean };
  answers: Answer[];
  summary: { counts: Partial<Record<Answer["status"], number>>; scored: number; gate?: Gate };
};
type Catalog = {
  agents: { id: string; name: string }[]; revision: string; cases: Turn[]; suggested?: string | null;
  limit: number; window: number; skipped: Record<string, number>; reports: Report[]; withheld: number;
};
type Event = { event: "running"; case: string } | { event: "complete"; id: string }
  | { event: "unsaved"; report: Report } | { event: "withheld" };

const status = { pass: "Matched", fail: "Different", error: "Error", unscored: "Unscored" };
const grid = { display: "grid", gap: 10, gridTemplateColumns: "minmax(0, 1fr)" };

async function checked(response: Response) {
  if (!response.ok) throw new Error(fastApiError(await response.json().catch(() => ({})), "Replay unavailable"));
  return response;
}

async function replay(response: Response, step: (id: string) => void) {
  const reader = response.body?.pipeThrough(new TextDecoderStream()).getReader();
  if (!reader) throw new Error("No replay response");
  let pending = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) throw new Error("Replay interrupted. Refresh to check for a completed report.");
    const lines = (pending + value).split("\n");
    pending = lines.pop() ?? "";
    for (const line of lines) {
      if (!line.trim()) continue;
      const message: Event = JSON.parse(line);
      if (message.event === "withheld") throw new Error("Access or workload changed. Results withheld. Refresh to review.");
      if (message.event === "running") step(message.case);
      else return message;
    }
  }
}

export function ProductionEvals({ connections, connId }: { connections: Connection[]; connId?: string }) {
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState("");
  const connection = connections.find(c => c.id === (chosen || connId))?.id ?? connections[0]?.id ?? "";
  const [agent, setAgent] = useState("");
  useFromAddress(["productionAgent"], ({productionAgent}) => { setAgent(productionAgent); setOpen(true); });
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  return <Card label="Production evaluations" right={<Button size="xs" variant="outline" disabled={busy}
    onClick={() => setOpen(!open)}>{open ? "Close workload" : "Review chat workload"}</Button>}>
    <div className="aug-fs-sm" style={grid}>
      <span>Replay your actual chat questions with the current SQL agent. Simulation uses synthetic missions.
        A match measures consistency with prior SQL on today’s data. Accuracy requires a verified reference.</span>
      {open && (connection ? <>
        <div style={ROW}>
          <SelectField aria-label="Production connection" value={connection} disabled={busy}
            onChange={e => { setChosen(e.target.value); setAgent(""); }}>
            {connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </SelectField>
          <Button size="xs" variant="ghost" disabled={busy} onClick={() => { setAgent(""); setTick(t => t + 1); }}>
            Reset workload
          </Button>
        </div>
        <Workload key={JSON.stringify([connection, agent, tick])} connection={connection} agent={agent}
          setAgent={setAgent} busy={busy} setBusy={setBusy} />
      </> : <span>No accessible connection in this workspace.</span>)}
    </div>
  </Card>;
}

function Workload({ connection, agent, setAgent, busy, setBusy }: {
  connection: string; agent: string; setAgent: (id: string) => void; busy: boolean; setBusy: (value: boolean) => void;
}) {
  const url = getApiBase() + "/evals/production/" + encodeURIComponent(connection);
  const [data, setData] = useState<Catalog>();
  const [selected, setSelected] = useState<string[]>([]);
  const [reviewed, setReviewed] = useState(false);
  const [error, setError] = useState("");
  const [progress, setProgress] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [latest, setLatest] = useState("");
  const [notice, setNotice] = useState("");
  const [streaming, setStreaming] = useState(false);
  const controller = useRef<AbortController | null>(null);

  useEffect(() => {
    const abort = new AbortController();
    setData(undefined);
    setError("");
    setSelected([]);
    setReviewed(false);
    fetch(url + "?agent_id=" + encodeURIComponent(agent), { cache: "no-store", signal: abort.signal })
      .then(checked).then(res => res.json()).then((catalog: Catalog) => {
        if (!abort.signal.aborted) {
          setData(catalog);
          if (latest && !catalog.reports.some(r => r.run.id === latest)) setError("Completed report unavailable under current access.");
        }
      }).catch(e => { if (!abort.signal.aborted) setError(e.message); });
    return () => { abort.abort(); controller.current?.abort(); };
  }, [url, agent, refresh, latest]);

  function choose(next: string[]) {
    setSelected(next);
    setReviewed(false);
  }
  const suggested = data?.cases.find(q => q.id === data.suggested);

  async function submit(path: string, body: object, ids?: string[]) {
    if (!data || busy) return;
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setStreaming(!!ids);
    setError("");
    setNotice("");
    setProgress("Checking access…");
    setReviewed(false);
    try {
      const stop = path.startsWith("/schedule/");
      const response = await checked(await fetch(url + path + (stop ? "?agent_id=" + encodeURIComponent(agent) : ""), {
        method: stop ? "DELETE" : "POST", signal: abort.signal, headers: { "Content-Type": "application/json" },
        body: stop ? undefined : JSON.stringify(body),
      }));
      if (!ids) {
        const result = path === "/promote" || path === "/rollback" || path === "/model-review"
          ? await response.json() : null;
        setNotice(result?.action === "Review requested" ? "Review requested. The live model is unchanged." :
          result?.action === "Cancelled" ? "Release request cancelled. The live model is unchanged." :
          path === "/model-review" ? (result?.action === "Approved" ? "Approved. The requester can now apply this change." : "Release declined.") :
          stop ? "Schedule stopped." : path === "/schedule" ? "Schedule started." :
          path === "/promote" ? "Version promoted for new Responder jobs." : "Previous Responder routing restored.");
        setLatest("");
        setRefresh(n => n + 1);
        return;
      }
      const result = await replay(response, id => setProgress("Replaying " + (ids.indexOf(id) + 1) + " of " + ids.length));
      if (result.event === "unsaved") {
        setData({ ...data, reports: [result.report, ...data.reports] });
        setError("Could not save this result. It is available only until you leave or refresh.");
      } else {
        setLatest(result.id);
      }
    } catch (e) {
      setError(abort.signal.aborted ? "Stopped. An in-flight answer may finish." : e instanceof Error ? e.message : "Replay failed");
    } finally { setBusy(false); }
  }

  return <>
    {error && <div role="alert" style={{ color: "var(--red4)" }}>{error}</div>}
    {notice && <span role="status">{notice}</span>}
    {!data && !error && <span role="status">Checking your chat history…</span>}
    {data && <>
      <div style={ROW}>
        <SelectField aria-label="Production agent" value={agent} disabled={busy} onChange={e => setAgent(e.target.value)}>
          <option value="">Quick answer</option>
          {data.agents.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
        </SelectField>
        {data.revision && <span>Current revision {data.revision.slice(0, 10)}</span>}
        <Button size="xs" variant="ghost" disabled={busy} onClick={() => { setLatest(""); setRefresh(n => n + 1); }}>Refresh history</Button>
      </div>
      <span style={MUTED}>Up to {data.window} recent free-typed chats for this agent and connection, outside canvases.
        Each question runs without conversation history. Choose questions that stand alone.</span>
      <div style={ROW}>
        <Chip>{formatCount(data.cases.length)} eligible</Chip>
        <Chip>{data.skipped.sensitive ?? 0} withheld for personal data or credentials</Chip>
        <Chip>{data.skipped.restricted ?? 0} blocked by query or access checks</Chip>
        <Chip>{data.skipped.unsuitable ?? 0} unsuitable</Chip>
        <Chip title="Only the newest eligible question is shown. Quoted values keep their exact spelling.">
          {countNoun(data.skipped.duplicates ?? 0, "duplicate")}
        </Chip>
      </div>
      {!data.cases.length ? <span>Ask this agent a question in Chat that returns a table, then refresh history.</span> : <>
        {suggested ? <div style={ROW}>
          <Button size="xs" variant="outline" disabled={busy} onClick={() => choose([suggested.id])}>
            Select model-assisted question
          </Button>
          <span style={{ flex: "1 1 240px", overflowWrap: "anywhere" }}>
            {suggested.question}
            <span style={MUTED}> · A previous run used a model for this query. Replay checks the current route.</span>
          </span>
        </div> : <span style={MUTED}>No eligible question has recorded model-assisted query generation to suggest.
          In Chat, try a standalone comparison with multiple conditions that returns a table, then refresh history.</span>}
        <div style={{ ...grid, maxHeight: 220, overflowY: "auto" }}>
          {data.cases.map(q => <label key={q.id} style={ROW}>
            <Checkbox checked={selected.includes(q.id)} disabled={busy || (!selected.includes(q.id) && selected.length >= data.limit)}
              onChange={e => choose(e.target.checked ? [...selected, q.id] : selected.filter(id => id !== q.id))} />
            <span style={{ flex: 1, overflowWrap: "anywhere" }}>{q.question}</span>
            <span style={MUTED}>{formatDateTime(q.at)}{q.revision && " · " + q.revision.slice(0, 10)}</span>
          </label>)}
        </div>
        <label style={ROW}>
          <Checkbox checked={reviewed} disabled={busy || !selected.length} onChange={e => setReviewed(e.target.checked)} />
          <span style={{ flex: 1 }}>I reviewed these questions for sensitive content and approve sending them to the configured model.
            Replay uses model tokens and live read-only queries. Configured fallback routes may receive requests.
            Fallback results are rejected. Normal agent traces apply.</span>
        </label>
        <div style={ROW}>
          <Button size="xs" disabled={!reviewed || busy || !selected.length}
            onClick={() => submit("", { agent_id: agent, revision: data.revision, cases: selected, reviewed }, selected)}>Replay selected</Button>
          <span>{selected.length} of {data.limit} selected</span>
        </div>
      </>}
      {busy && <div style={ROW}><span role="status">{progress}</span>
        {streaming && <Button size="xs" variant="outline" onClick={() => controller.current?.abort()}>Stop</Button>}</div>}
      <ProductionControls url={url} agent={agent} busy={busy} reports={data.reports} submit={submit}
        describe={i => describe(data.reports[i])} />
      {!!data.withheld && <span>{countNoun(data.withheld, "report")} withheld because access, evidence or recent history changed.</span>}
      {data.reports.length > 0 && <Results key={data.reports[0].run.id} data={data} busy={busy} select={choose} />}
    </>}
  </>;
}

function describe(report: Report) {
  const { run, summary } = report;
  const score = summary.scored ? `${summary.counts.pass ?? 0}/${summary.scored} matched` : "Unscored";
  return [run.kind, formatDateTime(run.at), score, run.verified ? "Verified" : "Unverified",
    run.revision && "Revision " + run.revision.slice(0, 10), run.id.slice(-6)]
    .filter(Boolean).join(" · ");
}

function Results({ data, busy, select }: { data: Catalog; busy: boolean; select: (ids: string[]) => void }) {
  const [current, setCurrent] = useState(data.reports[0].run.id);
  const earlier = (index: number) => data.reports.slice(index + 1).find(r => r.run.id === data.reports[index].run.baseline)?.run.id
    ?? data.reports[index + 1]?.run.id ?? "";
  const [baseline, setBaseline] = useState(earlier(0));
  const index = data.reports.findIndex(r => r.run.id === current);
  const report = data.reports[index];
  const older = data.reports.slice(index + 1);
  const previous = older.find(r => r.run.id === baseline);
  const { counts, scored } = report.summary;
  const choices = new Map(data.cases.map(q => [q.id, q.question]));
  const canReselect = report.answers.every(a => choices.has(a.case));
  const rows = report.answers.map(a => {
    const before = previous?.answers.find(b => b.case === a.case);
    const change = !before ? "New case" : before.status === "unscored" || a.status === "unscored" || !before.reference || !a.reference
      ? "No comparison" : before.reference !== a.reference ? "Reference changed"
      : before.status === "pass" && a.status !== "pass" ? "Regression"
      : before.status !== "pass" && a.status === "pass" ? "Recovered" : "Same pass outcome";
    return { a, before, change, question: a.question ?? choices.get(a.case) };
  });
  const regressed = rows.filter(r => r.change === "Regression").length;
  const recovered = rows.filter(r => r.change === "Recovered").length;
  const compared = regressed + recovered + rows.filter(r => r.change === "Same pass outcome").length;
  return <section aria-label="Production results" style={grid}>
    <div style={ROW}>
      <strong>Production results</strong>
      <SelectField aria-label="Production run" value={current} style={{ maxWidth: "100%" }}
        onChange={e => {
          const id = e.target.value;
          setCurrent(id);
          setBaseline(earlier(data.reports.findIndex(r => r.run.id === id)));
        }}>
        {data.reports.map(r => <option key={r.run.id} value={r.run.id}>{describe(r)}</option>)}
      </SelectField>
      {canReselect
        ? <Button size="xs" variant="outline" disabled={busy} onClick={() => select(report.answers.map(a => a.case))}>Select same workload</Button>
        : <span style={MUTED}>This run includes an earlier duplicate. Review the latest questions above to replay.</span>}
    </div>
    <div style={ROW} role="status">
      <strong>{scored ? pct((counts.pass ?? 0) / scored, 1) + " consistency" : "No score"}</strong>
      <Chip tone="up">{counts.pass ?? 0} matched</Chip><Chip tone="down">{counts.fail ?? 0} different</Chip>
      <Chip tone="amber">{countNoun(counts.error ?? 0, "error")}</Chip><Chip>{counts.unscored ?? 0} unscored</Chip>
      <span style={MUTED}>Errors count as misses. Unscored questions are excluded.</span>
    </div>
    {report.run.version && <span style={MUTED}>Version {report.run.version.slice(0, 8)} · {report.run.verified ? "Serving version verified" : "Serving version unverified"}
      {report.run.baseline && " · Checked against " + report.run.baseline.slice(-6)}</span>}
    {!report.run.verified && <span>Matches measure row consistency. Promotion requires a verified query-generation call
      for every question in both the baseline and candidate. See the reason under each question.</span>}
    {report.summary.gate && <GateResult gate={report.summary.gate} />}
    {previous ? <>
      <div style={ROW}>
        <strong>Compare with</strong>
        <SelectField aria-label="Production baseline" value={baseline} style={{ maxWidth: "100%" }} onChange={e => setBaseline(e.target.value)}>
          {older.map(r => <option key={r.run.id} value={r.run.id}>{describe(r)}</option>)}
        </SelectField>
      </div>
      <div style={ROW}>
        <strong>{countNoun(compared, "comparable case")}</strong>
        {compared > 0 && <><Chip tone={regressed ? "down" : "plain"}>{countNoun(regressed, "regression")}</Chip><Chip tone="up">{recovered} recovered</Chip></>}
        <span style={MUTED}>Only shared, scored questions with unchanged reference rows count.</span>
      </div>
    </> : <span style={MUTED}>Replay this workload again to compare it with this run.</span>}
    {rows.map(({ a, before, change, question }) => <div key={a.case} style={{ ...ROW, borderTop: "1px solid var(--divide)", paddingTop: 8 }}>
      <div style={{ flex: "1 1 240px", overflowWrap: "anywhere" }}>{question}<div style={MUTED}>{a.reason}
        {a.duration_ms != null && " · " + formatSeconds(a.duration_ms)}</div>
        <div style={a.verification === "verified" ? MUTED : undefined}>{evidence[a.verification ?? "legacy"]}</div></div>
      {before && <span style={MUTED}>{status[before.status]} →</span>}
      <strong>{status[a.status]}</strong>
      {previous && <Chip tone={change === "Regression" ? "down" : change === "Recovered" ? "up" : "plain"}>{change}</Chip>}
    </div>)}
  </section>;
}

"use client";

import { useEffect, useState, useSyncExternalStore } from "react";

import { Card, Chip, MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { Checkbox } from "@/components/ui/checkbox";
import { askConfirm } from "@/components/ui/confirm";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { getApiBase } from "@/lib/config";
import { formatTimestampWithOffset } from "@/lib/format";
import { getActiveWorkspace, WORKSPACE_EVENT } from "@/lib/workspace";

import { Portfolio } from "./Portfolio";

type Index = { owner: string; org: string; suites: { id: string; name: string; at: string }[] };
type Grant = { grant: number; count: number; revoked: boolean; source?: string; fingerprint?: string;
  cases?: { id: string; value: number; expected: number; kind: string }[] };
type Run = { number: number; revision: string; version: number; blocked: boolean; stale?: boolean; approved?: boolean;
  threshold?: number; reasons?: string[]; expires?: number; base?: string;
  score?: { prior: number; total: number; correct: number; missed: number; predictions: number[] } };
type Suite = { id: string; name: string; head: string; versions: { grants: number[]; blocked: boolean }[];
  sources: Grant[]; runs: Run[]; active: { number: number; revision: string; threshold: number }; result?: number;
  log: { action: string; revision: string; actor: string; at: string; restored?: string; grant?: number }[] };
type Command = (command: object) => void;
const actions: Record<string, string> = {
  create: "Authorized baseline", append: "Added source", shadow: "Shadow run", approve: "Approved",
  release: "Released", breach: "Simulated breach", revoke: "Revoked source",
};
const short = (revision: string) => revision.slice(0, 12);
const heading = "id,kind,value,expected";

async function request<T>(id = "", body?: object): Promise<T> {
  const res = await fetch(`${getApiBase()}/ai-factory/business-suites${id ? "/" + id : ""}`, {
    cache: "no-store", ...(body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!res.ok) {
    const { detail } = await res.json().catch(() => ({}));
    throw new Error(typeof detail === "string" ? detail : "Check the required fields and your workspace access.");
  }
  return res.json();
}

function subscribe(update: () => void) {
  window.addEventListener(WORKSPACE_EVENT, update);
  return () => window.removeEventListener(WORKSPACE_EVENT, update);
}

export function BusinessSuitesTab() {
  const workspace = useSyncExternalStore(subscribe, getActiveWorkspace, () => "");
  return <Suites key={workspace} />;
}

function Suites() {
  const [index, setIndex] = useState<Index>();
  const [id, setId] = useState("");
  const [suite, setSuite] = useState<Suite>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [portfolio, setPortfolio] = useState(false);
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    let live = true;
    request<Index>().then(data => { if (live) setIndex(data); })
      .catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, []);

  async function open(key: string, body?: object) {
    setBusy(true);
    setError("");
    setId(key);
    if (!body) setSuite(undefined);
    try {
      if (!key && !body) {
        setIndex(await request<Index>());
      } else {
        const next = await request<Suite>(key, body);
        setSuite(next);
        setId(next.id);
        setAdding(false);
        if (!key) setIndex(old => old && ({ ...old, suites: [
          { id: next.id, name: next.name, at: next.log[0].at }, ...old.suites,
        ] }));
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setSuite(undefined);
    } finally { setBusy(false); }
  }

  const act: Command = command => void open(id, { head: suite?.head, command });
  return <div data-testid="business-suites" style={{ overflowWrap: "anywhere" }}>
    <div style={ROW}>
      <Button variant="secondary" aria-pressed={!portfolio} disabled={busy} onClick={() => setPortfolio(false)}>Threshold rules</Button>
      <Button variant="secondary" aria-pressed={portfolio} disabled={busy || !index} onClick={() => setPortfolio(true)}>Model portfolio</Button>
    </div>
    {portfolio && index ? <Portfolio org={index.org} request={request} /> : <>
    <Card label="Business suites" right={index && <Chip>{index.org} · {index.owner}</Chip>}>
      <p style={MUTED}>Private to this owner and workspace. Compare rules on reviewed examples. Releases affect only the local rule below. No training or customer contact.</p>
      <div style={ROW}>
        {index && <Select value={id || "new"} onValueChange={key => { setAdding(false); void open(key === "new" ? "" : key); }} disabled={busy}>
          <SelectTrigger aria-label="Business suite" style={{ maxWidth: "100%" }} />
          <SelectContent>
            <SelectItem value="new">New suite</SelectItem>
            {index.suites.map(s => <SelectItem key={s.id} value={s.id}>{s.name} · {short(s.id)}</SelectItem>)}
          </SelectContent>
        </Select>}
        <Button variant="secondary" disabled={busy} onClick={() => void open(id)}>Refresh</Button>
        {suite && <Button variant="secondary" disabled={busy} onClick={() => setAdding(!adding)}>{adding ? "Cancel" : "Add source"}</Button>}
      </div>
      {error && <Callout tone="amber"><div role="alert">{error}</div></Callout>}
    </Card>
    {index && (!id || (suite && adding)) && <SourceForm key={"input-" + id} busy={busy} first={!id}
      save={fields => id ? act({ action: "append", ...fields }) : void open("", fields)} />}
    {suite && <Review key={suite.id} suite={suite} act={act} busy={busy} />}
    </>}
  </div>;
}

function SourceForm({ first, save, busy }: { first: boolean; save: Command; busy: boolean }) {
  const [approved, setApproved] = useState(false);
  return <Card label={first ? "Approve a source and baseline" : "Create a version with another source"}>
    <form onChange={e => { if (!(e.target instanceof HTMLInputElement && e.target.type === "checkbox")) setApproved(false); }} onSubmit={e => {
      e.preventDefault();
      const data = new FormData(e.currentTarget);
      save({ ...(first && { name: data.get("name"), baseline: Number(data.get("baseline")) }),
        source: data.get("source"), csv_text: data.get("csv"), approved });
    }}>
      <div style={ROW}>
        {first && <>
          <label>Suite purpose<Input required name="name" maxLength={100} disabled={busy} placeholder="Review shipping delays" /></label>
          <label>Baseline threshold<Input required type="number" step="any" name="baseline" disabled={busy} /></label>
        </>}
        <label>Source and revision<Input required name="source" maxLength={100} disabled={busy} placeholder="Orders · January export" /></label>
      </div>
      <p>Paste up to 500 reviewed rows. Use case or exception, a numeric input and a known outcome (0 or 1). The rule predicts 1 at or above its threshold. Each version includes all unrevoked sources in this suite.</p>
      <label>Case CSV<Textarea name="csv" required rows={5} maxLength={50000} disabled={busy}
        placeholder={heading + "\nA,case,2,0\nB,exception,5,1"} /></label>
      <div style={{ ...ROW, marginTop: 10 }}>
        <label><Checkbox checked={approved} disabled={busy} onChange={e => setApproved(e.target.checked)} /> I authorize this source and approve these cases{first ? " and the baseline" : ""}.</label>
        <Button type="submit" disabled={busy || !approved}>{first ? "Create suite" : "Save version"}</Button>
      </div>
    </form>
  </Card>;
}

function Review({ suite, busy, act }: { suite: Suite; busy: boolean; act: Command }) {
  const { active, runs, versions, log } = suite;
  const version = versions[versions.length - 1];
  const last = log[log.length - 1];
  const [input, setInput] = useState("");
  const [tested, setTested] = useState("");
  return <>
    <Card label={suite.name} right={<Chip tone="up">{active.number ? `Rule ${active.number} active` : "Baseline active"}</Chip>}>
      <div style={ROW}>
        <strong>Predict 1 for values ≥ {active.threshold}</strong>
        <span style={MUTED}>Revision {short(active.revision)}</span>
        {!!active.number && <Button disabled={busy} variant="secondary" onClick={() => act({ action: "breach", revision: active.revision })}>Simulate breach</Button>}
      </div>
      {last.restored && <Callout tone="amber">Simulated breach · Restored revision {short(last.restored)}</Callout>}
      <form style={{ ...ROW, marginBlock: 10 }} onSubmit={e => { e.preventDefault(); setTested(input); act({ action: "try", value: Number(input) }); }}>
        <Input type="number" step="any" required disabled={busy} aria-label="Test value" placeholder="Test value" style={{ maxWidth: 160 }}
          value={input} onChange={e => { setInput(e.target.value); setTested(""); }} />
        <Button type="submit" disabled={busy} variant="secondary">Try active rule</Button>
        {suite.result != null && tested === input && <strong role="status">Prediction · {suite.result}</strong>}
      </form>
    </Card>
    <Card label={`Suite v${versions.length} · ${version.blocked ? "Blocked" : "Approved cases"}`}>
      {versions.map((v, i) => <p key={i}>v{i + 1} · Sources {v.grants.join(", ")} · {v.blocked ? "Blocked by revocation" : "Authorized"}</p>)}
      {suite.sources.map(g => <div key={g.grant} style={{ ...ROW, marginBlock: 8 }}>
        {g.revoked ? <Chip tone="amber">Source {g.grant} revoked · {g.count} {g.count === 1 ? "case" : "cases"} withheld</Chip> : <>
          <details style={{ flex: "1 1 360px" }}>
            <summary>Source {g.grant} · {g.source} · {g.count} {g.count === 1 ? "row" : "rows"} · {g.fingerprint?.slice(0, 12)}</summary>
            <Table><TableHeader><TableRow>{["ID", "Kind", "Value", "Outcome"].map(k => <TableHead key={k}>{k}</TableHead>)}</TableRow></TableHeader>
              <TableBody>{g.cases?.map(c => <TableRow key={c.id}><TableCell>{c.id}</TableCell><TableCell>{c.kind}</TableCell>
                <TableCell>{c.value}</TableCell><TableCell>{c.expected}</TableCell></TableRow>)}</TableBody></Table>
          </details>
          <Button variant="secondary" disabled={busy} onClick={async () => {
            if (await askConfirm({ title: `Revoke ${g.source}?`, confirm: "Revoke", destructive: true,
              body: "This permanently blocks dependent versions and runs. An affected active rule reverts to the last authorized revision." }))
              act({ action: "revoke", grant: g.grant });
          }}>Revoke source {g.grant}</Button>
        </>}
      </div>)}
    </Card>
    <Card label="Shadow comparison">
      {version.blocked ? <Callout tone="amber">Runs blocked. Add an approved source to build a new version.</Callout> : <>
        <p style={MUTED}>Require both outcomes, more correct predictions, no regressions and every exception correct. This checks saved examples only. A new run replaces any pending approval.</p>
        <form style={{ ...ROW, alignItems: "end" }} onSubmit={e => {
          e.preventDefault();
          act({ action: "shadow", threshold: Number(new FormData(e.currentTarget).get("threshold")) });
        }}>
          <label>Candidate threshold<Input type="number" name="threshold" step="any" required disabled={busy} /></label>
          <Button type="submit" disabled={busy}>Run in shadow</Button>
        </form>
      </>}
      {runs.slice().reverse().map(run => <div key={run.revision} style={{ marginBlock: 12 }}>
        <div style={ROW}>
          <b>Run {run.number} · v{run.version} · {short(run.revision)}</b>
          {run.blocked ? <Chip tone="amber">Blocked · evidence withheld</Chip> :
            <Chip tone={run.reasons?.length ? "amber" : "up"}>{run.reasons?.length ? "Audit veto" : "Audit passed"}</Chip>}
        </div>
        {run.score && <>
          <p>Threshold {run.threshold} · Correct {run.score.correct}/{run.score.total} vs {run.score.prior}/{run.score.total} on {run.base?.slice(0, 12)} · Missed exceptions {run.score.missed}</p>
          {run.reasons?.length ? <p>{run.reasons.join(" ")}</p> : run.stale ?
            <span style={MUTED}>{active.revision === run.revision ? "Active" : "Review closed"}</span> :
            <div style={ROW}>
              <Button disabled={busy} onClick={() => act({ action: run.approved ? "release" : "approve", revision: run.revision })}>
                {run.approved ? "Release approved rule" : "Approve revision"}
              </Button>
              <span style={MUTED}>Review expires {formatTimestampWithOffset(new Date(run.expires! * 1000).toISOString())}</span>
            </div>}
        </>}
      </div>)}
    </Card>
    <Card label="Decision history">
      <Table><TableHeader><TableRow>{["Time", "Owner", "Decision", "Revision"].map(k => <TableHead key={k}>{k}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{log.slice().reverse().map((e, i) => <TableRow key={i}>
          <TableCell>{formatTimestampWithOffset(e.at)}</TableCell><TableCell>{e.actor}</TableCell>
          <TableCell>{actions[e.action]} {e.grant}{e.restored && ` · restored ${short(e.restored)}`}</TableCell>
          <TableCell title={e.revision}>{short(e.revision)}</TableCell></TableRow>)}</TableBody></Table>
    </Card>
  </>;
}

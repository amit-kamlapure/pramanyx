"use client";

import { useState } from "react";
import { StatusChip } from "@/components/brief/StatusChip";
import { Gate, Section, useLoad } from "@/components/record/kit";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { UserAgent } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { countNoun, formatCount, formatTimestamp } from "@/lib/format";

type Metric = { id: string; label: string; version: number; revision: string; unit: string };
type Peer = { id: string; name: string; revision: string; rule: string };
type Receipt = { id: string; at: string; owner: string; target: string };
type Proposal = Receipt & {
  kind: "peer"; status: "open" | "rejected"; frozen: string; candidate: string; peer: Peer;
  cases: (Metric & { expected: boolean })[];
  score?: { before: number; after: number; regressions: number; rows: { before: boolean; after: boolean }[] };
};
type Opportunity = Receipt & {
  kind: "units"; status: "open" | "dismissed"; minutes: number;
  cases: (Metric & { correction: string; minutes: number; recorded: string })[];
};
type Board = {
  head: string; owner: string; revision: string; metrics: Metric[]; peers: Peer[];
  reviews: (Proposal | Opportunity)[]; withheld: number;
};
type Action = { action: "propose"; peer: string; omit: string[] }
  | { action: "correct"; metric: string; unit: string; minutes: number }
  | { action: "compare" | "reject" | "dismiss"; id: string };
type Controls = { busy: boolean; act: (body: Action) => void };

const line = { display: "flex", alignItems: "center", flexWrap: "wrap", gap: 10 } as const;
const stack = { display: "grid", gap: 12, minWidth: 0 } as const;
const muted = { color: "var(--t2)" };
const decision = (value: boolean) => value ? "Include" : "Exclude";

async function request<T>(url: string, body?: Action & { head: string }): Promise<T> {
  const res = await fetch(url, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : { cache: "no-store" });
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Review unavailable. Check the inputs and refresh.");
  return data;
}

function Measure({ metric }: { metric: Metric }) {
  return <span title={metric.revision}>{metric.label} <span style={muted}>· {metric.id} · v{metric.version}</span></span>;
}

function Draft({ data, busy, act }: Controls & { data: Board }) {
  const [selected, select] = useState("");
  const [omit, setOmit] = useState<string[]>([]);
  const peer = data.peers.find(p => p.id === selected) ?? data.peers[0];
  if (data.metrics.length < 2) return <span>At least two approved measures must be visible to this agent.</span>;
  if (!peer) return <span>No matching peer rule. On another active agent with the same connection and schema,
    add a standing instruction such as “Exclude freight.” for an available measure.</span>;
  return <div style={stack}>
    <div style={line}>Proposing agent
      <SelectField aria-label="Proposing agent" value={peer.id} disabled={busy} onChange={e => select(e.target.value)}>
        {data.peers.map(p => <option key={p.id} value={p.id}>{p.name} · {p.revision}</option>)}
      </SelectField>
      <strong style={{ whiteSpace: "pre-line" }}>{peer.rule}</strong>
    </div>
    <span>Choose which approved measures the target should include. Save these expectations before comparing.</span>
    <div>{data.metrics.map(m => <label key={m.id} style={{ ...line, paddingBlock: 5 }}>
      <Checkbox aria-label={`Include ${m.label}`} checked={!omit.includes(m.id)} disabled={busy}
        onChange={e => setOmit(e.target.checked ? omit.filter(id => id !== m.id) : [...omit, m.id])} />
      <Measure metric={m} />
    </label>)}</div>
    <div><Button size="xs" disabled={busy} onClick={() => act({ action: "propose", peer: peer.id, omit })}>
      Save proposal and freeze cases
    </Button></div>
  </div>;
}

function Comparison({ review: r, busy, act }: Controls & { review: Proposal }) {
  const n = formatCount(r.cases.length);
  const score = r.score;
  return <div style={stack}>
    <div style={line}>
      <StatusChip hue={r.status === "open" ? "accent" : "muted"}>{r.status === "open" ? "Proposed" : "Rejected"}</StatusChip>
      <strong>{r.peer.name}</strong> · {r.peer.revision} proposes adding
      <strong style={{ whiteSpace: "pre-line" }}>{r.peer.rule}</strong>
    </div>
    <div style={line}>
      <span>Active {r.target}</span><span>Candidate {r.candidate}</span>
      <span style={muted} title={r.frozen}>{n} frozen cases · {r.frozen.slice(0, 12)}</span>
    </div>
    {score && <div style={line}>
      <strong>Active {score.before}/{n} correct</strong>
      <strong>Candidate {score.after}/{n} correct</strong>
      <StatusChip hue={score.regressions ? "caution" : "positive"}>{countNoun(score.regressions, "regression")}</StatusChip>
    </div>}
    <Table>
      <TableHeader><TableRow>
        <TableHead>Approved measure</TableHead><TableHead>Expected</TableHead>
        {score && <><TableHead>Active</TableHead><TableHead>Candidate</TableHead></>}
      </TableRow></TableHeader>
      <TableBody>{r.cases.map((c, i) => <TableRow key={c.id}>
        <TableCell><Measure metric={c} /></TableCell><TableCell>{decision(c.expected)}</TableCell>
        {score && [score.rows[i].before, score.rows[i].after].map((value, col) =>
          <TableCell key={col}>{value === c.expected ? decision(value) :
            <StatusChip hue="caution">{decision(value)} · mismatch</StatusChip>}</TableCell>)}
      </TableRow>)}</TableBody>
    </Table>
    {r.status === "open" ? <div style={line}>
      {!score && <Button size="xs" disabled={busy} onClick={() => act({ action: "compare", id: r.id })}>Compare versions</Button>}
      <Button size="xs" variant="outline" disabled={busy} onClick={() => act({ action: "reject", id: r.id })}>Reject proposal</Button>
    </div> : <span style={muted}>Rejected by {r.owner} · {formatTimestamp(r.at)} · Active revision unchanged.</span>}
  </div>;
}

function Corrections({ data, group, busy, act }: Controls & { data: Board; group?: Opportunity }) {
  const options = data.metrics.filter(m => !m.unit && !group?.cases.some(c => c.id === m.id));
  const [selected, select] = useState("");
  const [unit, setUnit] = useState("");
  const [minutes, setMinutes] = useState("");
  const metric = options.find(m => m.id === selected) ?? options[0];
  const value = Number(minutes);
  if (!metric) return <span style={muted}>No other approved measures need a unit in this review.</span>;
  return <div style={{ ...line, alignItems: "end" }}>
    <label style={{ ...stack, gap: 5 }}>Missing unit
      <SelectField aria-label="Missing unit" value={metric.id} disabled={busy} onChange={e => select(e.target.value)}>
        {options.map(m => <option key={m.id} value={m.id}>{m.label} · {m.id}</option>)}
      </SelectField>
    </label>
    <label style={{ ...stack, gap: 5 }}>Suggested unit
      <Input aria-label="Suggested unit" maxLength={60} disabled={busy} value={unit} onChange={e => setUnit(e.target.value)} />
    </label>
    <label style={{ ...stack, gap: 5 }}>Minutes saved per review
      <Input type="number" aria-label="Minutes saved per review" min={1} max={480} disabled={busy} value={minutes}
        onChange={e => setMinutes(e.target.value)} />
    </label>
    <Button size="sm" variant="outline" disabled={busy || !unit.trim() || !Number.isInteger(value) || value < 1 || value > 480}
      onClick={() => act({ action: "correct", metric: metric.id, unit, minutes: value })}>Record correction</Button>
  </div>;
}

function Evidence({ review: r, busy, act }: Controls & { review: Opportunity }) {
  const recurring = r.cases.length >= 2;
  return <div style={stack}>
    <div style={line}>
      <StatusChip hue={r.status === "dismissed" ? "muted" : "info"}>
        {r.status === "dismissed" ? "Dismissed" : recurring ? "Learning proposal" : "First correction"}
      </StatusChip>
      <strong>{recurring ? "Require a unit before approving a measure" : "Add another correction to identify a pattern"}</strong>
    </div>
    <div style={line}>
      <strong>{countNoun(r.cases.length, "correction")}</strong> · Owner {r.owner} ·
      Estimated saving of {formatCount(r.minutes)} min if each review repeats once
    </div>
    <Table>
      <TableHeader><TableRow>
        <TableHead>Missing unit</TableHead><TableHead>Suggested unit</TableHead>
        <TableHead>Estimated saving</TableHead><TableHead>Recorded</TableHead>
      </TableRow></TableHeader>
      <TableBody>{r.cases.map(c => <TableRow key={c.id}>
        <TableCell><Measure metric={c} /></TableCell><TableCell>{c.correction}</TableCell>
        <TableCell>{formatCount(c.minutes)} min</TableCell><TableCell>{formatTimestamp(c.recorded)}</TableCell>
      </TableRow>)}</TableBody>
    </Table>
    {r.status === "dismissed" ? <span style={muted}>Dismissed {formatTimestamp(r.at)} · No run started.</span> :
      recurring && <div><Button size="xs" variant="outline" disabled={busy} onClick={() => act({ action: "dismiss", id: r.id })}>
        Dismiss opportunity
      </Button></div>}
  </div>;
}

export function PeerReview({ agent }: { agent: UserAgent }) {
  const url = getApiBase() + "/agents/custom/" + encodeURIComponent(agent.id)
    + "/peer-review?connection_id=" + encodeURIComponent(agent.connection_id);
  const load = useLoad(() => request<Board>(url), [url]);
  const [saving, save] = useState(false);
  const [error, fail] = useState("");
  const [draftFor, start] = useState("");
  function refresh() { fail(""); load.reload(); }
  return <Gate what="peer review" load={load}>{data => {
    const peers = data.reviews.filter((r): r is Proposal => r.kind === "peer");
    const groups = data.reviews.filter((r): r is Opportunity => r.kind === "units");
    const latest = peers[0];
    const draft = latest?.id === draftFor;
    const group = groups.find(g => g.status === "open");
    const controls = { busy: saving || load.loading, act: async (body: Action) => {
      save(true); fail("");
      try {
        await request(url, { ...body, head: data.head });
      } catch (e) { fail(e instanceof Error ? e.message : String(e)); }
      finally { save(false); load.reload(); }
    }};
    return <div className="aug-fs-sm" style={{ maxWidth: 1080, overflowWrap: "anywhere" }}>
      <div style={{ ...line, marginBottom: 18, ...muted }}>
        <strong>{agent.name} · Active revision {data.revision}</strong>
        <span>Private review · No model calls or changes to the agent</span>
        <Button size="xs" variant="ghost" disabled={controls.busy} onClick={refresh}>Refresh</Button>
      </div>
      {error && <p role="alert">{error}</p>}
      {data.withheld > 0 && <p>{formatCount(data.withheld)} withheld after a change in access, agents or definitions.</p>}
      <Section label="Peer proposal" meta="Measure selection" action={latest?.status === "rejected" &&
        <Button size="xs" variant="outline" disabled={controls.busy} onClick={() => start(draft ? "" : latest.id)}>
          {draft ? "Show last decision" : "New proposal"}
        </Button>}>
        <div style={stack}>
          <span style={muted}>Compare the peer’s standing exclusion rule against the active instructions on saved measures and their dependencies. This checks eligibility only.</span>
          {agent.config_rev === data.revision && <details>
            <summary style={{ cursor: "pointer" }}>Active instructions</summary>
            <div style={{ paddingBlock: 6, whiteSpace: "pre-wrap" }}>{agent.instructions || "No standing instructions."}</div>
          </details>}
          {!latest || (draft && latest.status === "rejected") ? <Draft key={data.head} data={data} {...controls} /> :
            <Comparison review={latest} {...controls} />}
        </div>
      </Section>
      <Section label="Learning opportunities" meta="Missing units">
        <div style={stack}>
          <span style={muted}>Record corrections to distinct approved definitions. Two or more form one proposal. Estimates are yours. Definitions stay unchanged.</span>
          <Corrections key={group?.id} group={group} data={data} {...controls} />
          {groups[0] && <Evidence review={groups[0]} {...controls} />}
        </div>
      </Section>
      {[...peers.slice(1), ...groups.slice(1)].map(r => <details className="aug-item" key={r.id}>
        <summary style={{ cursor: "pointer" }}>{r.kind === "peer" ? "Rejected proposal" : "Dismissed opportunity"} · {formatTimestamp(r.at)}</summary>
        {r.kind === "peer" ? <Comparison review={r} {...controls} /> : <Evidence review={r} {...controls} />}
      </details>)}
    </div>;
  }}</Gate>;
}

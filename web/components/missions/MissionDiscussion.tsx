"use client";

import { useState } from "react";
import { Gate, Section, useLoad } from "@/components/record/kit";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatTableNumber, formatTimestamp } from "@/lib/format";
import { missionDiscussion, postDiscussion, type MissionDetail, type OutcomeComparison } from "@/lib/record";

const row = { display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" } as const;
const number = (n?: number | null) => n == null ? "unknown" : formatTableNumber(n);
const valid = (s: string) => !!s.trim() && Number.isFinite(Number(s));

function Comparison({ item, m, save, busy }: {
  item: OutcomeComparison; m: MissionDetail; save: (data: object) => Promise<boolean>; busy: boolean;
}) {
  const { limits, usage, outcome, checks, decision, actual, baseline } = item;
  const [base, setBase] = useState("");
  const [direction, setDirection] = useState(m.objective.direction || "up");
  const [cost, setCost] = useState("");
  const [time, setTime] = useState("");
  const [evidence, setEvidence] = useState("");
  const canSave = valid(cost) && valid(time) && Number(cost) >= 0 && Number(time) >= 0 &&
    (limits ? !!evidence.trim() : valid(base));
  return <div className="aug-item aug-fs-sm" data-testid="mission-comparison" style={{ display: "grid", gap: 6 }}>
    <strong>{item.question} · {decision} · Result {item.result}</strong>
    {item.withheld ? <div>Outcome evidence withheld.</div> : <>
      <div>{limits && limits.revision !== m.version ? `Mission v${limits.revision}` : [m.objective.metric, m.objective.unit].join(" ")} · Measured {number(actual)} · Baseline {number(baseline)}
        {limits && ` (${limits.direction})`} · Change {number(item.delta)} · {checks.metric}</div>
      {outcome && <div>Outcome {outcome} · {item.measured}
        {item.booked_baseline != null && item.booked_baseline !== baseline &&
          <> · Booked baseline {number(item.booked_baseline)} differs from the pre-recorded comparison.</>}</div>}
      {limits && <>
        <div>Cost (USD) {number(usage?.cost)} / {number(limits.cost)} · {checks.cost}
          {" · "}Service (seconds) {number(usage?.seconds)} / {number(limits.seconds)} · {checks.service}</div>
        <div>Limits set by {limits.by} · {formatTimestamp(limits.at)} · decision {item.source}</div>
      </>}
      {usage && <div>Reported by {usage.by} · {formatTimestamp(usage.at)} · {usage.evidence}</div>}
      {!outcome && <div>Book the measured result under Open decision. Missing measurements stay unknown.</div>}
      {!!outcome && !limits && <div>No limits recorded before measurement.</div>}
      {((!limits && !outcome) || (limits && actual != null && !usage)) && <>
        <div>{limits ? "Report observed cost and elapsed service time." : "Set comparison limits once, before booking an outcome."}</div>
        <div style={row}>
          {!limits && <>
            <label>Baseline<Input type="number" aria-label="Comparison baseline" value={base} onChange={e => setBase(e.target.value)} /></label>
            <label>Goal<SelectField aria-label="Comparison goal" value={direction} onChange={e => setDirection(e.target.value)}>
              <option value="up">Increase</option><option value="down">Decrease</option><option value="hold">Hold</option>
            </SelectField></label>
          </>}
          <label>{limits ? "Cost" : "Cost limit"} (USD)
            <Input type="number" min="0" value={cost} onChange={e => setCost(e.target.value)} /></label>
          <label>{limits ? "Service" : "Service limit"} (seconds)
            <Input type="number" min="0" value={time} onChange={e => setTime(e.target.value)} /></label>
          {limits && <label>Evidence<Input value={evidence} maxLength={500} onChange={e => setEvidence(e.target.value)} /></label>}
          <Button size="xs" disabled={busy || !canSave} onClick={() => save({
            decision, cost: Number(cost), seconds: Number(time),
            ...(limits ? { kind: "usage", outcome, evidence } : { kind: "limits", baseline: Number(base), direction }),
          })}>{limits ? "Record usage" : "Record limits"}</Button>
        </div>
      </>}
    </>}
  </div>;
}

export function MissionDiscussion({ m, refresh }: { m: MissionDetail; refresh: unknown }) {
  const load = useLoad(() => missionDiscussion(m.id), [m.id, refresh]);
  return <Gate load={load} what="mission discussion">{data =>
    <Thread key={m.id} m={m} data={data} loading={load.loading} reload={load.reload} />
  }</Gate>;
}

function Thread({ m, data, loading, reload }: {
  m: MissionDetail; data: Awaited<ReturnType<typeof missionDiscussion>>; loading: boolean; reload: () => void;
}) {
  // A thread refresh can resolve a newer mission than the one open in the reader.
  // Never rebind an in-progress message or comparison to its new audience token.
  const [audience] = useState(data.audience);
  const [text, edit] = useState("");
  const [channel, select] = useState("General");
  const [draft, setDraft] = useState("");
  const active = channel || draft.trim();
  const validChannel = /^[\p{L}\p{N}_][\p{L}\p{N}_ .-]{0,47}$/u.test(active);
  function chooseChannel(value: string) {
    select(value);
    setDraft("");
    setError("");
  }
  async function send(data: object) {
    if (validChannel && await save({ ...data, channel: active })) {
      chooseChannel(active);
      return true;
    }
    return false;
  }
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const busy = pending || loading;
  if (data.audience !== audience) return <Section label="Mission thread">
    <div role="alert">Mission or audience changed. Review the latest mission before posting.</div>
    {text && <p className="break-words">Unsent draft · {text}</p>}
    <Button size="xs" onClick={() => window.location.reload()}>Reload mission and discard drafts</Button>
  </Section>;
  async function save(data: object) {
    setPending(true); setError("");
    try {
      await postDiscussion(m.id, audience, data);
      reload(); return true;
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); return false; }
    finally { setPending(false); }
  }
  return <>
    <Section label="Mission thread" action={<Button variant="ghost" size="xs" disabled={busy} onClick={() => { setError(""); reload(); }}>Refresh thread</Button>}>
      <div className="aug-fs-sm" data-testid="mission-thread" style={{ display: "grid", gap: 8, overflowWrap: "anywhere" }}>
        <div>Record · From {data.by} · Audience {data.members.join(", ")} · Messages cannot approve actions.</div>
        {data.limited && <div>Some records may be outside the scan limit.</div>}
        <div style={row}>
          <SelectField aria-label="Mission channel" disabled={busy || !!text} value={channel} onChange={e => chooseChannel(e.target.value)}>
            {[...new Set(["General", ...data.posts.map(p => p.channel || "General"), active])].filter(Boolean)
              .map(name => <option key={name} value={name}># {name}</option>)}
            <option value="">New channel…</option>
          </SelectField>
          {!channel && <Input aria-label="Channel name" placeholder="Channel name" maxLength={48}
            disabled={busy} value={draft} onChange={e => setDraft(e.target.value)} />}
          {!channel && draft && !validChannel && <span role="alert">Start with a letter or number. Use spaces, periods, hyphens or underscores.</span>}
        </div>
        {data.posts.filter(p => (p.channel || "General") === active).map(p => <div className="aug-item" key={p.id}>
          <div><strong>{p.sender}</strong>{p.by !== p.sender && <> · requested by {p.by}</>}
            {" · "}{formatTimestamp(p.at)} · <a href={`/?tab=missions&id=${encodeURIComponent(p.ref)}`}>Mission v{p.revision}</a></div>
          <div>{p.text}</div>
        </div>)}
        <div style={row}>
          <Input style={{ flex: 1 }} aria-label="Mission message" disabled={pending} placeholder="Write to mission participants"
            maxLength={2000} value={text} onChange={e => edit(e.target.value)} />
          <Button size="xs" disabled={busy || !validChannel || !text.trim()} onClick={async () => {
            if (await send({ kind: "message", text })) edit("");
          }}>Post message</Button>
          <Button variant="outline" size="xs" disabled={busy || !validChannel} onClick={() => send({ kind: "status" })}>Ask agent for status</Button>
        </div>
      </div>
    </Section>
    {error && <div role="alert">{error}</div>}
    <Section label="Outcome evaluation" meta="Compared with recorded limits">
      {!data.comparisons.length && <div className="aug-fs-sm">Unknown · Link a decision to compare its result.</div>}
      {data.comparisons.map(item => <Comparison key={item.decision + (item.limits?.id ?? "")}
        item={item} m={m} busy={busy} save={save} />)}
    </Section>
  </>;
}

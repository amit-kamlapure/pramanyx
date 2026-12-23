"use client";

import { useState } from "react";
import { declareDecision, linkMissionInquiry, listInquiries, missionHistory, missionReviews, runMissionReview, verdictWords, type MissionDetail } from "@/lib/record";
import { Gate, Section, useLoad } from "@/components/record/kit";
import { MissionDiscussion } from "./MissionDiscussion";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";

export function MissionHistory({ m, inquiry, decision, changed }: {
  m: MissionDetail; inquiry: (id: string) => void; decision: (id: string) => void; changed: () => void;
}) {
  const [editing, edit] = useState(false);
  const [review, pick] = useState("");
  const reviews = useLoad(() => editing ? missionReviews() : Promise.resolve({ items: [], withheld: false }), [editing]);
  const [source, select] = useState("");
  const [chosen, choose] = useState("");
  const [reviewOn, schedule] = useState("");
  const [run, cite] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const history = useLoad(() => missionHistory(m.id), [m.id]);
  const connection = m.scope.connections[0];
  const options = useLoad(() => editing ? listInquiries({ connection_id: connection, limit: 500 }) : Promise.resolve([]),
    [editing, connection]);
  async function save(fn: () => Promise<unknown>) {
    setBusy(true); setError("");
    try {
      await fn(); history.reload(); changed(); options.reload(); select(""); cite(""); choose("");
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }
  return <>
  <Section label="Mission history" meta={m.key} action={<Button size="xs" variant="outline"
    onClick={() => edit(!editing)}>{editing ? "Close" : "Link work"}</Button>}>
    <Gate load={history} what="mission history">{({ events, limited }) => <>
      {editing && <div style={{ display: "grid", gap: 8 }}>
        <Gate load={reviews} what="Catalog reviews">{data => <>
          <SelectField aria-label="Catalog review" value={review} onChange={e => pick(e.target.value)}>
            <option value="">Choose a Business Fabric review</option>
            {data.items.map(i => <option key={i.id} value={i.id}>{i.name}</option>)}
          </SelectField>
          {data.withheld && <span>Some reviews are withheld.</span>}
          <div><Button size="xs" disabled={!review || busy}
            onClick={() => save(() => runMissionReview(m.id, review))}>Run review and link inquiry</Button></div>
        </>}</Gate>
        <Gate load={options} what="inquiries">{rows => <>
          <SelectField aria-label="Inquiry to link" value={source} onChange={e => select(e.target.value)}>
            <option value="">Choose an unlinked inquiry</option>
            {rows.filter(q => !q.extra.mission && !q.opened_by.startsWith("mission:")).map(q =>
              <option key={q.id} value={q.id}>{q.question} · {q.id}</option>)}
          </SelectField>
          <div><Button size="xs" disabled={!source || busy}
            onClick={() => save(() => linkMissionInquiry(m.id, source))}>Link inquiry</Button></div>
        </>}</Gate>
        <SelectField aria-label="Decision source" value={run} onChange={e => cite(e.target.value)}>
          <option value="">Decision on this mission</option>
          {events.filter(e => e.kind === "run").map(e => <option key={e.id} value={e.id}>Cite run {e.id}</option>)}
        </SelectField>
        <Input aria-label="Decision taken" placeholder={`What did you decide about ${m.name}?`} value={chosen}
          onChange={e => choose(e.target.value)} />
        <label>Review on <Input aria-label="Review on" type="date" value={reviewOn}
          onChange={e => schedule(e.target.value)} /></label>
        <div><Button size="xs" disabled={busy || !chosen.trim()} onClick={() => save(() => declareDecision({
          question: m.name, chosen, objective: m.key, connection_id: connection, run_id: run, review_on: reviewOn,
        }))}>Record decision</Button></div>
        {error && <div role="alert">{error}</div>}
      </div>}
      {limited && <div>Some history is withheld or outside the scan limit.</div>}
      {[...events].sort((a, b) => {
        const day = (a.at || "~").slice(0, 10).localeCompare((b.at || "~").slice(0, 10));
        return day || Number(a.kind === "outcome") - Number(b.kind === "outcome");
      }).map(e => <div className="aug-item aug-fs-sm" key={[e.kind, e.id, e.parent].join("/")}
        style={{ display: "flex", flexDirection: "row", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
        <span>
        {e.at ? e.at.slice(0, 10) : "Undated"} · {e.kind} <strong>{e.id}</strong> · {e.kind === "outcome" ? verdictWords(e.status) : e.status}
        {e.parent && <> · linked to {e.parent}</>}
        {e.measured_for && e.measured_for !== e.parent && <> · measured against version {e.measured_for}</>}
        </span>
        {e.kind === "inquiry" && <Button size="xs" variant="link" onClick={() => inquiry(e.id)}>Open inquiry</Button>}
        {e.kind === "decision" && <Button size="xs" variant="link" onClick={() => decision(e.id)}>Open decision</Button>}
      </div>)}
    </>}</Gate>
  </Section>
  {history.data && <MissionDiscussion key={m.id} m={m} refresh={history.data} />}
  </>;
}

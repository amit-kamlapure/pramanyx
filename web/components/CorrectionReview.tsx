"use client";

import { useState } from "react";
import { createAgentGolden, listUserAgents, type MyVerdict, type UserAgent } from "@/lib/api";
import { useExperience } from "@/lib/profiles";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { AddToEvalSuite } from "./AddToEvalSuite";

export function CorrectionReview({correction:c}: {correction: MyVerdict}) {
  const access = useExperience();
  const [agents, setAgents] = useState<UserAgent[]>([]);
  const [question, setQuestion] = useState("");
  const [id, select] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const [added, done] = useState("");
  const agent = agents.find(a => a.id === id);
  const canPropose = access.allows("agentic-ops") && access.canWrite;
  async function submit() {
    if (!agent || busy || !question.trim() || !canPropose) return;
    setBusy(true);
    fail("");
    try {
      await createAgentGolden(agent.id, {question:question.trim(), reference_sql:c.corrected_sql,
        correction:{verdict_id:c.id, connection_id:c.connection_id, revision:agent.config_rev}});
      done(agent.name);
    } catch {
      fail("Couldn’t add this case. Refresh and review the correction and agent version.");
    } finally { setBusy(false); }
  }
  return <details onToggle={e => {
    if (e.currentTarget.open && canPropose && !added) {
      void listUserAgents().then(rows => setAgents(rows.filter(a => a.connection_id === c.connection_id)))
        .catch(() => fail("Couldn’t load agents for this source."));
    }
  }}>
    <summary>Test this correction</summary>
    <p>Review the question and SQL before sharing them with reviewers for this source.</p>
    <Input aria-label="Question to test" placeholder="Which question should this answer?" value={question}
      onChange={e => setQuestion(e.target.value)} disabled={busy || !!added}/>
    <pre style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere"}}>{c.corrected_sql}</pre>
    {added ? <p role="status">Proposed for {added}. Certify in Agent Ops and rerun evaluation before relying on this result.</p>
      : canPropose && agents.length > 0 && <>
        <SelectField aria-label="Agent to test" value={id} onChange={e => select(e.target.value)} disabled={busy}>
          <option value="">Choose an agent</option>
          {agents.map(a => <option key={a.id} value={a.id}>{a.name} · {a.config_rev.slice(0,8)}</option>)}
        </SelectField>
        <Button size="xs" onClick={submit} disabled={!agent || !question.trim() || busy}>Propose release test</Button>
      </>}
    {access.allows("evals") && !!question.trim() &&
      <AddToEvalSuite connectionId={c.connection_id} sql={c.corrected_sql} question={question.trim()} correctionId={c.id}/>}
    {error && <p role="alert">{error}</p>}
  </details>;
}

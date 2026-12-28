"use client";

import { useState } from "react";
import { getDecision, type DecisionDetail } from "@/lib/record";
import { Button } from "@/components/ui/button";
import { formatTimestamp } from "@/lib/format";
import { useReaderWorkspace } from "@/lib/useReaderWorkspace";
import { FormDialog } from "@/components/ui/dialog";
import { DecisionLineage } from "./DecisionLineage";
import { isCorrectedOutcome, originalMeasurementId, OutcomeEvidence } from "./OutcomeEvidence";

// Portable references contain no evidence or access tokens. Compare the stable
// business record only. Invite addresses and reader-specific integrations vary.
async function reference(d: DecisionDetail) {
  const values = [d.id, d.key, d.version, d.connection_id, d.question, d.chosen, d.options,
    d.recorded_at, d.decided_by, d.decided_at, d.relied_on, d.dissent, d.expectation_claim,
    d.extra.approvals, d.extra.amendments, d.outcome_record, d.reopened_by, d.superseded_by];
  const bytes = new TextEncoder().encode(JSON.stringify(values));
  const hashBytes = await crypto.subtle.digest("SHA-256", bytes);
  return { format: "decision-reference-v1", id: d.id, version: d.version,
    fingerprint: Array.from(new Uint8Array(hashBytes), b => b.toString(16).padStart(2, "0")).join("") };
}

export function DecisionReview({ decision: d, source, band }: {
  decision: DecisionDetail; source: string; band: string;
}) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const option = d.options.find(o => o.id === d.chosen || o.description === d.chosen);
  const approvals = Array.isArray(d.extra.approvals) ? d.extra.approvals : [];
  const changes = Array.isArray(d.extra.amendments) ? d.extra.amendments : [];
  const workspace = useReaderWorkspace();
  const corrected = isCorrectedOutcome(d);
  const measured = d.outcome_record?.extra?.measurement_scope && d.outcome_record.baseline != null;
  const originalId = originalMeasurementId(d);
  const scope = JSON.stringify([d.id, workspace, originalId]);
  async function save() {
    setBusy(true);
    try {
      const ref = await reference(d);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([JSON.stringify(ref)], { type: "application/json" }));
      link.download = "decision-" + d.id + "-v" + d.version + ".json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      setStatus("Reference saved. Readers need their own access.");
    } catch { setStatus("Cannot save this reference. Check your secure connection."); }
    finally { setBusy(false); }
  }
  async function verify(file: File) {
    setBusy(true);
    setStatus("Checking the record…");
    try {
      if (file.size > 2048) throw Error();
      const ref = JSON.parse(await file.text());
      if (ref.format !== "decision-reference-v1" || ref.id !== d.id || ref.version !== d.version) throw Error();
      const current = await reference(await getDecision(d.id));
      const shown = await reference(d);
      setStatus(current.fingerprint === ref.fingerprint && shown.fingerprint === ref.fingerprint
        ? "Reference matches the current record." : "Record changed. Review the latest revision.");
    } catch { setStatus("Unable to verify. Check this decision, version and access."); }
    finally { setBusy(false); }
  }
  return <>
    <Button variant="outline" size="xs" onClick={() => { setStatus(""); setOpen(true); }}>Review evidence</Button>
    {!open && corrected && d.reopened_by && !d.superseded_by && workspace !== null &&
      <OutcomeEvidence key={scope} id={d.id} compact />}
    <FormDialog title="Review evidence" width={640} open={open} onOpenChange={setOpen}>
      <section aria-label="Decision evidence" className="grid gap-3 aug-fs-sm" style={{ overflowWrap: "anywhere" }}>
        <div>{source} · v{d.version} · {formatTimestamp(d.recorded_at)}</div>
        <strong>{d.question}</strong>
        <div>{option?.description || d.chosen}</div>
        <div>Expected · {band || "No target recorded"}</div>
        {corrected || measured ? open && (workspace === null
          ? <span role="alert">Sign in again to compare outcomes.</span>
          : <OutcomeEvidence key={scope} id={d.id} originalReason={d.outcome_record?.why}
              originalId={originalId} />) : <>
          <div>Actual · {d.outcome_record?.actual ?? "No value recorded"} {d.expectation?.statement.unit}</div>
          {d.outcome_record?.why && <div>{d.outcome_record.why}</div>}
        </>}
        {d.dissent.map((s,i) => <div key={i}>Challenge · {s.why}</div>)}
        {open && d.connection_id && <DecisionLineage key={d.id} id={d.id} />}
        <details>
          <summary>Record history</summary>
          <div className="grid gap-2 mt-2">
            <div>Evidence · {d.expectation_claim || "No expectation linked"} {d.relied_on.join(", ")}</div>
            <div>Decision · {d.decided_by || d.owner || "Unassigned"} · {formatTimestamp(d.decided_at)}</div>
            <div>Approvals · {approvals.length ? approvals.map(a => [a.by,a.at].filter(Boolean).join(" · ")).join(", ") : "None recorded"}</div>
            <div>Corrections · {changes.length ? changes.map(a => [a.what,a.at].filter(Boolean).join(" · ")).join(", ") : "No amendments recorded"}</div>
            {d.superseded_by && <div>Replaced by · {d.superseded_by}</div>}
            <div>Option cost · {option?.cost || "Unknown"}</div>
            <div>Outcome · {d.outcome_record?.id || "Pending"}</div>
          </div>
        </details>
        <div className="flex items-center flex-wrap gap-2">
          <Button size="xs" variant="secondary" disabled={busy} onClick={save}>Save reference</Button>
          <label>Check reference <input type="file" aria-label="Check reference" accept=".json" disabled={busy}
            style={{maxWidth:"100%"}} onChange={e => {
              const file = e.currentTarget.files?.[0];
              e.currentTarget.value = "";
              if (file) void verify(file);
            }} /></label>
        </div>
        <small>Compares the recorded fields. A reference grants no access and does not verify authorship.</small>
        <span role="status">{status}</span>
      </section>
    </FormDialog>
  </>;
}

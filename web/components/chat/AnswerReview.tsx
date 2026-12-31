"use client";

import { useEffect, useRef, useState } from "react";
import { Button, menuRowStyle } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { reviewComparison, type ComparisonReview } from "@/lib/api";

export function AnswerReview({run, corrected, onDismiss}: {run:string; corrected:boolean; onDismiss?:()=>void}) {
  const [open, show] = useState(false);
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [view, update] = useState<ComparisonReview>({});
  const [channel, choose] = useState("");
  const [saving, method] = useState(false);
  async function submit(action: Parameters<typeof reviewComparison>[1]) {
    if (busy) return;
    wait(true);
    fail("");
    try {
      const result = await reviewComparison(run, action, channel,
        action==="draft" ? view.revision : action==="share" ? view.review_key : undefined);
      update(old=>({...old,...result}));
    } catch (e) {
      update(old=>({...old, review_key:undefined,manual:undefined,scheduled:undefined}));
      fail(e instanceof Error ? e.message : "Reopen the review to check access.");
    } finally { wait(false); }
  }
  function start(save:boolean) {
    choose(""); update({}); method(save); show(true); void submit("inspect");
  }
  // An explicit request during the run opens a read-only preview only once.
  const requested = useRef(false);
  useEffect(() => {
    if (onDismiss && !requested.current) {
      requested.current = true;
      start(false);
    }
  }, [onDismiss]);
  const {draft,snapshot} = view;
  return <>
    {!onDismiss && <Button variant="ghost" style={menuRowStyle} size="xs" disabled={busy} onClick={()=>start(false)}>Review sharing</Button>}
    {corrected && <Button variant="ghost" style={menuRowStyle} size="xs" disabled={busy} onClick={()=>start(true)}>Save this method</Button>}
    {open && <Dialog open onOpenChange={next => { show(next); if (!next) onDismiss?.(); }}><DialogContent maxWidth="540px" aria-describedby={undefined}>
      <DialogTitle>{saving ? "Review method" : "Review a Collab snapshot"}</DialogTitle>
      <div className="flex flex-col gap-3 aug-fs-sm">
        {error && <p role="alert">{error}</p>}
        {busy && <p role="status">Checking the answer and access…</p>}
        {snapshot && <>
          <p>{view.text}</p>
          <table><tbody>{snapshot.rows.map(([period,rate])=><tr key={String(period)}>
            <td>{String(period)}</td><td>{String(rate)}%</td></tr>)}</tbody></table>
          {snapshot.warnings.map(w=><p key={w}>{w}</p>)}
          <span>Revision {snapshot.revision} · Receipt {snapshot.versions?.receipt}</span>
          {saving ? draft ? <section>
            <strong>Saved as an inactive draft</strong>
            <p>{draft.metric} · {draft.dimension} · {draft.operation}</p>
            <p>Inputs · {draft.parameters.join(", ")}</p>
            <p>Verified example · {draft.example.rates.join("% → ")}%</p>
            <p>Workflow Studio check · {draft.studio_rule.goal} · {draft.evaluation.flagged ? "Flagged" : "Clear"}</p>
          </section> : <>
            <p>Save the metric, filter dimension and verified example. Dates and the exclusion become inputs. The draft stays inactive.</p>
            <Button disabled={busy || !view.can_save} onClick={()=>void submit("draft")}>Evaluate and save draft</Button>
          </> : view.post ? <p role="status">Shared once in Collab.</p> : <>
            <p>Only the snapshot above goes to the selected channel. Everyone with access to that channel can read it.</p>
            <SelectField aria-label="Team channel" value={channel} disabled={busy} onChange={e=>{
              choose(e.target.value); update({...view,review_key:undefined,manual:undefined,scheduled:undefined});
            }}>
              <option value="">Choose a team channel</option>
              {view.channels?.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
            </SelectField>
            <Button variant="outline" disabled={busy || !channel} onClick={()=>void submit("preview")}>Preview as scheduled</Button>
            {[view.manual,view.scheduled].map(d=>d && <div key={d.trigger}>
              <strong>{d.trigger==="weekly" ? "Weekly" : "Manual"} · {d.allowed ? "Allowed" : d.requires_approval ? "Approval required" : "Held"}</strong>
              <p>{d.actor} → {d.recipient} · {d.delegator || "No delegate"}</p>
              <p>{d.rule} · Requires write and export access. {d.reason}</p>
            </div>)}
            {view.review_key && <><span>Preview only. No schedule will be created.</span>
              <Button disabled={busy || !view.manual?.allowed} onClick={()=>void submit("share")}>Share snapshot now</Button></>}
          </>}
        </>}
      </div>
    </DialogContent></Dialog>}
  </>;
}

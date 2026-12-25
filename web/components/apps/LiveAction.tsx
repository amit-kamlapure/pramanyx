"use client";

import { getAppRequest, type StagedProposal } from "@/lib/api";
import { useExperience } from "@/lib/profiles";
import { withUniqueKeys } from "@/lib/listKeys";
import { useCallback, useEffect, useRef, useState } from "react";
import { getDeclaredActions, getObjectPage, runOrPropose, type DeclaredAction } from "@/lib/objects";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import styles from "./LiveData.module.css";

type Review = { params: Record<string,string>; expected: Record<string,number>; objects: string[] };

export function LiveAction({ appId, id, connectionId, title, onRun }: {
  appId?: string; id: string; connectionId: string; title: string; onRun: () => void;
}) {
  const [action,setAction] = useState<DeclaredAction>();
  const [params,setParams] = useState<Record<string,string>>({});
  const [message,setMessage] = useState("");
  const [review,setReview] = useState<Review>();
  const [busy,setBusy] = useState(false);
  const lock = useRef(false);
  const {scope} = useExperience();
  const key = appId && scope ? JSON.stringify(["app-proposal",scope,appId,connectionId,id]) : "";
  const [tracking, track] = useState<{key:string; row:StagedProposal | null}>();
  const [failure, fail] = useState("");
  const [attempt, retry] = useState(0);
  const proposal = tracking?.key === key ? tracking.row : null;
  const ref = proposal?.id;
  const refresh = useRef(onRun);
  useEffect(() => { refresh.current = onRun; }, [onRun]);
  useEffect(() => {
    if (!key || !appId) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const readStatus = async () => {
      try {
        const row = await getAppRequest(connectionId,appId,id);
        if (!live) return;
        fail("");
        track({key,row});
        if (!row) return;
        if (row.status === "executed") refresh.current();
        if (["executed","rejected","expired","superseded","failed"].includes(row.status)) return;
      } catch {
        if (!live) return;
        fail("I couldn’t verify the previous request. Check Inbox before trying again.");
      }
      timer = setTimeout(readStatus, 10000);
    };
    void readStatus();
    return () => { live = false; clearTimeout(timer); };
  }, [key,appId,connectionId,id,attempt]);
  const waiting = !!appId && (!key || tracking?.key !== key || !!failure ||
    !!proposal && ["uncertain","pending","accepted","approval_required"].includes(proposal.status));
  const read = useCallback(async () => {
    const all = await getDeclaredActions(connectionId);
    const a = Object.hasOwn(all,id) && all[id];
    if (!a || a.kind === "query") throw new Error("This write action is unavailable on this connection.");
    return a;
  }, [id, connectionId]);
  useEffect(() => {
    let live = true;
    read().then(a => { if (live) setAction(a); }, e => { if (live) setMessage(String(e)); });
    return () => { live = false; };
  }, [read]);
  async function submit() {
    if (lock.current || !action || waiting) return;
    lock.current = true; setBusy(true); setMessage("");
    try {
      const current = await read();
      if (JSON.stringify(current) !== JSON.stringify(action)) {
        setAction(current); setParams({}); setReview(undefined);
        setMessage("This action changed. Review its new definition before continuing.");
        return;
      }
      if (!review) {
        const plan: Review = { params:{}, expected:{}, objects:[] };
        for (const p of action.params) {
          const v = params[p.name]?.trim() || p.default_value;
          if (!v) {
            if (p.required) throw new Error("Enter " + (p.display_name || p.name));
            continue;
          }
          plan.params[p.name] = v;
          if (p.kind !== "object") continue;
          const obj = await getObjectPage(p.object_type,v,connectionId);
          if (obj.path !== "object") throw new Error(obj.path === "refused" ? obj.refused : obj.detail);
          plan.objects.push(obj.type_name + " · " + (obj.title || obj.pk) + " · " + obj.pk);
          for (const edit of action.edits ?? []) if (edit.object === p.name) {
            plan.expected[edit.property] = obj.properties.find(f => f.name.toLowerCase() === edit.property.toLowerCase())?.overlay?.version ?? 0;
          }
        }
        setReview(plan);
        return;
      }
      setReview(undefined);
      const out = await runOrPropose(id, review.params, connectionId, undefined, "From app " + title + (appId ? " [" + appId + "]" : ""),
        Object.keys(review.expected).length ? review.expected : undefined, appId);
      if (out.status === "refused") setMessage(out.message);
      else if (out.status === "proposed") {
        if (key) {
          track(undefined);
          retry(n => n + 1);
        } else setMessage("Awaiting approval in Inbox · " + out.inbox_id);
        setParams({});
      } else {
        setMessage("Action ran" + (out.verification ? " · Check " + out.verification.status + " " + (out.verification.why || "") : " · No verification reported"));
        setParams({}); onRun();
      }
    } catch (e) {
      if (key && review) {
        track(undefined);
        retry(n => n + 1);
      }
      setMessage((review ? "Outcome unconfirmed. Review the execution in Security & Audit before retrying. " : "") + String(e)); }
    finally { lock.current = false; setBusy(false); }
  }
  return <section className={styles.panel} aria-label="Governed action">
    {action && <>
      <div className={styles.line}><strong>{action.display_name || id}</strong>
        <span>{action.kind === "annotate" ? "Pramanyx annotation" : "Connected action"} · {action.risk} risk</span></div>
      <span>{action.description}</span>
      {review ? <>
        {review.objects.map((v,i) => <strong key={i}>{v}</strong>)}
        {Object.entries(review.params).map(([k,v]) => <span key={k}>{k} → {v}</span>)}
      </> : <div className={styles.grid}>{withUniqueKeys(action.params, item => item.name).map(([key, p]) => <label key={key}>
        {p.display_name || p.name}{p.kind === "object" ? " · " + p.object_type + " ID" : ""}
        <Input disabled={busy} placeholder={p.default_value ?? p.description} value={params[p.name] ?? ""}
          onChange={e => setParams({...params,[p.name]:e.target.value})} /></label>)}</div>}
      <div className={styles.line}>
        {review && <Button size="xs" disabled={busy} onClick={() => setReview(undefined)}>Back</Button>}
        <Button key={review ? "confirm" : "review"} size="xs" disabled={busy || waiting} onClick={submit}>{busy ? "Checking…" : review ? "Confirm action" : "Review action"}</Button>
      </div>
    </>}
    {failure && <div role="alert">{failure} <Button size="xs" onClick={() => retry(n => n + 1)}>Check again</Button></div>}
    {ref && <div role="status">
      <a href="/?tab=inbox" target="_blank" rel="noreferrer">Request {ref}</a> · {proposal
        ? proposal.status.replaceAll("_"," ") : "Checking approval status…"}
      {proposal && Object.entries(proposal.params).map(([k,v]) => <span key={k}> · {k} → {String(v)}</span>)}
      {proposal?.status === "executed" && <span> · Verification {String(proposal.detail?.execution_check || "not reported").replaceAll("_"," ")}</span>}
      {proposal?.status_message && <p>{proposal.status_message}</p>}
      {proposal?.status === "uncertain" && <p>Confirm the outcome before trying again.</p>}
    </div>}
    {message && <div role="status">{message}</div>}
  </section>;
}

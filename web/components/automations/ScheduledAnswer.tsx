"use client";

import { useEffect, useState } from "react";
import type { AutomationRun, EffectOutcome } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { formatPreciseNumber, formatTimestamp } from "@/lib/format";
import { AnswerComparison } from "../AnswerComparison";

function receipt(step: EffectOutcome) {
  const id = step.data?.receipt_id;
  return step.status === "executed" && typeof id === "string" && id ? id : undefined;
}

// A repeated step or fan-out has no unique predecessor. Never pair on label alone.
export function previousReceipt(runs: AutomationRun[], run: AutomationRun, step: EffectOutcome) {
  const same = (e: EffectOutcome) => e.kind === "metric_value" && e.target === step.target
    && e.data?.schema === step.data?.schema && e.data?.unit === step.data?.unit;
  if (!receipt(step) || step.fan_count || run.effects.filter(same).length !== 1) return;
  for (const older of runs.slice(runs.indexOf(run) + 1)) {
    if (older.automation_id !== run.automation_id || older.conn_id !== run.conn_id) continue;
    const matches = older.effects.filter(same);
    if (!matches.length) continue;
    if (matches.length !== 1 || matches[0].fan_count) return;
    const id = receipt(matches[0]);
    if (id && id !== receipt(step)) return id;
  }
}

const outward = new Set(["notify", "brief", "agent_alert", "slack_post", "email"]);
export function DeliveryStatus({ run }: { run: AutomationRun }) {
  if (run.outcome==="gated") return null;
  const sends = run.effects.filter(e => outward.has(e.kind));
  const reads = run.effects.filter(e => e.kind === "metric_value" || e.kind === "investigate");
  if (!reads.length && !sends.length) return null;
  return <div className="aug-fs-xs" style={{ color: "var(--t2)", marginTop: 6 }}>
    {formatTimestamp(run.started_at)} · {sends.length ? "Delivery evidence" : "No delivery step recorded"}
    {reads.filter(r=>r.kind==="metric_value").map((r,i)=><span key={i}>
      {" · "}{r.attempts} {r.attempts===1?"attempt":"attempts"}
    </span>)}
    {sends.map((s,i)=>{
      const post=s.kind==="slack_post" && s.status==="executed" && typeof s.data?.ts==="string" && s.data.ts;
      return <div key={i}>{s.kind} · {post ? (s.data?.reused_post ? "Existing post reused" : "Post accepted") :
        s.status==="executed" ? "Step completed · delivery unconfirmed" : s.status.replaceAll("_"," ")}
        {s.attempts>1 && " · "+s.attempts+" attempts"}
        {post&&<div>Slack reference · {String(s.data?.channel||"")} / {post}</div>}
        {s.status!=="executed"&&s.message&&<div>{s.message}</div>}
      </div>
    })}
  </div>;
}

type Evidence = { id: string; plan_id?: string; source_version?: string; snapshot_reason?: string;
  headline?: string; sql?: string; value?: string | null; version?: number };

function Receipt({ id, plan, run }: { id: string; plan: string; run: AutomationRun }) {
  const [item, setItem] = useState<Evidence | null>();
  useEffect(() => {
    const controller = new AbortController();
    fetch(getApiBase() + "/answer-comparisons?" + new URLSearchParams({ q: id }),
      { cache: "no-store", signal: controller.signal })
      .then(res => res.ok ? res.json() : null)
      .then(data => {
        if (!controller.signal.aborted) setItem(data?.items?.find((a: Evidence) => a.id === id && a.plan_id === plan) ?? null);
      })
      .catch(() => { if (!controller.signal.aborted) setItem(null); });
    return () => controller.abort();
  }, [id, plan]);
  if (!item) return <p role="status">{item === null ? "Receipt unavailable in this workspace or access scope." : "Loading receipt…"}</p>;
  return <div className="aug-fs-sm" style={{ overflowWrap: "anywhere", marginTop: 8 }}>
    <div>Approved definition v{item.version} · Receipt {id}</div>
    <pre style={{ whiteSpace: "pre-wrap", margin: "6px 0" }}>{item.sql}</pre>
    <div>{item.source_version ? "Source version " + item.source_version.slice(0, 12) : item.snapshot_reason || "No frozen source recorded"}</div>
    <details className="aug-fs-xs" style={{ color: "var(--t2)" }}>
      <summary style={{cursor: "pointer"}}>Run and plan IDs</summary>
      <div>Run {run.id}</div><div>Plan {plan}</div>
    </details>
  </div>;
}

export function ScheduledAnswer({ step, run, previousId }: {
  step: EffectOutcome; run: AutomationRun; previousId?: string;
}) {
  const id = receipt(step);
  const plan = String(step.data?.plan_id || "");
  const [open, setOpen] = useState(false);
  if (!id || !plan) return <div className="aug-fs-sm">
    {step.target} · {step.status} · {step.message} · No answer receipt
  </div>;
  const value = step.data?.value;
  return <section aria-label="Scheduled answer" style={{ borderTop: "1px solid var(--b1)", paddingTop: 8 }}>
    <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
      <strong>{String(step.data?.label || step.target)}</strong>
      <strong className="aug-fs-lg" style={{ fontVariantNumeric: "tabular-nums" }}>
        {typeof value === "number" ? formatPreciseNumber(value, {maximumSignificantDigits: 16}) : String(value ?? "No value")} {String(step.data?.unit || "")}
      </strong>
      <span className="aug-fs-sm">{step.data?.schema && step.data.schema !== "*" ? String(step.data.schema) : "Connection default"}</span>
      <span style={{ flex: 1 }} />
      {previousId && <AnswerComparison initialId={id} previousId={previousId} />}
      <AnswerComparison initialId={id} />
    </div>
    <details onToggle={e => setOpen(e.currentTarget.open)}>
      <summary className="aug-fs-sm" style={{ cursor: "pointer" }}>Why this number? · Plan {plan.slice(0, 12)}</summary>
      {open && <Receipt key={id} id={id} plan={plan} run={run} />}
    </details>
  </section>;
}

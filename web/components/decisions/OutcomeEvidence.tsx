"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { getApiBase } from "@/lib/config";
import { formatTableNumber } from "@/lib/format";
import type { DecisionDetail } from "@/lib/record";

type Evidence = {
  owner: string; review_on: string; metric: string; unit: string; window: string;
  can_recheck?: boolean; baseline: number; review: "history" | "pending" | "opened";
  versions: {
    id: string; version: number; measured_on: string; actual: number;
    against: string; receipt: string | null;
  }[];
};

type Result = Evidence | Pick<Evidence, "review"> | {
  review: "history"; recorded: { actual: number; unit: string; why: string };
};

export function isCorrectedOutcome(d: DecisionDetail) {
  return "previous_outcome" in (d.outcome_record?.extra ?? {}) ||
    (!!d.outcome && Array.isArray(d.extra.reopened) && d.extra.reopened.some(event => event?.outcome === d.outcome));
}

export function originalMeasurementId(d: DecisionDetail) {
  const record = d.outcome_record;
  if (!d.outcome || record?.id !== d.outcome || !record.extra?.measurement_scope ||
      record.baseline == null || record.actual == null || d.reopened_by || isCorrectedOutcome(d)) return;
  return record.id;
}

async function read(id: string, action: "status" | "compare" | "open", signal?: AbortSignal, originalId?: string): Promise<Result> {
  const decisionUrl = `${getApiBase()}/record/decisions/${encodeURIComponent(id)}`;
  const path = action === "open" ? "/open" : action === "status" ? "?status_only=true" : "";
  const response = await fetch(decisionUrl + "/outcome" + path, {
    method: action === "open" ? "POST" : "GET", cache: "no-store", signal,
  });
  // A private comparison can be unavailable to a reader of the original decision.
  // Reauthorize the exact record and use only the fields returned by that fresh read.
  if (response.status === 404 && action === "compare" && originalId && !signal?.aborted) {
    const detail = await fetch(decisionUrl, { method: "GET", cache: "no-store", signal });
    if (!detail.ok) throw new Error();
    const current: DecisionDetail = await detail.json();
    const record = current.outcome_record;
    if (current.id !== id || originalMeasurementId(current) !== originalId || record?.actual == null) throw new Error();
    return { review: "history", recorded: {
      actual: record.actual, unit: current.expectation?.statement.unit ?? "", why: record.why,
    } };
  }
  if (!response.ok) throw new Error();
  return response.json();
}

/** Remounted on each dialog opening, decision change or workspace switch. */
export function OutcomeEvidence({ id, compact = false, originalReason, originalId }: {
  id: string; compact?: boolean; originalReason?: string; originalId?: string;
}) {
  const [data, setData] = useState<Result>();
  const [failed, setFailed] = useState(false);
  const [checking, setChecking] = useState(false);
  const [unchanged, setUnchanged] = useState(false);
  const [revision, setRevision] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    read(id, compact ? "status" : "compare", controller.signal, originalId).then(result => {
      if (!controller.signal.aborted) setData(result);
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [id, compact, attempt, originalId]);

  async function openReview() {
    setData(undefined);
    try { setData(await read(id, "open")); }
    catch { setFailed(true); }
  }

  async function recheck() {
    setChecking(true);
    setUnchanged(false);
    try {
      const response = await fetch(`${getApiBase()}/record/decisions/${encodeURIComponent(id)}/outcome/recheck`, {
        method: "POST", cache: "no-store",
      });
      if (!response.ok) throw new Error();
      const result = await response.json();
      if (result.changed === true && result.decision_id && result.decision_id !== id) {
        const url = new URL(window.location.href);
        url.searchParams.set("tab", "record");
        url.searchParams.set("layer", "decisions");
        url.searchParams.set("id", result.decision_id);
        setRevision(url.href);
      } else if (result.changed === false && result.decision_id === id) setUnchanged(true);
      else throw new Error();
    } catch {
      setData(undefined);
      setFailed(true);
    } finally { setChecking(false); }
  }

  if (compact) return data?.review === "pending"
    ? <span role="status" className="aug-fs-sm">New outcome review for you</span> : null;
  if (failed) return <div role="alert">
    Outcome comparison unavailable. Check your access and the current decision.
    <Button variant="outline" size="xs" onClick={() => { setFailed(false); setAttempt(a => a + 1); }}>
      Check again
    </Button>
  </div>;
  if (data && "recorded" in data) return <>
    <div>Actual · {data.recorded.actual} {data.recorded.unit}</div>
    {data.recorded.why && <div>{data.recorded.why}</div>}
  </>;
  if (!data || !("versions" in data)) return <span role="status">Checking outcome access…</span>;
  const value = (n: number) => [formatTableNumber(n), data.unit].filter(Boolean).join(" ");
  return <section aria-label="Outcome comparison" className="grid gap-2">
    <strong>{data.metric} · {data.window}</strong>
    <div>Original baseline · {value(data.baseline)}</div>
    <div>Owner · {data.owner.replace(/^user:/, "")} · Review due {data.review_on}</div>
    {revision ? <div role="status">The total changed. <a href={revision}>Review the updated decision</a></div>
      : data.can_recheck && <div className="grid gap-1 justify-items-start">
        <Button variant="outline" size="xs" disabled={checking} onClick={() => void recheck()}>
          {checking ? "Checking the source…" : "Recheck outcome"}
        </Button>
        <small>Reads this period again. A changed total reopens the decision and adds a private Inbox item.</small>
        {unchanged && <span role="status">The source confirms the recorded total.</span>}
      </div>}
    {data.review === "pending" && <div className="flex flex-wrap items-center gap-2">
      <strong>New private review</strong>
      <Button size="xs" onClick={() => void openReview()}>Open outcome review</Button>
      <small>Opening records your receipt. The decision stays open.</small>
    </div>}
    {data.review === "opened" && <div role="status">Review opened. The decision still needs your response.</div>}
    <ol className="grid gap-2" aria-label="Measured outcomes">
      {data.versions.map((v, index) => <li key={v.id} className="grid gap-1">
        <div>{index === 0 ? "Original" : "Corrected"} · v{v.version} · Measured {v.measured_on}</div>
        <div><strong>{value(v.actual)}</strong> · {["inside", "above", "below"].includes(v.against)
          ? v.against + " target" : "Target comparison unavailable"}</div>
        {v.receipt ? <a href={"/receipt/" + encodeURIComponent(v.receipt)} target="_blank" rel="noreferrer">
          View measurement receipt for v{v.version}
        </a> : <small>No separate measurement receipt was recorded.</small>}
      </li>)}
    </ol>
    {data.versions.length === 1 && originalReason && <div>{originalReason}</div>}
    {data.versions.length > 1 &&
      <small>These measurements cover the same period. The change does not establish what caused it.</small>}
  </section>;
}

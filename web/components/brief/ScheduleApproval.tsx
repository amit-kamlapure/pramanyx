"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { getApiBase } from "@/lib/config";
import { formatTimestamp } from "@/lib/format";

type Review = {
  owner: string;
  owner_unknown?: boolean;
  approved: boolean;
  approved_at?: string;
  can_assign: boolean;
  can_approve: boolean;
  revision: string;
  scope: string[];
  audience: string;
  period: string;
  schedule: string;
  message: string;
  local_operator?: string;
};

type Change = { action: "assign" | "approve"; revision: string; owner?: string };

export function ScheduleApproval({ id, onChange }: { id: string; onChange: () => Promise<void> }) {
  const [review, setReview] = useState<Review>();
  const [owner, setOwner] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = async (change?: Change) => {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(getApiBase() + "/briefing/subscriptions/" + encodeURIComponent(id) + "/approval",
        change ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) }
          : { cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not verify the schedule.");
      setReview(data);
      setOwner(data.local_operator || data.owner || "");
      if (change) await onChange();
    } catch (err) {
      setReview(undefined);
      setError(err instanceof Error ? err.message : "Refresh the schedule and retry.");
    } finally { setBusy(false); }
  };
  return <>
    <Button type="button" variant="ghost" size="xs" disabled={busy} aria-expanded={!!review}
      onClick={() => review ? setReview(undefined) : request()}>{review ? "Close review" : "Review approval"}</Button>
    {error && <span role="alert">{error}</span>}
    {review && <section aria-label="Schedule approval" className="flex w-full min-w-0 flex-col gap-2 aug-fs-sm"
      style={{ borderTop: "1px solid var(--b1)", paddingTop: 10, overflowWrap: "anywhere" }}>
      <p role="status">{review.message}</p>
      <dl className="grid gap-2" style={{ gridTemplateColumns: "max-content minmax(0,1fr)" }}>
        <dt>Owner</dt><dd>{review.owner || (review.owner_unknown ? "Unknown" : "Unassigned")}</dd>
        <dt>Sources</dt><dd>{review.scope.join(" · ")}</dd>
        <dt>Audience</dt><dd>{review.audience}</dd>
        <dt>Schedule</dt><dd>{review.period} · {review.schedule} UTC</dd>
        {review.approved && review.approved_at && <><dt>Approved</dt><dd>{formatTimestamp(review.approved_at)}</dd></>}
      </dl>
      {review.can_assign && <div className="flex flex-wrap items-center gap-2">
        <Input aria-label="Publication owner" value={owner} onChange={event => setOwner(event.target.value)}
          readOnly={!!review.local_operator} placeholder="Owner email" style={{ maxWidth: 280 }} />
        <Button type="button" size="sm" variant="ghost" disabled={busy || !owner.trim() || owner.trim() === review.owner}
          onClick={() => request({ action: "assign", owner: owner.trim(), revision: review.revision })}>
          {review.owner ? "Replace owner" : "Assign owner"}
        </Button>
      </div>}
      {review.can_approve && !review.approved && <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" disabled={busy}
          onClick={() => request({ action: "approve", revision: review.revision })}>Approve schedule</Button>
        <span>Future editions can run until the scope or audience changes.</span>
      </div>}
    </section>}
  </>;
}

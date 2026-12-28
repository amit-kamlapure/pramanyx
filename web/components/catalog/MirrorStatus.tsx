"use client";

import { MUTED } from "@/components/clarity/kit";
import { formatCount, formatTimestampWithOffset } from "@/lib/format";

type Collection = {
  rows?: number;
  last_sync?: string;
  last_complete?: string;
  deletions_reconciled?: boolean;
  age_seconds?: number | null;
  source_window?: {
    mode: "full" | "incremental";
    since: string | null;
    started_at: string;
    finished_at: string;
    pages: number;
  };
  schema_change?: { added: number; removed: number; changed: number };
  pending_since?: string;
  failed_at?: string;
  failure?: string;
};

export type MirrorCollections = Record<string, Collection>;

function age(seconds: Collection["age_seconds"]) {
  if (seconds == null) return "Age unknown";
  if (seconds < 60) return "Under a minute old";
  if (seconds < 3600) return `${formatCount(Math.floor(seconds / 60))} min old`;
  return `${formatCount(Math.floor(seconds / 3600))} h old`;
}

function Snapshot({ item }: { item: Collection }) {
  const window = item.source_window;
  const change = item.schema_change;
  const incremental = window?.mode === "incremental";
  const full = window?.mode === "full" && window.since === null;
  // Older servers dated every delta as last_complete. Only the new status
  // contract ties this timestamp and age to a verified full read.
  const hasCoverage = typeof item.deletions_reconciled === "boolean"
    && (full || (incremental && !!window.since));
  const verifiedAt = hasCoverage && item.last_complete && Number.isFinite(Date.parse(item.last_complete))
    ? item.last_complete : undefined;
  const reconciled = full && verifiedAt && item.deletions_reconciled
    && !item.failed_at && !item.pending_since;
  return <>
    {item.pending_since ? <div>
      Refresh started {formatTimestampWithOffset(item.pending_since)}. Completion unconfirmed.
      Check status before retrying.
    </div> : item.failed_at && <div>
      Sync failed {formatTimestampWithOffset(item.failed_at)}.{" "}
      {item.failure === "schema" ? "Review the source columns and mapping." : "Check access and retry."}
    </div>}
    {!item.last_sync ? <div>No completed refresh recorded.</div> : <>
      <div>
        {item.failed_at || item.pending_since ? "Previous snapshot" : "Saved snapshot"}
        {" · "}{formatCount(item.rows)} {item.rows === 1 ? "row" : "rows"}
      </div>
      {incremental ? <div>
        <strong>Incremental sync · Deletions not reconciled.</strong>{" "}
        Rows deleted at the source may still appear here.
      </div> : <div>{reconciled ? "Deletions reconciled" : "Deletions unverified"}</div>}
      <div>Last verified full sync · {verifiedAt
        ? formatTimestampWithOffset(verifiedAt) : "Time unavailable"}
        {" · "}{age(verifiedAt ? item.age_seconds : null)} at last check
      </div>
      {full || incremental ? <div style={MUTED}>
        Source window · {full ? "Full collection" : window.since
          ? `Changes since ${formatTimestampWithOffset(window.since)}` : "Start of changes unknown"}
        {" · "}{formatCount(window.pages)} {window.pages === 1 ? "page" : "pages"}
        <div>Read from {formatTimestampWithOffset(window.started_at)} to {formatTimestampWithOffset(window.finished_at)}</div>
      </div> : <div style={MUTED}>Source window unavailable · Read started {formatTimestampWithOffset(item.last_sync)}</div>}
      {change && (change.added > 0 || change.removed > 0 || change.changed > 0) && <div>
        Columns · {formatCount(change.added)} added · {formatCount(change.removed)} removed · {formatCount(change.changed)} changed type
      </div>}
    </>}
  </>;
}

export function MirrorStatus({ collections }: { collections: MirrorCollections }) {
  return <section className="grid gap-2 aug-fs-xs" aria-label="Mirror freshness" aria-live="polite">
    {Object.entries(collections).map(([name, item]) => (
      <div key={name} className="grid gap-1">
        <strong>{name}</strong>
        <Snapshot item={item} />
      </div>
    ))}
    <span style={MUTED}>Age starts at the first page of the last verified full sync. Source changes during the read can appear on a later sync.</span>
    {Object.values(collections).some(item => item.source_window?.mode === "incremental") &&
      <span style={MUTED}>A full sync rereads and replaces each selected collection to reconcile deletions.</span>}
  </section>;
}

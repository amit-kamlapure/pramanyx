"use client";

/**
 * The one "Needs you" list, short — as Home and Now show it (audit R9, 2026-12-09; the owner: one list, one count).
 *
 * The same read as the Inbox (`GET /needs-you`), the same rows (Discover's row, `WaitingRowView`), the same count in the
 * same words (`countWords`) — and the rail's badge is that count's first number. A row clicked opens in the shell's side
 * panel with what settles it there, exactly as in the Inbox, and is marked read for the person. It shows the first few,
 * not opened before opened, and says how many more wait in the Inbox: withheld is said, never implied. A source that
 * could not be read is named.
 */
import { useCallback, useEffect, useState } from "react";

import { Card, Empty } from "@/components/clarity/kit";
import { Said } from "@/components/discover/parts";
import { WaitingRowView, forYouSubject, waitingSubject } from "@/components/inbox/NeedsYouPage";
import { useInspector } from "@/components/shell/Inspector";
import { Button } from "@/components/ui/button";
import { Loading, ReadFailed } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { useExperience } from "@/lib/profiles";
import { openInApp } from "@/lib/addressOnce";
import { formatCount } from "@/lib/format";
import { countWords, firstRows, markRead, readNeedsYou, type ForYouRow, type NeedsYou, type WaitingRow } from "@/lib/needsYou";
import { WAITING_CHANGED_EVENT } from "@/lib/record";
import { scheduleRead } from "@/lib/scheduleRead";

const told = () => window.dispatchEvent(new Event(WAITING_CHANGED_EVENT));

export function NeedsYouList({ workspaceId, limit = 6, testId = "needs-you-list", onOpenRun, onCount }: {
  workspaceId?: string;
  /** How many rows to show before "N more in the Inbox". */
  limit?: number;
  testId?: string;
  onOpenRun?: (runId: string) => void;
  /** The one count, for a page that says it in a figure of its own (Now's "Waiting on you"). */
  onCount?: (v: Pick<NeedsYou, "badge" | "waiting">) => void;
}) {
  const [view, setView] = useState<NeedsYou | null>(null);
  const [failed, setFailed] = useState("");
  const [tick, setTick] = useState(0);
  const inspector = useInspector();
  const { allows } = useExperience();
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => scheduleRead(signal => {
    readNeedsYou(workspaceId, signal)
      .then((v) => { if (!signal.aborted) { setView(v); setFailed(""); onCount?.(v); } })
      .catch((e) => { if (!signal.aborted) setFailed(e instanceof Error ? e.message : String(e)); });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- onCount is a sink, not an input of the read
  }, tick ? 0 : 150), [workspaceId, tick]);
  // Something was settled anywhere in this tab (an alert acknowledged, a row set aside): read the list again.
  useEffect(() => {
    window.addEventListener(WAITING_CHANGED_EVENT, reload);
    return () => window.removeEventListener(WAITING_CHANGED_EVENT, reload);
  }, [reload]);

  const done = useCallback((key: string, words: string) => {
    toast.success(words);
    inspector.close(key);
    told();
  }, [inspector]);

  const open = (r: WaitingRow) => {
    if (r.source === "outcome_review" && r.resolve.href?.startsWith("?tab=record&")) {
      openInApp("/" + r.resolve.href);
    } else {
      inspector.inspect(r.lane === "for_you" ? forYouSubject(r as ForYouRow, { done }) : waitingSubject(r, { onOpenRun, done }));
    }
    if (!r.read) {
      setView((v) => (v ? { ...v, badge: Math.max(0, v.badge - 1),
        lanes: v.lanes.map((l) => ("rows" in l ? { ...l, rows: l.rows.map((x) => (x.key === r.key ? { ...x, read: true } : x)) } : l)) as NeedsYou["lanes"],
      } : v));
      markRead([r.key], true, workspaceId).then(told).catch(() => {});
    }
  };
  const toInbox = (lane?: string) => openInApp(`/?tab=inbox${lane ? `&lane=${lane}` : ""}`);

  if (failed && !view) return <Card label="Needs you" testId={testId}><ReadFailed what="what waits on you" error={failed} onRetry={reload} /></Card>;
  if (!view) return <Card label="Needs you" testId={testId}><Loading what="what waits on you" /></Card>;
  const rows = firstRows(view, 200).filter(row => {
    const target = row.page || row.resolve?.tab;
    return row.lane !== "look_after" || !target || allows(target);
  }).slice(0, limit);
  const acted = view.lanes.slice(0, 4).reduce((n, l) => n + l.count, 0);
  const review = view.lanes[4];
  const notRead = view.lanes.flatMap((l) => l.not_read);
  return (
    <Card label="Needs you" testId={testId} right={
      <span className="aug-fs-xs" style={{ display: "inline-flex", gap: 10, alignItems: "center" }}>
        <span data-testid={`${testId}-count`} title="Not opened: what the rail's badge counts. Waiting: everything in the list that waits on you.">
          {countWords(view)}
        </span>
        <Button size="xs" variant="outline" onClick={() => toInbox()}>Open the Inbox</Button>
      </span>}>
      <Said lines={view.said} />
      {notRead.length > 0 && <Said lines={[`Not read: ${[...new Set(notRead)].join(", ").replace(/_/g, " ")}.`]} />}
      {rows.length === 0
        ? <Empty>Nothing waits on you.</Empty>
        : rows.map((r) => <WaitingRowView key={r.key} r={r} onOpen={open} />)}
      {(acted > rows.length || review.mine > 0) && (
        <div className="aug-fs-sm" style={{ display: "flex", gap: 10, alignItems: "center", paddingTop: 8, color: "var(--t2)" }}>
          {acted > rows.length && <span>{`${formatCount(acted - rows.length)} more in the Inbox`}</span>}
          {review.mine > 0 && (
            <Button size="xs" variant="link" onClick={() => toInbox("review")}>
              {`${formatCount(review.mine)} to review in the Areas you answer for`}
            </Button>
          )}
        </div>
      )}
    </Card>
  );
}

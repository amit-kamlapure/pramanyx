"use client";

/**
 * Recent work on Home (audit R9, 2026-12-09): the new user made a chart, saved a query and could not find either again —
 * Home had no "Recent" list. This is that list: the newest conversations asked here, and the apps, Data Canvases, saved
 * queries and spreadsheets changed lately, newest first, each opening where it lives.
 *
 * Nothing new is stored and nothing is guessed: the conversations are Home's own read (the newest runs it already holds),
 * the rest is Discover's "recently changed" for each kind (`GET /discover/items?sort=recent`), each kind read on its own —
 * one that could not be read is said, the rest still listed. Rows are Discover's row (`ItemRow`), as everywhere.
 */
import { useEffect, useState } from "react";

import { DiscoverHost } from "@/components/discover/host";
import { openInApp } from "@/lib/addressOnce";
import { useSearchVisibility } from "@/lib/searchVisibility";
import { scheduleRead } from "@/lib/scheduleRead";
import { Card, Empty } from "@/components/clarity/kit";
import { inPlace, ItemRow, Said } from "@/components/discover/parts";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { readDiscoverItems, type DiscoverItem, type DiscoverKind } from "@/lib/discover";
import { relTime } from "@/lib/format";
import styles from "./Home.module.css";

/** What a person makes and comes back to — the kinds the list reads, in the words its head says them. */
const KINDS: DiscoverKind[] = ["dashboard", "canvas", "saved_query", "sheet"];
const PER_KIND = 4;
const SHOWN = 8;

/** A run from Home's own read, as much of it as the list needs. */
export interface RecentRun { id: string; question: string; started_at?: string; status?: string; kind?: string; connection_id?: string; canvas_id?: string | null }

/** A conversation or deep analysis as Discover draws a row: its glyph, its question, what it is and when. */
function RunRow({ r, onOpen }: { r: RecentRun; onOpen: () => void }) {
  const line = [r.kind === "chat" ? "Conversation" : "Deep analysis", r.started_at ? `${relTime(r.started_at)} ago` : "",
    r.status === "running" ? "running now" : ""].filter(Boolean).join(" · ");
  return (
    <div className="aug-discover-row" data-testid="recent-run">
      <a href={`/?tab=chat&chat=${encodeURIComponent(r.id)}`} title={r.question} onClick={e => inPlace(e, onOpen)}>
        <span className="k"><Icon name="chat" size={15} /></span>
        <span className="main">
          <span className="n aug-fs-chrome">{r.question}</span>
          <span className="d aug-fs-sm">{line}</span>
        </span>
      </a>
    </div>
  );
}

interface RecentProps {
  isPinned?: (item: DiscoverItem) => boolean;
  /** Home's newest runs, newest first. */
  runs: RecentRun[];
  workspaceId?: string;
  onOpenRun: (id: string, kind?: string) => void;
}

export function RecentWork(props: RecentProps) {
  const access = useSearchVisibility();
  const { chat, can, blocked } = access;
  if (!chat && !KINDS.some(access.kind)) return null;
  const runs = chat ? props.runs.filter(r => (!r.canvas_id || can("canvases")) && !blocked(r.question)) : [];
  // Remount on permission changes so an earlier read can never supply a hidden row or error.
  return (
    <div className={styles.recent}>
      <DiscoverHost.Provider value={chat ? null : { open: openInApp }}>
        <RecentList key={JSON.stringify([access.key, props.workspaceId])} {...props} runs={runs} access={access} />
      </DiscoverHost.Provider>
    </div>
  );
}

function RecentList({ runs, workspaceId, onOpenRun, access, isPinned }: RecentProps & { access: ReturnType<typeof useSearchVisibility> }) {
  const [view, setView] = useState("All");
  const [kinds] = useState(() => KINDS.filter(access.kind));
  const [items, setItems] = useState<DiscoverItem[] | null>(null);
  const [unread, setUnread] = useState<string[]>([]);
  useEffect(() => scheduleRead(signal => {
    Promise.allSettled(kinds.map(kind => readDiscoverItems({ kind, sort: "recent", limit: PER_KIND, workspaceId }, signal)))
      .then(got => {
        if (signal.aborted) return;
        setItems(got.flatMap((g, i) => g.status === "fulfilled" ? g.value.items.filter(item => item.kind === kinds[i]) : []));
        setUnread(kinds.filter((_, i) => got[i].status === "rejected"));
      });
  }), [workspaceId, kinds]);

  // Keep the latest visible and retain every older link. Never fold across sources or canvases.
  const repeats = new Map<string, RecentRun[]>();
  const latest = new Map<string, RecentRun>();
  const conversations = runs.slice(0, PER_KIND).filter(run => {
    if (!run.connection_id || !run.question || run.status !== "complete") return true;
    const key = JSON.stringify([run.connection_id, run.canvas_id, run.kind, run.question]);
    const first = latest.get(key);
    if (!first) {
      latest.set(key, run);
      return true;
    }
    repeats.set(first.id, [...(repeats.get(first.id) ?? []), run]);
    return false;
  });
  type Row = { at: string; item?: DiscoverItem; run?: RecentRun };
  const rows: Row[] = [...(items ?? []).filter(item => access.item(item) && !isPinned?.(item)).map(item => ({ at: item.updated_at, item })),
    ...conversations.map(run => ({ at: run.started_at ?? "", run }))]
    .filter(row => view === "All" || ("item" in row ? view === "Assets" : row.run?.kind === "chat" ? view === "Conversations" : view === "Analyses"))
    .sort((a, b) => (b.at || "").localeCompare(a.at || ""))
    .slice(0, SHOWN);
  if (view === "All" && !rows.length && items?.length && !unread.length && items.every(item => isPinned?.(item))) return null;
  return (
    <Card label="Continue working" testId="home-recent" style={{ paddingBottom: 0 }}>
      {access.chat && kinds.length>0 && <div role="group" aria-label="Recent work type" style={{display:"flex",gap:4,flexWrap:"wrap",marginBottom:6}}>
        {["All","Assets","Conversations","Analyses"].map(label =>
          <Button key={label} size="xs" variant={view===label?"soft":"ghost"} aria-pressed={view===label}
            onClick={()=>setView(label)}>{label}</Button>)}
      </div>}
      {unread.length > 0 && <Said lines={[`Not read: ${unread.map(k => k.replace("_", " ")).join(", ")}.`]} />}
      {items === null && conversations.length === 0 ? <Empty>Reading what you worked on…</Empty>
        : rows.length === 0 ? <Empty>No recent work yet.</Empty>
        : <div className={styles.rows}>{rows.map(({ item, run }) => (run
          ? <div key={`run:${run.id}`}>
              <RunRow r={run} onOpen={() => onOpenRun(run.id, run.kind)} />
              {repeats.has(run.id) && <details className="aug-fs-sm" style={{ paddingLeft: 24 }}>
                <summary style={{ cursor: "pointer", color: "var(--t2)" }}>Earlier runs ({repeats.get(run.id)?.length})</summary>
                {repeats.get(run.id)?.map(earlier =>
                  <RunRow key={earlier.id} r={earlier} onOpen={() => onOpenRun(earlier.id, earlier.kind)} />)}
              </details>}
            </div>
          : <ItemRow key={`${item!.kind}:${item!.id}`} item={item!} many />))}</div>}
    </Card>
  );
}

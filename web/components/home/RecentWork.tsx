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

import { Card, Empty } from "@/components/clarity/kit";
import { inPlace, ItemRow, Said } from "@/components/discover/parts";
import { Icon } from "@/components/ui/icon";
import { readDiscoverItems, type DiscoverItem, type DiscoverKind } from "@/lib/discover";
import { relTime } from "@/lib/format";

/** What a person makes and comes back to — the kinds the list reads, in the words its head says them. */
const KINDS: DiscoverKind[] = ["dashboard", "canvas", "saved_query", "sheet"];
const PER_KIND = 4;
const SHOWN = 8;

/** A run from Home's own read, as much of it as the list needs. */
export interface RecentRun { id: string; question: string; started_at?: string; status?: string; kind?: string; connection_id?: string }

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

export function RecentWork({ runs, workspaceId, onOpenRun }: {
  /** Home's newest runs, newest first. */
  runs: RecentRun[];
  workspaceId?: string;
  onOpenRun: (id: string, kind?: string) => void;
}) {
  const [items, setItems] = useState<DiscoverItem[] | null>(null);
  const [unread, setUnread] = useState<string[]>([]);
  useEffect(() => {
    let live = true;
    Promise.allSettled(KINDS.map(kind => readDiscoverItems({ kind, sort: "recent", limit: PER_KIND, workspaceId })))
      .then(got => {
        if (!live) return;
        setItems(got.flatMap(g => (g.status === "fulfilled" ? g.value.items : [])));
        setUnread(KINDS.filter((_, i) => got[i].status === "rejected"));
      });
    return () => { live = false; };
  }, [workspaceId]);

  const conversations = runs.slice(0, PER_KIND);
  type Row = { at: string; item?: DiscoverItem; run?: RecentRun };
  const rows: Row[] = [...(items ?? []).map(item => ({ at: item.updated_at, item })),
    ...conversations.map(run => ({ at: run.started_at ?? "", run }))]
    .sort((a, b) => (b.at || "").localeCompare(a.at || ""))
    .slice(0, SHOWN);
  return (
    <Card label="Recent work" testId="home-recent"
      right={<span className="aug-fs-xs">conversations, apps, Data Canvases, saved queries and spreadsheets</span>}>
      {unread.length > 0 && <Said lines={[`Not read: ${unread.map(k => k.replace("_", " ")).join(", ")}.`]} />}
      {items === null && conversations.length === 0 ? <Empty>Reading what you worked on…</Empty>
        : rows.length === 0 ? <Empty>Nothing made yet — what you ask, build or save shows here.</Empty>
        : rows.map(({ item, run }) => (run
          ? <RunRow key={`run:${run.id}`} r={run} onOpen={() => onOpenRun(run.id, run.kind)} />
          : <ItemRow key={`${item!.kind}:${item!.id}`} item={item!} many />))}
    </Card>
  );
}

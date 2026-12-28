"use client";

/**
 * Review — what waits on a person for this connection's knowledge, in one list (Phase 3, 2026-11-17; a governed
 * ontology's review queue is the reference). A ledger leads with its list (CLARITY): one line of what waits, an area to narrow it to,
 * then each row — what kind it is, what it says, how often it was asked or complained about, its area and who it is
 * for, and the button that opens the page where it is decided. Nothing is decided here: each kind keeps its own door.
 *
 * A source the platform could not read is said above the list; an empty list says nothing waits.
 */
import { useEffect, useState } from "react";

import { Card, Chip, Empty, MUTED } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Loading, ReadFailed } from "@/components/ui/states";
import { SettleDivergence } from "@/components/semantic/SettleDivergence";
import { openInApp } from "@/lib/addressOnce";
import styles from "./Workspace.module.css";
import { ListSearch } from "./ListSearch";
import { countNoun } from "@/lib/format";
import { busyWords, forWhom, readReview, SOURCE_WORDS, type Review, type ReviewItem, type ReviewKind } from "@/lib/review";

const KIND: Record<ReviewKind, { word: string; tone: "amber" | "plain" | "down" }> = {
  gap: { word: "Gap", tone: "amber" },
  candidate: { word: "To decide", tone: "plain" },
  conflict: { word: "Conflict", tone: "down" },
};

function Row({ item, areaName, onSettle }: {
  item: ReviewItem; areaName: (id: string) => string; onSettle: (questionKey: string) => void;
}) {
  const busy = busyWords(item);
  const areas = item.area.split(",").filter(Boolean).map(areaName).join(" · ");
  return (
    <div data-testid={`review-row-${item.source}`} className={styles.entry}>
      <div className={styles.row}>
        <div className={styles.content}>
          <div className={styles.title}>{item.title}</div>
          {item.detail && <div className={styles.detail}>{item.detail}</div>}
          <div className={styles.meta} style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
            <Chip size="chrome" tone={KIND[item.kind].tone}>{KIND[item.kind].word}</Chip>
            <span title={forWhom(item)}>
              {[busy, areas, item.owners.length ? forWhom(item) : item.area ? "No owner" : "No area · Connection curators"].filter(Boolean).join(" · ")}
            </span>
          </div>
        </div>
        {item.source === "divergence" ? (
          // Settled here: which answer is right is chosen in a form, by the person (2026-11-17).
          <Button size="sm" variant="secondary" onClick={() => onSettle(item.id.slice("divergence:".length))}>
            {item.resolve.action}
          </Button>
        ) : item.resolve.href ? (
          <Button size="sm" variant="secondary" onClick={() => window.location.assign(item.resolve.href as string)}>
            {item.resolve.action}
          </Button>
        ) : (
          <span className="aug-fs-chrome" style={{ ...MUTED, display: "inline-block", maxWidth: 220, textAlign: "right" }}>
            {item.resolve.action} — no page for it yet
          </span>
        )}
      </div>
    </div>
  );
}

export function ReviewQueue({ connId }: { connId: string }) {
  const [area, setArea] = useState("");
  const [review, setReview] = useState<Review | null>(null);
  const [failed, setFailed] = useState("");
  const [settling, setSettling] = useState("");

  const [kind, setKind] = useState<ReviewKind | "">("");
  const [query, setQuery] = useState("");
  const [refresh, setRefresh] = useState(0);
  const load = () => { setFailed(""); setReview(null); setRefresh(n => n + 1); };
  useEffect(() => {
    let current = true;
    readReview(connId, area).then(data => { if (current) setReview(data); })
      .catch(e => { if (current) setFailed(e instanceof Error ? e.message : String(e)); });
    return () => { current = false; };
  }, [connId, area, refresh]);

  if (failed) return <ReadFailed what="the review list" error={failed} onRetry={load} />;
  if (!review) return <Loading what="what waits for review" />;

  const names = new Map(review.areas.map((a) => [a.id, a.name]));
  const areaName = (id: string) => names.get(id) ?? id;
  const search = query.trim().toLowerCase();
  const visible = review.items.filter(item => (!kind || item.kind === kind) &&
    (!search || [item.title, item.detail, ...item.owners, ...item.area.split(",").map(areaName)]
      .some(value => value?.toLowerCase().includes(search))));
  const limited = review.total > review.items.length;
  const k = review.by_kind;
  return (
    <Card label="Review" testId="review-queue" right={
      <Button size="xs" variant="secondary" onClick={() => openInApp(`/?${new URLSearchParams({
        tab: "inbox", lane: "review", review_conn: connId, review_area: area,
      })}`)}>Review in Inbox</Button>
    }>
      {settling && (
        <SettleDivergence connId={connId} questionKey={settling} onClose={() => setSettling("")}
          onSettled={() => { setSettling(""); load(); }} />
      )}
      <div className={styles.toolbar}>
        <ListSearch label="Search review" placeholder="Search by text, owner or area" value={query} onChange={setQuery} />
        {review.areas.length > 0 && (
          <SelectField value={area} aria-label="Area" className={styles.area} onChange={e => { setReview(null); setArea(e.target.value); }}>
            <option value="">All areas</option>
            {review.areas.map(a => (
              <option key={a.id} value={a.id}>{a.name} — {a.waiting} waiting{a.owners.length ? "" : ", no owner"}</option>
            ))}
          </SelectField>
        )}
      </div>
      <div className={styles.summary}>
        <div role="group" aria-label="Review type" data-testid="review-summary" style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
          {(["", "gap", "candidate", "conflict"] as const).map(id => (
            <Button key={id} size="xs" aria-pressed={kind === id} variant={kind === id ? "secondary" : "ghost"}
              onClick={() => setKind(id)}>
              {id === "" ? `All (${review.total})` : id === "gap" ? countNoun(k.gap, "gap") :
                id === "candidate" ? `${k.candidate} to decide` : countNoun(k.conflict, "conflict")}
            </Button>
          ))}
        </div>
        <span className={styles.meta} role="status">
          {kind || search ? countNoun(visible.length, "match", "matches") : review.unplaced > 0 ? `${review.unplaced} without an area` : ""}
        </span>
      </div>
      {limited && <p className={styles.note}>Filters cover the {review.items.length} busiest of {review.total} items. Choose an area to narrow the list.</p>}
      {review.kept_said && (
        <div className="aug-fs-chrome" data-testid="review-kept" style={{ color: "var(--t3)" }}>{review.kept_said}</div>
      )}
      {review.unread.length > 0 && (
        <div className="aug-fs-chrome" data-testid="review-unread" style={{ color: "var(--amb4)" }}>
          Not read: {review.unread.map((s) => SOURCE_WORDS[s] ?? s).join(", ")}. What they hold is not in this list.
        </div>
      )}
      {review.items.length === 0 ? (
        <Empty>{area ? `Nothing waits in ${areaName(area)}.` : "Nothing waits on anyone for this connection's knowledge."}</Empty>
      ) : visible.length === 0 ? (
        <Empty>No matching items. <Button size="xs" variant="link" onClick={() => { setKind(""); setQuery(""); }}>Clear search and type</Button></Empty>
      ) : visible.map(i => <Row key={i.id} item={i} areaName={areaName} onSettle={setSettling} />)}
    </Card>
  );
}

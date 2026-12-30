"use client";

import { useExperience } from "@/lib/profiles";

/**
 * The Inbox — one view over everything that waits on a person (the Atlas plan's §7.8, decision 2; the user, 2026-11-25:
 * "Yes to all three"; 2026-11-26: "go ahead with the Inbox"). Before it, what waited was spread over seven surfaces:
 * staged proposals on Agent Ops, the deep analyses' recommendations here, monitor and agent alerts in two stores, the
 * knowledge review on each connection's Semantic Layer and the Atlas.
 *
 * Laid out as the reference lays out a list and what was clicked: on the left the lanes, each with what the person has
 * not opened, and — for the knowledge review — its Areas; in the middle the lane's rows, each Discover's row (the user,
 * 2026-11-26: Discover's design followed everywhere touched), unread ones in bold; a row clicked opens in a tab of the
 * side panel with what settles it there — Accept, Edit and accept, Reject, Not now for a review row; the approval card
 * for a staged change; Acknowledge for an alert. Opening a row marks it read for this person; a lane can be marked read
 * at once. The deep analyses' recommendations keep their own page in the Recommendations lane, whole.
 *
 * Since the audit's R9 (2026-12-09) this is the ONE "Needs you" list: Home and Now show its first rows (`NeedsYouList`),
 * the rail's badge is its count, and no page keeps a box of its own — what those boxes held is the "To look after" lane,
 * each row opening the page that settles it. The queues Now listed (decisions and inquiries due, sends owed) are in "To
 * decide", and a row of them can be set aside until a day ("Not now"), as on Now.
 */
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import dynamic from "next/dynamic";
import { SettleDivergence } from "@/components/semantic/SettleDivergence";
import { SelectField } from "@/components/ui/select";
import { Card, Chip, Empty, MUTED, Page, ROW } from "@/components/clarity/kit";
import { DefinitionView } from "@/components/definitions/DefinitionView";
import { inPlace, Said } from "@/components/discover/parts";
import { ProposalCardById } from "@/components/ProposalCard";
import { RecommendationInbox } from "@/components/RecommendationInbox";
import { useInspector, type InspectorSubject } from "@/components/shell/Inspector";
import { Button } from "@/components/ui/button";
import { Icon, type IconName } from "@/components/ui/icon";
import { IconSquare } from "@/components/ui/icon-square";
import { ResizeGrip, useKeptWidth } from "@/components/ui/resize-grip";
import { Loading, ReadFailed } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { openInApp, useFromAddress } from "@/lib/addressOnce";
import { acknowledgeAgentAlert, acknowledgeAlert } from "@/lib/api";
import { areaIcon } from "@/lib/areaIcons";
import { areaTone, reviewWord } from "@/lib/areaMap";
import { approverName } from "@/lib/auth";
import { readAtlasReview } from "@/lib/discover";
import { formatCount, relTime } from "@/lib/format";
import {
  answerAccess, countWords, markRead, readNeedsYou, reviewKey, rowKind, settle, SOURCE_WORDS, STAGED_CHANGE, waitedWords,
  type ForYouRow, type NeedsYou, type ReviewAction, type ReviewArea, type ReviewRowWithDoors, type WaitingRow,
} from "@/lib/needsYou";
import { Input } from "@/components/ui/input";
import { WAITING_CHANGED_EVENT, setItemAside } from "@/lib/record";

const FabricDecision = dynamic(() => import("../catalog/Fabric").then(m => m.FabricDecision), { ssr: false });
const OntologyQueue = dynamic(() => import("./OntologyQueue").then(m => m.OntologyQueue),
  { ssr: false, loading: () => <Loading what="ontology proposals" /> });

type ReviewFilter = "knowledge" | "definitions" | "ontology" | "approvals" | "impact";
const REVIEW_FILTERS: Record<ReviewFilter, string> = {
  knowledge: "Knowledge", definitions: "Definitions", ontology: "Ontology proposals", approvals: "Approvals", impact: "Impact",
};
type LaneId = "for_you" | "decide" | "alerts" | "look_after" | "recommendations" | "review";
const LANE_ICON: Record<LaneId, IconName> = {
  for_you: "user", decide: "check", alerts: "bell", look_after: "compass", recommendations: "idea", review: "words",
};
const SOURCE_ICON: Record<string, IconName> = {
  decision_due: "bookmark", inquiry_due: "search", departure_owed: "send",
  access_request: "key", access_answer: "lock", mention: "message",
  [STAGED_CHANGE]: "bolt", automation_approval: "recurring", paused_run: "run", automation_broken: "warning",
  metric_check: "activity", agent_alert: "agents", monitor_alert: "monitor", figure_moved: "scales",
};
const RAIL_MIN = 220, RAIL_MAX = 520, RAIL_DEFAULT = 280;
/** How long "Not now" sets a review row aside. */
const NOT_NOW_DAYS = 30;
function reviewReminderDate() {
  return new Date(Date.now() + NOT_NOW_DAYS * 86_400_000).toISOString().slice(0, 10);
}

const told = () => window.dispatchEvent(new Event(WAITING_CHANGED_EVENT));
const errorWords = (e: unknown) => (e instanceof Error ? e.message : String(e));

export function NeedsYouPage({ workspaceId, onOpenRun, initialLane, connections, selectedConn }: {
  selectedConn?: string;
  /** The lane to open on (`?lane=` — Home's and Now's "Open the Inbox" may name one). */
  initialLane?: string;
  /** The shell's effective workspace connections, including catalog grants. */
  connections?: { id: string; name: string }[];
  workspaceId?: string;
  onOpenRun?: (runId: string) => void;
}) {
  const [view, setView] = useState<NeedsYou | null>(null);
  const [failed, setFailed] = useState("");
  const [tick, setTick] = useState(0);
  const [readVersion, setReadVersion] = useState(0);
  // Explicit links and user choices take priority over the first populated lane.
  const [chosenLane, setLane] = useState<LaneId | null>(
    initialLane && (Object.keys(LANE_ICON) as string[]).includes(initialLane) ? initialLane as LaneId : null);
  const [area, setArea] = useState<string | null>(null);
  const { allows } = useExperience();
  const [requestedFilter, setFilter] = useState<ReviewFilter>("knowledge");
  const reviewFilters = (Object.keys(REVIEW_FILTERS) as ReviewFilter[]).filter(id =>
    id === "approvals" || (id === "definitions" ? allows("semantic") : allows("ontology")));
  const filter = reviewFilters.includes(requestedFilter) ? requestedFilter : reviewFilters[0];
  const [connection, setConnection] = useState("");
  const [schema, setSchema] = useState("");
  // openInApp hands over lane separately from the shell URL, including when Inbox is already mounted.
  useFromAddress(["lane", "review", "review_conn", "review_schema", "review_area"], (link) => {
    if (!Object.hasOwn(LANE_ICON, link.lane)) return;
    setLane(link.lane as LaneId);
    const f = link.review;
    setFilter(Object.hasOwn(REVIEW_FILTERS, f) ? f as ReviewFilter : "knowledge");
    setArea(link.review_area || null);
    setConnection(link.review_conn || "");
    setSchema(link.review_schema || "");
  });
  const semantic = filter === "knowledge" || filter === "definitions";
  const [railWidth, keepRailWidth] = useKeptWidth("pramanyx_inbox_rail_width", RAIL_DEFAULT, RAIL_MIN, RAIL_MAX);
  const inspector = useInspector();
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    let live = true;
    readNeedsYou(workspaceId)
      .then((v) => { if (live) { setView(v); setFailed(""); } })
      .catch((e) => { if (live) setFailed(errorWords(e)); });
    return () => { live = false; };
  }, [workspaceId, tick, readVersion]);

  useEffect(() => {
    const channels = typeof BroadcastChannel === "undefined" ? [] :
      ["fabric-updated", "fabric-access"].map(name => new BroadcastChannel(name));
    channels.forEach(c=>{ c.onmessage = reload; });
    const check = () => { if (!document.hidden) reload(); };
    const timer = window.setInterval(check, 30000);
    document.addEventListener("visibilitychange", check);
    return () => {
      channels.forEach(c=>c.close());
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange",check);
    };
  }, [reload]);

  /** Mark rows read here at once, and for the person on the server; the rail's count follows. */
  const read = useCallback((keys: string[], isRead = true) => {
    setView((v) => (v ? {
      ...v,
      lanes: v.lanes.map((l) => ("rows" in l ? { ...l, rows: l.rows.map((r) => (keys.includes(r.key) ? { ...r, read: isRead } : r)),
        unread: l.rows.filter((r) => !(keys.includes(r.key) ? isRead : r.read)).length } : l)) as NeedsYou["lanes"],
    } : v));
    markRead(keys, isRead, workspaceId).then(() => {
      told();
      // Only the server knows which of a multi-area row's contacts is the current person.
      if (keys.some(key => key.startsWith("review:"))) setReadVersion(n => n + 1);
    }).catch(() => {});
  }, [workspaceId]);

  const done = useCallback((key: string, words: string) => {
    toast.success(words);
    inspector.close(key);
    told();
    reload();
  }, [inspector, reload]);

  if (failed && !view) return <Page testId="needs-you"><ReadFailed what="what waits on you" error={failed} onRetry={reload} /></Page>;
  if (!view) return <Page testId="needs-you"><Loading what="what waits on you" /></Page>;
  const [forYou, decide, alerts, maintenance, review] = view.lanes;
  const visible = maintenance.rows.filter(row => {
    const target = row.page || row.resolve?.tab;
    return !target || allows(target);
  });
  const lookAfter = { ...maintenance, rows: visible, count: visible.length, unread: visible.filter(r => !r.read).length };
  const lane: LaneId = chosenLane ?? (forYou.count ? "for_you" : decide.count ? "decide"
    : alerts.count ? "alerts" : lookAfter.count ? "look_after" : review.count ? "review" : "for_you");
  const lanes: { id: LaneId; title: string; unread: number | null; count: number | null }[] = [
    { id: "for_you", title: forYou.title, unread: forYou.unread, count: forYou.count },
    { id: "decide", title: decide.title, unread: decide.unread, count: decide.count },
    { id: "alerts", title: alerts.title, unread: alerts.unread, count: alerts.count },
    { id: "look_after", title: lookAfter.title, unread: lookAfter.unread, count: lookAfter.count },
    { id: "recommendations", title: "Recommendations", unread: null, count: null },
    { id: "review", title: review.title, unread: allows("ontology") ? review.mine_unread : null, count: allows("ontology") ? review.count : null },
  ];
  // The approval filter projects To decide. Its rows retain the original read keys and approval cards.
  const approvals = decide.rows.filter(r => r.source === "fabric_review" || r.source === STAGED_CHANGE || r.source === "automation_approval");
  const openWaiting = (r: WaitingRow) => {
    inspector.inspect(waitingSubject(r, { onOpenRun, done }));
    if (!r.read) read([r.key]);
  };
  const openForYou = (r: ForYouRow) => {
    const o = r.open;
    if (r.source === "outcome_review" && r.resolve.href?.startsWith("?tab=record&")) {
      openInApp("/" + r.resolve.href);
    } else if ((r.source === "collab_mention" || r.source === "collab_clarification") && r.resolve.href?.startsWith("coworker?")) {
      window.open("/" + r.resolve.href, "_blank", "noopener,noreferrer");
    } else if (r.source === "mention" && o && o.kind === "definition") {
      inspector.inspect(definitionSubject({ connection: o.connection_id, term: o.term, area: o.area }, false));
    } else {
      inspector.inspect(forYouSubject(r, { done }));
    }
    if (!r.read) read([r.key]);
  };

  return (
    <div data-testid="needs-you" style={{ flex: 1, minHeight: 0, display: "flex", overflow: "hidden" }}>
      <div style={{ position: "relative", flex: "0 0 auto", width: railWidth, maxWidth: "34%", maxHeight: "100%", display: "flex" }}>
        <aside aria-label="What waits on you, by lane" style={{ flex: 1, minWidth: 0, background: "var(--bg-2)", padding: "14px 12px 20px",
          display: "flex", flexDirection: "column", gap: 14, overflowY: "auto", boxSizing: "border-box" }}>
          {/* The one count, in the words Home and Now say it; the rail's badge is its first number. */}
          <span className={view.badge === view.waiting ? "sr-only" : "aug-fs-xs"} style={MUTED} data-testid="needs-count" title="Not opened: what the rail's badge counts. Waiting: everything in these lanes that waits on you.">
            {`Needs you · ${countWords(view)}`}
          </span>
          <div role="tablist" aria-label="Lanes" style={{ display: "flex", flexDirection: "column", gap: 2 }}>
            {lanes.map((l) => (
              <Button key={l.id} role="tab" aria-selected={lane === l.id} variant="ghost" size="sm" data-testid={`needs-lane-${l.id}`}
                onClick={() => { setLane(l.id); setArea(null); setFilter("knowledge"); setConnection(""); setSchema(""); }}
                style={{ justifyContent: "flex-start", gap: 10, height: 32, padding: "0 8px",
                  ...(lane === l.id ? { background: "var(--bg-3)", color: "var(--t1)" } : { color: "var(--t2)" }) }}>
                <Icon name={LANE_ICON[l.id]} size={15} />
                <span className="aug-fs-sm" style={{ flex: 1, textAlign: "left", fontWeight: l.unread ? 600 : 400 }}>{l.title}</span>
                {l.unread ? <Chip tone="accent" title="not opened yet">{formatCount(l.unread)}</Chip>
                  : !!l.count && <span className="aug-fs-xs" style={MUTED}>{formatCount(l.count)}</span>}
              </Button>
            ))}
          </div>
          {lane === "review" && semantic && allows("ontology") && (
            <ReviewAreas areas={review.areas} chosen={area} onChoose={setArea} mine={review.mine} />
          )}
        </aside>
        <ResizeGrip edge="right" width={railWidth} min={RAIL_MIN} max={RAIL_MAX} onWidth={keepRailWidth} label="Resize the lanes" />
      </div>
      <div style={{ flex: 1, minWidth: 0, overflowY: "auto" }}>
        <Page testId={`needs-you-${lane}`}>
          {failed && <ReadFailed what="inbox updates" error={failed} onRetry={reload} />}
          <Said lines={view.said} />
          {lane === "for_you" && (
            <WaitingCard lane={forYou} empty="No requests, replies or mentions."
              onOpen={(r) => openForYou(r as ForYouRow)} onAllRead={() => read(forYou.rows.filter((r) => !r.read).map((r) => r.key))} />
          )}
          {lane === "decide" && (
            <WaitingCard lane={decide} empty="No decisions pending."
              onOpen={openWaiting} onAllRead={() => read(decide.rows.filter((r) => !r.read).map((r) => r.key))} />
          )}
          {lane === "look_after" && (
            <WaitingCard lane={lookAfter} empty="Nothing needs attention."
              onOpen={openWaiting} onAllRead={() => read(lookAfter.rows.filter((r) => !r.read).map((r) => r.key))} />
          )}
          {lane === "alerts" && (
            <WaitingCard lane={alerts} empty="No open alerts."
              onOpen={openWaiting} onAllRead={() => read(alerts.rows.filter((r) => !r.read).map((r) => r.key))} />
          )}
          {lane === "recommendations" && <RecommendationInbox onOpenInvestigation={onOpenRun} workspaceId={workspaceId} />}
          {lane === "review" && <>
            <Card label={review.title} testId="needs-review-summary" right={
              <Button size="xs" variant="ghost" onClick={reload}>Refresh</Button>}>
              <div role="group" aria-label="Review queue" style={{ ...ROW, gap: 4, marginBottom: 6 }}>
                {reviewFilters.map(id => (
                  <Button key={id} size="xs" variant={filter === id ? "secondary" : "ghost"}
                    aria-pressed={filter === id} onClick={() => {
                      if ((id === "impact" || id === "ontology") && !connection && selectedConn) setConnection(selectedConn);
                      setFilter(id);
                    }}>
                    {REVIEW_FILTERS[id]}{id === "approvals" && ` (${formatCount(approvals.length)})`}
                  </Button>
                ))}
              </div>
              {semantic && allows("ontology") && <span className="aug-fs-sm" style={MUTED}>
                {formatCount(review.count)} pending across all areas{review.unplaced ? ` · ${formatCount(review.unplaced)} unassigned` : ""}
                {!!review.mine && ` · ${formatCount(review.mine)} in your areas (${formatCount(review.mine_unread)} unread)`}
                {review.read_at && ` · read ${relTime(review.read_at)} ago`}
              </span>}
            </Card>
            {semantic && <ReviewRows area={area ?? ""} areaName={review.areas.find(a => a.id === area)?.name ?? area ?? "All areas"}
              workspaceId={workspaceId} version={tick} said={view.said} definitions={filter === "definitions"}
              connection={connection} onConnection={id => { setConnection(id); setSchema(""); }}
              onOpen={(r) => {
                inspector.inspect(reviewSubject(r, { done, inspect: inspector.inspect }));
                read([reviewKey(r)]);
              }} />}
            {filter === "approvals" && <WaitingCard lane={{ ...decide, title: "Approvals from To decide", count: approvals.length,
              unread: approvals.filter(r => !r.read).length, rows: approvals }} empty="No pending approvals."
              onOpen={openWaiting} onAllRead={() => read(approvals.filter(r => !r.read).map(r => r.key))} />}
            {(filter === "ontology" || filter === "impact") && <OntologyQueue key={workspaceId} connections={connections}
              workspaceId={workspaceId} connection={connection} schema={schema} version={tick} impact={filter === "impact"}
              onConnection={id => { setConnection(id); setSchema(""); }} onSchema={setSchema} />}
          </>}
        </Page>
      </div>
    </div>
  );
}

// ── the lanes' parts ──────────────────────────────────────────────────────────────────────────────────────────────

function WaitingCard({ lane, empty, onOpen, onAllRead }: {
  lane: NeedsYou["lanes"][1]; empty: string; onOpen: (r: WaitingRow) => void; onAllRead: () => void;
}) {
  return (
    <Card label={lane.title} testId={`needs-card-${lane.id}`} right={
      <span className="aug-fs-xs" style={{ display: "inline-flex", gap: 10, alignItems: "center" }}>
        {lane.unread > 0 && lane.unread !== lane.count && <span>{formatCount(lane.count)} waiting · {formatCount(lane.unread)} unread</span>}
        {lane.unread > 0 && <Button size="xs" variant="link" onClick={onAllRead}>Mark all read</Button>}
      </span>}>
      {lane.not_read.length > 0 && <Said lines={[`Not read: ${lane.not_read.join(", ").replace(/_/g, " ")}.`]} />}
      {lane.rows.length === 0 ? <Empty>{empty}</Empty> : lane.rows.map((r) => <WaitingRowView key={r.key} r={r} onOpen={onOpen} />)}
    </Card>
  );
}

/** Older monitor messages already start with the name the Inbox adds to the title. */
function waitingTitle(row: WaitingRow) {
  if (row.source !== "monitor_alert") return row.title;
  return row.title.replace(/^(.+?: )\1/, "$1");
}

/** A waiting thing as Discover draws a row: its glyph, what it is on one line, its kind, connection and how long it has
 *  waited on the next; unread in bold with an accessible label. */
export function WaitingRowView({ r, onOpen }: { r: WaitingRow; onOpen: (r: WaitingRow) => void }) {
  const title = waitingTitle(r);
  // The run status and monitor title already tell the reader what failed.
  const kind = r.line && (r.source === "run_unfinished" || r.source === "monitor_unproven" || r.source === "metric_check") ? "" : rowKind(r);
  const line = [r.line, kind, r.connection_name,
    r.waiting_ms != null ? `waiting ${waitedWords(r.waiting_ms)}` : r.since && r.lane === "for_you" ? relTime(r.since) : ""]
    .filter(Boolean).join(" · ");
  return (
    <div className="aug-discover-row" data-testid="needs-row" data-read={r.read || undefined}>
      <a href={r.source === "outcome_review" && r.resolve.href?.startsWith("?tab=record&") ? r.resolve.href : "#"}
        title={title} aria-description={r.read ? undefined : "Unread"} onClick={(e) => inPlace(e, () => onOpen(r))}>
        <span className="k"><Icon name={SOURCE_ICON[r.source] ?? (r.lane === "look_after" ? "compass" : "dot")} size={15} /></span>
        <span className="main">
          <span className="n aug-fs-chrome" style={r.read ? undefined : { fontWeight: 650 }}>{title}</span>
          <span className="d aug-fs-sm">{line}</span>
        </span>
        <span className="meta aug-fs-xs">
          {r.severity && r.severity !== "info" && <Chip tone={r.severity === "critical" ? "down" : "amber"}>{r.severity}</Chip>}
        </span>
      </a>
    </div>
  );
}

function ReviewAreas({ areas, chosen, onChoose, mine }: {
  areas: ReviewArea[]; chosen: string | null; onChoose: (id: string | null) => void; mine: number;
}) {
  const ordered = useMemo(() => [...areas].sort((a, b) => Number(b.mine) - Number(a.mine)), [areas]);
  return (
    <section aria-label="By Area" style={{ display: "flex", flexDirection: "column", gap: 2 }}>
      <span className="aug-fs-xs" style={{ ...MUTED, padding: "0 8px 4px" }}>{mine ? "Yours first, then every Area" : "By Area"}</span>
      <Button variant="ghost" size="sm" aria-pressed={!chosen} onClick={() => onChoose(null)}
        style={{ justifyContent: "flex-start", background: !chosen ? "var(--bg-3)" : undefined }}>All areas</Button>
      {ordered.map((a) => (
        <Button key={a.id} variant="ghost" size="sm" data-testid={`needs-area-${a.id}`} aria-pressed={chosen === a.id}
          onClick={() => onChoose(a.id)}
          style={{ justifyContent: "flex-start", gap: 8, height: "auto", padding: "5px 8px",
            ...(chosen === a.id ? { background: "var(--bg-3)" } : {}) }}>
          <IconSquare name={areaIcon(a.icon)} size={20} tone={a.id === "none" ? undefined : areaTone(a.id)} />
          <span className="aug-fs-sm" style={{ flex: 1, textAlign: "left", color: "var(--t1)", fontWeight: a.unread && a.mine ? 600 : 400 }}>{a.name}</span>
          <span className="aug-fs-xs" style={MUTED}>{formatCount(a.count)}</span>
        </Button>
      ))}
    </section>
  );
}

/** Read all areas together. Adding the area counts would double-count a question in two areas. */
function ReviewRows({ area, areaName, workspaceId, version, said, definitions, connection, onConnection, onOpen }: {
  area: string; areaName: string; workspaceId?: string; version: number; said: string[]; definitions: boolean;
  connection: string; onConnection: (id: string) => void; onOpen: (r: ReviewRowWithDoors) => void;
}) {
  const [got, setGot] = useState<{ area: string; rows: ReviewRowWithDoors[]; aside: number; said: string[] } | { area: string; failed: string } | null>(null);
  const [tries, setTries] = useState(0);
  const [limit, setLimit] = useState(100);
  useEffect(() => {
    let live = true;
    readAtlasReview(area, workspaceId, true)
      .then(r => {
        if (!live) return;
        const unique = new Map(r.items.map(item => [reviewKey(item), item]));
        setGot({ area, rows: Array.from(unique.values()), aside: r.set_aside ?? 0, said: r.said ?? [] });
      })
      .catch(e => { if (live) setGot({ area, failed: errorWords(e) }); });
    return () => { live = false; };
  }, [area, workspaceId, tries, version]);
  const here = got?.area === area ? got : null;
  const all = here && "rows" in here ? here.rows : [];
  const connections = new Map(all.map(r => [r.connection_id, r.connection_name || r.connection_id]));
  if (connection && !connections.has(connection)) connections.set(connection, connection);
  const rows = all.filter(r => (!connection || connection === r.connection_id) &&
    (!definitions || r.source.includes("definition") || r.source === "rival_meanings" || r.actions?.some(a => a.open?.definition)));
  return (
    <Card label={areaName} testId="needs-review-rows" right={here && "rows" in here ? (
      <span className="aug-fs-xs">{`${formatCount(rows.length)} waiting${here.aside && !connection && !definitions ? ` · ${formatCount(here.aside)} set aside` : ""}`}</span>) : undefined}>
      {here && "rows" in here && <Said lines={here.said.filter(line => !said.includes(line))} />}
      {(connection || connections.size > 1) && <SelectField value={connection} aria-label="Review connection" onChange={e => onConnection(e.target.value)}>
        <option value="">All connections</option>
        {Array.from(connections, ([id, name]) => <option key={id} value={id}>{name}</option>)}
      </SelectField>}
      {here === null ? <Loading what="what waits for review" />
        : "failed" in here ? <ReadFailed what="what waits for review" error={here.failed} onRetry={() => setTries(n => n + 1)} />
        : rows.length === 0 ? <Empty>{here.said.length ? "No matching reviews in the sources read." : "No matching reviews."}</Empty>
        : rows.slice(0, limit).map((r) => (
          <div key={reviewKey(r)} className="aug-discover-row" data-testid="needs-review-row">
            <a href={r.resolve.href ?? "#"} title={r.title} onClick={(e) => inPlace(e, () => onOpen(r))}>
              <span className="k"><Icon name="words" size={15} /></span>
              <span className="main">
                <span className="n aug-fs-chrome">{r.title}</span>
                <span className="d aug-fs-sm">{[r.connection_name, r.count ? `asked ${formatCount(r.count)} times` : "",
                  r.complaints ? `${formatCount(r.complaints)} complaints` : "", r.at ? relTime(r.at) : ""].filter(Boolean).join(" · ")}</span>
              </span>
              <span className="meta aug-fs-xs"><Chip>{reviewWord(r.source, r.kind)}</Chip></span>
            </a>
          </div>
        ))}
      {rows.length > limit && <Button variant="outline" size="xs" onClick={() => setLimit(n => n + 100)}>Show more</Button>}
    </Card>
  );
}

// ── what opens on the right ───────────────────────────────────────────────────────────────────────────────────────

function Facts({ rows }: { rows: [string, ReactNode][] }) {
  const shown = rows.filter(([, v]) => v !== null && v !== undefined && v !== "");
  return (
    <div style={{ display: "grid", gridTemplateColumns: "120px minmax(0, 1fr)", gap: "8px 12px", alignItems: "baseline" }}>
      {shown.map(([k, v]) => (
        <span key={k} style={{ display: "contents" }}>
          <span className="aug-fs-sm" style={MUTED}>{k}</span>
          <span className="aug-fs-sm" style={{ color: "var(--t1)", wordBreak: "break-word" }}>{v}</span>
        </span>
      ))}
    </div>
  );
}

function WaitingPage({ r, onOpenRun, done }: {
  r: WaitingRow; onOpenRun?: (runId: string) => void; done: (key: string, words: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const ack = async () => {
    setBusy(true);
    try {
      if (r.source === "agent_alert") await acknowledgeAgentAlert(r.id); else await acknowledgeAlert(r.id);
      done(`${r.source}:${r.id}`, "Acknowledged");
    } catch (e) { toast.error("Not acknowledged", { description: errorWords(e) }); setBusy(false); }
  };
  const proposal = r.source === STAGED_CHANGE ? r.id : r.source === "automation_approval" ? r.resolve.proposal_id : "";
  return (
    <div data-testid="needs-open" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <span className="aug-fs-sm" style={MUTED}>{[rowKind(r), r.connection_name].filter(Boolean).join(" · ")}</span>
      <span className="aug-fs-h1" style={{ color: "var(--t1)", fontWeight: 600, lineHeight: 1.3, wordBreak: "break-word" }}>{r.title}</span>
      {r.line && <span className="aug-fs-ui" style={{ color: "var(--t2)", lineHeight: 1.55 }}>{r.line}</span>}
      <Facts rows={[
        ["How many", r.count != null ? formatCount(r.count) : ""],
        ["Waiting", waitedWords(r.waiting_ms)],
        ["Since", r.since ? relTime(r.since) : ""],
        ["Severity", r.severity ?? ""],
        ["Metric", r.metric ?? ""],
      ]} />
      {r.source === "fabric_review" && <FabricDecision key={r.key} id={r.id} evidence={r.resolve.evidence}
        done={message=>done(`${r.source}:${r.id}`,message)} />}
      {proposal && (
        <ProposalCardById proposalId={proposal} actor={approverName("inbox")}
          onResolved={(status, message) => (status === "ok" ? done(`${r.source}:${r.id}`, message || "Done") : toast.error(message))} />
      )}
      <span style={{ ...ROW, gap: 8 }}>
        {(r.source === "monitor_alert" || r.source === "agent_alert") && (
          <Button size="xs" disabled={busy} onClick={() => void ack()}>{busy ? "Acknowledging…" : "Acknowledge"}</Button>
        )}
        {r.source === "monitor_alert" && (
          <Button size="xs" variant="outline" onClick={() => openInApp("/?tab=monitors")}>Open its monitor <Icon name="external" size={12} /></Button>
        )}
        {r.source === "figure_moved" && (
          <Button size="xs" variant="outline" onClick={() => openInApp("/?tab=evals&layer=pairs")}>Open the answer pairs <Icon name="external" size={12} /></Button>
        )}
        {r.resolve.surface === "page" && r.resolve.href && (
          <Button size="xs" variant="outline" data-testid="needs-open-page" onClick={() => openInApp(`/${r.resolve.href}`)}>
            {r.source === "metric_check" ? "Review metric check" : r.source === "departure_owed" ? "Mark it or answer it" : r.source === "decision_due" ? "Open the decision"
              : r.source === "inquiry_due" ? "Open the inquiry" : "Open where it is settled"} <Icon name="external" size={12} />
          </Button>
        )}
        {r.set_aside && <SetAsideForm r={r} done={done} />}
        {r.source === "paused_run" && onOpenRun && (
          <Button size="xs" variant="outline" onClick={() => onOpenRun(r.id)}>Open the analysis <Icon name="external" size={12} /></Button>
        )}
        {(r.source === "automation_broken" || r.source === "automation_approval") && r.resolve.automation_id && (
          <Button size="xs" variant="outline"
            onClick={() => openInApp(`/?tab=agentic-ops&layer=automations&automation=${encodeURIComponent(r.resolve.automation_id)}`)}>
            Open its automation <Icon name="external" size={12} />
          </Button>
        )}
      </span>
    </div>
  );
}

/** An ask for access opened on the right: who asks, for what and why — Share it, or Decline saying why; the answer to
 *  your own ask, with the thing to open when it was shared. */
function ForYouPage({ r, done }: { r: ForYouRow; done: (key: string, words: string) => void }) {
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const a = r.ask;
  const go = async (accept: boolean) => {
    if (!a) return;
    setBusy(true);
    try {
      await answerAccess(a.id, accept, why);
      done(r.key, accept ? `Shared “${a.name}” with ${a.asker} to read` : `Declined — ${a.asker} is told why`);
    } catch (e) { toast.error(accept ? "Not shared" : "Not declined", { description: errorWords(e) }); setBusy(false); }
  };
  const o = r.open;
  return (
    <div data-testid="needs-for-you-open" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <span className="aug-fs-sm" style={MUTED}>{SOURCE_WORDS[r.source] ?? r.source}</span>
      <span className="aug-fs-h1" style={{ color: "var(--t1)", fontWeight: 600, lineHeight: 1.3, wordBreak: "break-word" }}>{r.title}</span>
      {a && <Facts rows={[
        ["What", `${a.thing === "canvas" ? "Data Canvas" : "Sheet"} “${a.name}”`],
        ["Asked by", a.asker],
        ["Why", a.reason || "No reason given"],
        ["Asked", a.asked_at ? relTime(a.asked_at) : ""],
        ["Answer", a.status === "pending" ? "" : a.status === "rejected" ? `declined — ${a.why}` : "shared to read"],
      ]} />}
      {r.source === "access_request" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <span style={{ ...ROW, gap: 8 }}>
            <Button size="xs" disabled={busy} onClick={() => void go(true)} data-testid="access-share">Share it to read</Button>
            <Button size="xs" variant="outline" disabled={busy} onClick={() => void go(false)} data-testid="access-decline">Decline</Button>
          </span>
          <Input aria-label="Why not" placeholder="Why not (said to them when you decline)" value={why} maxLength={500}
            onChange={(e) => setWhy(e.target.value)} />
        </div>
      )}
      {r.source === "access_answer" && o && o.kind !== "definition" && (
        <span style={{ ...ROW, gap: 8 }}>
          <Button size="xs" variant="outline" data-testid="access-open"
            onClick={() => openInApp(o.kind === "canvas" ? `/?tab=canvas-workspace&canvas=${encodeURIComponent(o.id)}`
              : `/?tab=spreadsheets&id=${encodeURIComponent(o.id)}`)}>
            Open it <Icon name="external" size={12} />
          </Button>
        </span>
      )}
    </div>
  );
}

/** Tomorrow, as "YYYY-MM-DD" — module scope, because reading the clock inside a component is impure. */
const tomorrow = () => new Date(Date.now() + 86_400_000).toISOString().slice(0, 10);

/** Now's "Not now", in the one list (R9): the row leaves the list until a day the person picks, with why — nothing about
 *  the thing itself is written, and it comes back on that day or sooner if the record behind it changes
 *  (`record/set_aside.py`). Restore is on Now, under "Set aside". */
function SetAsideForm({ r, done }: { r: WaitingRow; done: (key: string, words: string) => void }) {
  const [open, setOpen] = useState(false);
  const [until, setUntil] = useState("");
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  if (!r.set_aside) return null;
  const { kind, ref } = r.set_aside;
  const submit = async () => {
    setBusy(true);
    try {
      await setItemAside({ kind, ref, until, why: why.trim(), title: r.title });
      done(`${r.source}:${r.id}`, `Set aside until ${until}`);
    } catch (e) { toast.error("Not set aside", { description: errorWords(e) }); setBusy(false); }
  };
  if (!open) return <Button size="xs" variant="ghost" onClick={() => setOpen(true)}>Not now</Button>;
  return (
    <span style={{ ...ROW, gap: 8, flexBasis: "100%" }}>
      <span className="aug-fs-sm" style={MUTED}>Not until</span>
      <Input type="date" aria-label="Set aside until" min={tomorrow()} value={until} onChange={(e) => setUntil(e.target.value)} style={{ width: 160 }} />
      <Input aria-label="Why it is set aside" value={why} onChange={(e) => setWhy(e.target.value)} placeholder="Why — what it waits for" style={{ flex: "1 1 200px" }} />
      <Button size="xs" variant="outline" disabled={busy || !until || !why.trim()} onClick={() => void submit()}
        title="It comes back on that day, or sooner if what it rests on changes. Nothing is recorded on the item itself.">Set aside</Button>
      <Button size="xs" variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
    </span>
  );
}

export function forYouSubject(r: ForYouRow, ctx: { done: (key: string, words: string) => void }): InspectorSubject {
  return { key: r.key, kind: SOURCE_WORDS[r.source] ?? r.source, title: r.title, icon: SOURCE_ICON[r.source] ?? "dot",
    bare: true, tabs: { overview: <ForYouPage r={r} done={ctx.done} /> } };
}

export function waitingSubject(r: WaitingRow, ctx: { onOpenRun?: (runId: string) => void; done: (key: string, words: string) => void }): InspectorSubject {
  const title = waitingTitle(r);
  return { key: `${r.source}:${r.id}`, kind: rowKind(r), title, icon: SOURCE_ICON[r.source] ?? "dot",
    bare: true, tabs: { overview: <WaitingPage r={{ ...r, title }} onOpenRun={ctx.onOpenRun} done={ctx.done} /> } };
}

/** A Definition, or a new one with its word filled in, as a tab of its own — the page it has everywhere. */
function definitionSubject(o: { connection: string; term: string; area: string }, isNew: boolean, onNamed?: (term: string, area: string) => void): InspectorSubject {
  return { key: `definition:${o.connection}:${o.term}:${o.area}:${isNew ? "new" : ""}`, kind: "Definition",
    title: o.term || "A new Definition", icon: "words", bare: true,
    tabs: { overview: <DefinitionView key={`${o.connection}:${o.term}:${o.area}`} term={isNew ? "" : o.term} newTerm={isNew ? o.term : ""}
      connection={o.connection} initialArea={o.area} onNamed={onNamed} inApp /> } };
}

/** A review row opened on the right, as the reference opens one: "For review" and what it is, Accept · Edit and accept ·
 *  Reject where it has them, Not now always; then what it says. */
function ReviewPage({ r, done, inspect }: {
  r: ReviewRowWithDoors; done: (key: string, words: string) => void; inspect: (s: InspectorSubject) => void;
}) {
  const [busy, setBusy] = useState("");
  const key = reviewKey(r);
  const [settling, setSettling] = useState(false);
  const act = async (a: ReviewAction) => {
    if (a.open?.definition) { inspect(definitionSubject(a.open.definition, false)); return; }
    if (a.open?.new_definition) {
      const target = a.open.new_definition;
      const editor: InspectorSubject = definitionSubject(target, true, (term, area) => {
        done(editor.key, "Definition submitted");
        inspect(definitionSubject({ connection: target.connection, term, area }, false));
      });
      inspect(editor);
      return;
    }
    if (a.open?.href) { openInApp(a.open.href); return; }
    setBusy(a.label);
    try { await settle(a); done(key, `${a.label} — done`); }
    catch (e) { toast.error(`Not done: ${a.label}`, { description: errorWords(e) }); setBusy(""); }
  };
  const notNow = async () => {
    setBusy("Not now");
    const until = reviewReminderDate();
    try {
      await setItemAside({ kind: "review", ref: `${r.connection_id}:${r.id}`, until, why: "not now, from the Inbox", title: r.title });
      done(key, `Set aside until ${until}`);
    } catch (e) { toast.error("Not set aside", { description: errorWords(e) }); setBusy(""); }
  };
  const actions = (r.actions ?? []).filter(a => a.call || a.open?.href || a.open?.definition || a.open?.new_definition);
  const tone = (a: ReviewAction) => (a.do === "accept" ? "default" : a.do === "reject" ? "ghost" : "outline") as "default" | "ghost" | "outline";
  return (
    <div data-testid="needs-review-open" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {settling && <SettleDivergence connId={r.connection_id} questionKey={r.id.slice("divergence:".length)}
        onClose={() => setSettling(false)} onSettled={() => done(key, "Answer settled")} />}
      <div role="region" aria-label="For review" style={{ display: "flex", flexDirection: "column", gap: 8, padding: "10px 12px",
        borderRadius: "var(--r2)", background: "var(--amb1)" }}>
        <span className="aug-fs-sm" style={{ color: "var(--t1)", fontWeight: 600 }}>{`For review: ${reviewWord(r.source, r.kind)}`}</span>
        {r.resolve.action && <span className="aug-fs-xs" style={{ color: "var(--t2)" }}>{r.resolve.action}</span>}
        <span style={{ ...ROW, gap: 6, flexWrap: "wrap" }}>
          {r.source === "divergence" ? (
            <Button size="xs" disabled={!!busy} onClick={() => setSettling(true)}>Settle it</Button>
          ) : !actions.length && r.resolve.href && (
            <Button size="xs" disabled={!!busy} onClick={() => openInApp(r.resolve.href!)}>{r.resolve.action || "Open"}</Button>
          )}
          {actions.map((a) => (
            <Button key={`${a.do}:${a.label}`} size="xs" variant={tone(a)} disabled={!!busy} onClick={() => void act(a)}>
              {busy === a.label ? `${a.label}…` : a.label}
            </Button>
          ))}
          <Button size="xs" variant="ghost" disabled={!!busy} onClick={() => void notNow()} title={`Off the list for ${NOT_NOW_DAYS} days`}>
            {busy === "Not now" ? "Setting aside…" : "Not now"}
          </Button>
        </span>
      </div>
      <span className="aug-fs-h1" style={{ color: "var(--t1)", fontWeight: 600, lineHeight: 1.3, wordBreak: "break-word" }}>{r.title}</span>
      {r.detail && <span className="aug-fs-ui" style={{ color: "var(--t2)", lineHeight: 1.55 }}>{r.detail}</span>}
      <Facts rows={[
        ["Connection", r.connection_name],
        ["Area contacts", r.owners?.join(", ") ?? ""],
        ["Asked", r.count ? `${formatCount(r.count)} times` : ""],
        ["Complaints", r.complaints ? formatCount(r.complaints) : ""],
        ["Last", r.at ? relTime(r.at) : ""],
      ]} />
    </div>
  );
}

function reviewSubject(r: ReviewRowWithDoors, ctx: { done: (key: string, words: string) => void; inspect: (s: InspectorSubject) => void }): InspectorSubject {
  return { key: reviewKey(r), kind: reviewWord(r.source, r.kind), title: r.title, icon: "words", bare: true,
    tabs: { overview: <ReviewPage r={r} done={ctx.done} inspect={ctx.inspect} /> } };
}

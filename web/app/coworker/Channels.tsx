"use client";

import Link from "next/link";
import { type ReactNode, useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ResizableSplit } from "@/components/ResizableSplit";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Loading, ReadFailed } from "@/components/ui/states";
import { Gate, useLoad } from "@/components/record/kit";
import { participantName, parts } from "@/components/missions/ChannelMessages";
import { ChannelReader } from "@/components/missions/MissionDiscussion";
import { ReviewAction } from "@/components/missions/MissionHistory";
import { CollabDrafts, type CollabDraft, unread, useChannelRead, useChannelRefresh, useReadPositions } from "@/components/missions/channelState";
import { formatCount, formatTimestamp } from "@/lib/format";
import { getActiveWorkspace, WORKSPACE_EVENT } from "@/lib/workspace";
import { useExperience } from "@/lib/profiles";
import { missionChannels, missionHistory, privateChannels, type CollabAgent, type MissionChannel } from "@/lib/record";
import { ChannelRail, Activity, type Feed } from "./ChannelRail";
import { Find } from "./Find";
import { NewMessage } from "./NewMessage";
import styles from "./Channels.module.css";

function Approvals({ channel }: { channel: MissionChannel }) {
  const history = useLoad(() => missionHistory(channel.mission), [channel.mission]);
  const [selected, select] = useState("");
  const [result, setResult] = useState("");
  // Refresh while browsing. Keep a decision pinned to its reviewed revision.
  useChannelRefresh(history.reload, !!selected || history.loading || !!history.error, 15000);
  return <Gate load={history} what="linked reviews">{({ events, limited }) => {
    const reviews = new Map(events.flatMap(e => e.kind === "run" && e.review ? [[e.review, e.label] as const] : []));
    return <>
      <div className="flex items-center gap-2">
        <strong>Linked reviews · {reviews.size}</strong>
        <Button size="xs" variant="outline" disabled={history.loading}
          onClick={() => { select(""); setResult(""); history.reload(); }}>Refresh approvals</Button>
      </div>
      {result && <p role="status">{result}</p>}
      {limited && <p>Some history is withheld or outside the scan limit.</p>}
      {!reviews.size && !result && <p>No linked reviews available for your approval.</p>}
      {Array.from(reviews, ([id, name]) => <div key={id}>
        <Button size="xs" variant="outline" aria-expanded={selected === id}
          onClick={() => select(selected === id ? "" : id)}>Review {name}</Button>
        {selected === id && <ReviewAction id={id} connections={channel.connections} done={note => {
          setResult(note); select(""); history.reload();
        }} />}
      </div>)}
    </>;
  }}</Gate>;
}

function Conversation({ channel, creating, back, toggleList, agents, conn, railVisible }: {
  railVisible?: boolean;
  agents: CollabAgent[]; conn: string;
  toggleList?: ReactNode;
  channel: MissionChannel; creating: boolean; back: () => void;
}) {
  const { allows, canAnalyze, canWrite } = useExperience();
  const [show, toggle] = useState(false);
  const canReview = !channel.private && !channel.team && allows("catalog") && allows("inbox") && canAnalyze && canWrite;
  return <>
    {(!railVisible || canReview) && <div className={styles.roomBar}>
      {toggleList}
      <Button variant="link" onClick={back}><Icon name="back" />All channels</Button>
      <span className="flex-1" />
      {canReview && <Button variant="outline" aria-expanded={show} onClick={() => toggle(!show)}>
        {show ? "Close approvals" : "Approvals"}
      </Button>}
    </div>}
    <ChannelReader agents={agents} conn={conn} channel={channel} creating={creating}>
      {canReview && show && <div className={styles.approvals}><Approvals channel={channel} /></div>}
    </ChannelReader>
  </>;
}

function subscribeWorkspace(update: () => void) {
  window.addEventListener(WORKSPACE_EVENT, update);
  return () => window.removeEventListener(WORKSPACE_EVENT, update);
}

export function Channels({ conn, docked }: { conn: string; docked?: boolean }) {
  const { ready, workspace, scope, allows } = useExperience();
  const active = useSyncExternalStore(subscribeWorkspace, getActiveWorkspace, () => "");
  if (!ready || !workspace || active !== workspace || !conn) return <p role="status" className={styles.page}>
    Opening your workspace…
  </p>;
  if (!allows("record") || !allows("coworker")) return null;
  return <Directory key={JSON.stringify([scope, workspace, conn])} conn={conn} docked={docked} />;
}

type Filters = { query: string; unread: boolean; privateOnly: boolean };

function Directory({ conn, docked }: { conn: string; docked?: boolean }) {
  const [drafts] = useState(() => new Map<string, CollabDraft>());
  const [filters, filter] = useState<Filters>({ query: "", unread: false, privateOnly: false });
  const [version, refresh] = useState(0);
  // Returning from a thread or resolving a newly created id needs a fresh index,
  // without briefly restoring the previous participants, previews or unread counts.
  return <CollabDrafts.Provider value={drafts}>
    <ChannelIndex key={version} docked={docked} conn={conn} filters={filters} filter={filter}
      reopen={() => refresh(v => v + 1)} />
  </CollabDrafts.Provider>;
}

function favouriteKey(c: MissionChannel) {
  return "pramanyx.channel.favourite." + c.reader + "." + c.id;
}

function isFavourite(c: MissionChannel) {
  try { return localStorage.getItem(favouriteKey(c)) === "1"; }
  catch { return false; }
}

function ChannelIndex({ conn, filters, filter, reopen, docked }: {
  docked?: boolean;
  conn: string; filters: Filters; filter: (next: Filters) => void; reopen: () => void;
}) {
  const { canWrite, workspace } = useExperience();
  const shared = useChannelRead(missionChannels, conn);
  const chats = useChannelRead(privateChannels, conn);
  const [feed, setFeed] = useState<Feed>();
  const [creating, create] = useState(false);
  const [messageTrigger, compose] = useState<HTMLButtonElement | null>(null);
  const [selected, select] = useState(() => new URLSearchParams(window.location.search).get("missionChannel"));
  const [favouriteError, warn] = useState(false);
  const [, changed] = useState(0);
  function refresh() {
    shared.reload();
    chats.reload();
  }
  const busy = shared.loading || chats.loading;
  const failed = shared.error || chats.error;
  // Reconcile both lists together, but never poll a rejected source.
  const { error: sharedError, reload: reloadShared } = shared;
  const { error: chatsError, reload: reloadChats } = chats;
  const reconcile = useCallback(() => {
    if (!sharedError) reloadShared();
    if (!chatsError) reloadChats();
  }, [sharedError, reloadShared, chatsError, reloadChats]);
  useChannelRefresh(reconcile, busy || !!selected || creating || !!messageTrigger || !!(shared.error && chats.error), 15000);
  useReadPositions();

  function open(id: string | null, fresh = false, post?: string) {
    setFeed(undefined);
    const url = new URL(window.location.href);
    url.searchParams.delete("thread");
    if (id) {
      url.searchParams.set("missionChannel", id);
      url.searchParams.set("view", "channels");
      url.searchParams.set("conn", conn);
    } else url.searchParams.delete("missionChannel");
    if (post) url.searchParams.set("missionMessage", id + "." + post);
    else url.searchParams.delete("missionMessage");
    window.history.replaceState(null, "", url);
    if (!id || fresh) reopen();
    else select(id);
  }

  function favourite(c: MissionChannel, on: boolean) {
    try {
      if (on) localStorage.setItem(favouriteKey(c), "1");
      else localStorage.removeItem(favouriteKey(c));
      changed(n => n + 1);
      warn(false);
    } catch { warn(true); }
  }

  // useChannelRead retains its last success during a refresh and after a denial.
  // Only the current, successful source may contribute rows or picker options.
  const missions = !shared.loading && !shared.error ? shared.data : null;
  const directory = !chats.loading && !chats.error ? chats.data : null;
  const channels = [...(missions?.channels ?? []), ...(directory?.channels ?? [])];
  const agentChats = channels.filter(c => c.agent);
  const signInRequired = chats.error === "Sign in as an active coworker to use private conversations";
  const problem = failed && <ReadFailed what={shared.error && chats.error ? "channels" :
    shared.error ? "team and mission channels" : "private chats"} error={failed} onRetry={refresh} />;

  const dock = useRef<HTMLDivElement>(null);
  const [narrow, setNarrow] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [collapsed, collapse] = useState(() => {
    try { return localStorage.getItem("pramanyx.collab.collapsed") === "1"; }
    catch { return false; }
  });
  useEffect(() => {
    if (!docked || !dock.current) return;
    const observer = new ResizeObserver(([entry]) => {
      const compact = entry.contentRect.width <= 760;
      setNarrow(compact);
      if (!compact) setDrawer(false);
    });
    observer.observe(dock.current);
    return () => observer.disconnect();
  }, [docked]);
  const listButton = useRef<HTMLButtonElement>(null);
  function closeDrawer() {
    setDrawer(false);
    listButton.current?.focus();
  }
  function toggleDesktopList() {
    collapse(!collapsed);
    try { localStorage.setItem("pramanyx.collab.collapsed", collapsed ? "0" : "1"); }
    catch { /* Keep the choice in memory when storage is blocked. */ }
  }
  const toggleList = docked && narrow && <><Button ref={listButton} size="sm" variant="outline"
    aria-label="Show conversations" title="Show conversations" aria-controls="collab-list"
    aria-expanded={drawer} onClick={() => setDrawer(true)}>
    <Icon name="panel" size={16} />
  </Button>
    {!feed && <Button size="sm" variant="ghost" aria-label="Catch up" title="Catch up"
      onClick={()=>setFeed("Catch up")}><Icon name="clock" size={16}/></Button>}
  </>;
  const rail = <div id="collab-list" className={styles.list}
    onKeyDown={e => { if (narrow && e.key === "Escape") closeDrawer(); }}>
      <ChannelRail conn={conn} active={selected} feed={feed} close={narrow ? closeDrawer : undefined}
        open={id => { setDrawer(false); create(false); open(id, true); }}
        starred={isFavourite}
        show={next => {
          setDrawer(false);
          create(false);
          if (next === "Unread" || next === "All channels") {
            filter({ query: "", unread: next === "Unread", privateOnly: false });
            open(null);
          } else setFeed(next);
        }} />
    </div>;

  // Keep the conversation mounted across desktop resizing, folding and mobile drawers.
  function renderDock(content: ReactNode) {
    if (!docked) return <div className={styles.dock}>{content}</div>;
    return <div ref={dock} className={styles.dock}>
      <ResizableSplit storageKey="coworker.collab" initial={260} min={210} max={410}
        style={{ flex: 1 }} collapsed={narrow || collapsed}
        collapsible={narrow ? undefined : { name: "conversations", onToggle: toggleDesktopList }}
        left={narrow ? null : rail} right={content} />
      {narrow && drawer && <>
        <div className={styles.scrim} onClick={closeDrawer} />
        {rail}
      </>}
    </div>;
  }
  if (feed === "Search messages" || feed === "Catch up") return renderDock(
    <Find key={feed} title={feed} conn={conn} workspace={workspace} toggleList={toggleList}
      jump={(id, post) => open(id,true,post)} back={() => setFeed(undefined)} />
  );
  if (feed) return renderDock(
    <Activity toggleList={toggleList} conn={conn} feed={feed} back={() => setFeed(undefined)} jump={(id, post) => open(id, true, post)} />
  );
  if (selected) {
    const channel = channels.find(c => c.id === selected);
    return renderDock(<div className={styles.room} data-testid="coworker-channels">
      {channel ? <Conversation key={channel.id} conn={conn} agents={agentChats.map(c => c.agent!)} toggleList={toggleList}
        railVisible={docked && !narrow && !collapsed} channel={channel} creating={creating && !channel.private} back={() => open(null)} /> : <>
        {toggleList}
        {busy ? <Loading what="channels" /> : problem ||
          <p role="alert">This channel is unavailable in your current workspace or you no longer have access.</p>}
        <Button variant="outline" onClick={() => open(null)}>All channels</Button>
      </>}
    </div>);
  }

  const general = missions?.channels.filter(c => !c.private && c.name === "General") ?? [];
  const options = general.filter(c => !c.team);
  const match = filters.query.trim().toLowerCase();
  const people = new Map(directory?.people.map(p => [p.id, p.name]));
  const display = (id: string) => people.get(id) || participantName(id);
  const rows = channels.filter(c => !c.agent || c.at || filters.privateOnly || match || isFavourite(c)).map(c => ({
    c, starred: isFavourite(c), isNew: unread(c.reader, c.id, c.incoming, c.read_through),
    heading: c.private ? c.title : "# " + c.name,
    members: c.members.map(display).join(" · "),
  })).filter(({ c }) => !filters.privateOnly || c.private);
  const count = rows.filter(row => row.isNew).length;
  const results = rows.filter(({ c, heading, isNew, members }) => (!filters.unread || isNew) &&
    (!match || [c.title, heading, c.private ? "" : "#" + c.name, c.preview, c.sender, display(c.sender), members, ...c.members]
      .some(v => v.toLowerCase().includes(match))))
    .sort((a, b) => Number(b.starred) - Number(a.starred) || (b.c.at || "").localeCompare(a.c.at || ""));

  return renderDock(<div className={styles.page} data-testid="coworker-channels">
    <div className={styles.tools}>
      {toggleList}
      <h2 className={styles.title}>All channels</h2>
      {!filters.privateOnly && <Link className={styles.meta} prefetch={false} href="/?tab=missions">Open missions</Link>}
      <span className="flex-1" />
      <Button variant="ghost" size="icon" aria-label="Refresh channels" disabled={busy}
        onClick={refresh}><Icon name="refresh" /></Button>
      {canWrite && (!!general.length || (shared.loading && shared.data)) && <Button variant="outline" disabled={!general.length} aria-expanded={creating}
        onClick={() => create(!creating)}>{creating ? "Cancel" : <><Icon name="plus" />New channel</>}</Button>}
      {canWrite && !signInRequired && chats.data && <Button aria-haspopup="dialog" disabled={!directory}
        onClick={e => { create(false); compose(e.currentTarget); }}><Icon name="message" />New message</Button>}
    </div>
    {messageTrigger && canWrite && directory && <NewMessage agents={agentChats} conn={conn} workspace={workspace} people={directory.people}
      trigger={messageTrigger} close={() => compose(null)} created={id => open(id, true)} />}
    {missions?.limited && <p>Some conversations are unavailable or outside the scan limit.</p>}
    {creating && canWrite && !!general.length && <div className={styles.approvals}>
      {general.filter(c => c.team).map(c =>
        <Button key={c.id} onClick={() => open(c.id)}>New team channel</Button>)}
      {!!options.length && <label>Limit to a mission
        <SelectField aria-label="Channel mission" value="" onChange={e => open(e.target.value)}>
          <option value="">Select mission</option>
          {options.map(c => <option value={c.id} key={c.id}>{c.title}</option>)}
        </SelectField>
      </label>}
    </div>}
    <div className={styles.tools}>
      <Input style={{ flex: 1, minWidth: 180 }} aria-label="Search channels" type="search"
        leading={<Icon name="search" />} placeholder="Search channels, people or recent messages" value={filters.query}
        onChange={e => filter({ ...filters, query: e.target.value })} />
      {(!signInRequired || filters.privateOnly) && <Button variant="secondary" aria-pressed={filters.privateOnly}
        onClick={() => filter({ ...filters, privateOnly: !filters.privateOnly })}>
        <Icon name="lock" />Private
      </Button>}
      <Button variant="secondary" aria-pressed={filters.unread} onClick={() => filter({ ...filters, unread: !filters.unread })}>
        {busy ? "Unread" : "Unread · " + formatCount(count)}
      </Button>
    </div>
    {busy && <Loading what="channels" />}
    {!busy && (signInRequired && !shared.error ? <p className={styles.meta}>{chats.error}.</p> : problem)}
    {favouriteError && <p role="alert">Couldn’t save favourites in this browser.</p>}
    {!results.length && !busy && !shared.error && (!chats.error || (signInRequired && !filters.privateOnly)) && <p className={styles.meta}>
      {filters.unread && !count ? "You’re all caught up." : match ? "No channels match these filters." :
        filters.privateOnly ? "No private chats yet." : "No channels available."}
    </p>}
    {results.map(({ c, heading, isNew, members, starred }) => {
      const action = (starred ? "Remove from favourites" : "Add to favourites") + " · " +
        (c.private ? heading : c.title + " · " + c.name);
      return <div key={c.id} className={styles.row}>
        <Button variant="ghost" className={styles.channel}
          style={{ justifyContent: "flex-start" }} onClick={() => { create(false); open(c.id); }}>
          <span className={styles.summary}>
            <span className={styles.line}>
              {c.private && <span className={styles.private}><Icon name="lock" />{c.agent ? "Agent" : c.members.length > 2 ? "Private group" : "Direct"}</span>}
              <strong className={styles.truncate} title={heading}>{heading}</strong>
              {isNew && <Badge>Unread</Badge>}
              {c.at && <span className={styles.meta}>{formatTimestamp(c.at, "short")}</span>}
            </span>
            {!c.private && <span className={styles.mission}>{c.title}</span>}
            <span className={styles.excerpt}>{c.sender ? display(c.sender) + " · " + parts(c.preview, "").map(part => part.text).join("") : "No messages yet"}</span>
            {!!members && (!c.private || c.members.length > 2) &&
              <span className={styles.meta + " " + styles.truncate} title={members}>{members}</span>}
          </span>
        </Button>
        <Button variant="ghost" size="icon" aria-label={action} title={action} className={styles.star}
          onClick={() => favourite(c, !starred)}><Icon name={starred ? "starred" : "star"} size={16} /></Button>
      </div>;
    })}
  </div>);
}

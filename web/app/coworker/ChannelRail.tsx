"use client";

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { MessagePreview, participantName } from "@/components/missions/ChannelMessages";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { useChannelRead, useChannelRefresh, unread } from "@/components/missions/channelState";
import { activityChannels, privateActivity, type MissionChannel } from "@/lib/record";
import { formatCount, formatTimestamp } from "@/lib/format";
import styles from "./Channels.module.css";

export type Feed = "Catch up" | "Search messages" | "Threads" | "Mentions" | "Sent";
type Destination = Feed | "Unread" | "All channels";
const choices = [["All channels", "inbox"], ["Catch up", "clock"], ["Search messages", "search"], ["Unread", "bell"], ["Threads", "message"], ["Mentions", "user"], ["Sent", "send"]] as const;
const label = (c: MissionChannel) => c.private ? c.title : c.team ? c.name :
  c.name === "General" ? c.title : c.name + " · " + c.title;

function useDirectory(conn: string) {
  const team = useChannelRead(activityChannels, conn);
  const chats = useChannelRead(privateActivity, conn);
  const refresh = useCallback(() => {
    if (!team.error) team.reload();
    if (!chats.error) chats.reload();
  }, [team.error, team.reload, chats.error, chats.reload]);
  useChannelRefresh(refresh, team.loading || chats.loading, 15000);
  useEffect(() => {
    window.addEventListener("coworker-channel-change", refresh);
    return () => window.removeEventListener("coworker-channel-change", refresh);
  }, [refresh]);
  return {
    rows: [...(!team.error && team.data?.channels || []), ...(!chats.error && chats.data?.channels || [])],
    loading: team.loading || chats.loading, error: team.error || chats.error,
  };
}

export function ChannelRail({conn, active, feed, open, show, starred, close}: {
  close?: () => void;
  conn: string; active: string | null; feed?: Feed; open: (id: string) => void;
  show: (next: Destination) => void; starred: (c: MissionChannel) => boolean;
}) {
  const { rows, error } = useDirectory(conn);
  const [current, setCurrent] = useState(active);
  const [query, search] = useState("");
  useEffect(() => {
    const sync = () => setCurrent(new URLSearchParams(window.location.search).get("missionChannel"));
    sync();
    window.addEventListener("coworker-channel-change", sync);
    return () => window.removeEventListener("coworker-channel-change", sync);
  }, [active]);
  const visible = rows.filter(c => label(c).toLowerCase().includes(query.trim().toLowerCase()));
  function group(title: string, list: MissionChannel[]) {
    if (!list.length) return null;
    return <details open>
      <summary>{title}</summary>
      {list.map(c => {
        const fresh = unread(c.reader, c.id, c.incoming, c.read_through);
        return <Button key={c.id} variant="ghost" style={{ justifyContent: "flex-start" }} title={label(c)} aria-label={"Switch to " + label(c)}
          aria-current={!feed && current === c.id ? "page" : undefined}
          data-unread={fresh || undefined} onClick={() => open(c.id)}>
          {c.private ? <span aria-hidden className={styles.avatar} data-agent={!!c.agent}>
            {c.agent ? <Icon name="agents" size={16} /> : label(c).slice(0,1).toUpperCase()}
          </span> : <span className={styles.hash}>#</span>}
          <span className={styles.roomLabel}><span className={styles.truncate}>{label(c)}</span>
            {c.preview && <span className={styles.preview}>{c.preview}</span>}
          </span>
          {fresh && <span className={styles.dot} aria-label="Unread" />}
        </Button>;
      })}
    </details>;
  }
  return <aside className={styles.rail} aria-label="Conversations">
    <div className={styles.listHeader}>
      <span className="aug-label">Team messages</span>
      {close ? <Button autoFocus size="icon" variant="ghost" aria-label="Close conversations" title="Close conversations"
        onClick={close}><Icon name="close" /></Button> :
        <span className="aug-fs-xs">{formatCount(rows.length)} {rows.length === 1 ? "room" : "rooms"}</span>}
    </div>
    <Input variant="soft" type="search" aria-label="Find a conversation" placeholder="Find a conversation"
      leading={<Icon name="search" size={11} />} value={query} onChange={e => search(e.target.value)} />
    <div className={styles.listRows}>
      {choices.map(([name, icon]) => <Button key={name} variant="ghost" style={{ justifyContent: "flex-start" }} aria-label={"View " + name}
        aria-current={(feed ?? (!active && "All channels")) === name ? "page" : undefined}
        onClick={() => show(name)}><Icon name={icon} size={15} />{name}</Button>)}
      {group("Starred", visible.filter(starred))}
      {group("Channels", visible.filter(c => c.team && !starred(c)))}
      {group("Direct messages", visible.filter(c => c.private && !c.agent && !starred(c)))}
      {group("Agent DMs", visible.filter(c => c.agent && !starred(c)))}
      {group("Missions", visible.filter(c => !c.private && !c.team && !starred(c)))}
      {error && <p role="status">Some channels are unavailable.</p>}
    </div>
  </aside>;
}

export function Activity({conn, feed, jump, back, toggleList}: {
  toggleList?: ReactNode;
  conn: string; feed: Feed; jump: (id: string, post: string) => void; back: () => void;
}) {
  const {rows, loading, error} = useDirectory(conn);
  const items = rows.flatMap(c => (c.activity ?? []).filter(item => item.flags.includes(feed)).map(item => ({item, c})))
    .sort((a, b) => b.item.at.localeCompare(a.item.at));
  return <section className={styles.feed}>
    <div className={styles.roomBar}>
      {toggleList}
      <Button variant="ghost" onClick={back} aria-label="Back"><Icon name="back" /></Button>
      <h2 className={styles.title}>{feed}</h2>
    </div>
    {error && <p role="alert">Some conversations are unavailable.</p>}
    {!items.length && <p>{loading ? "Loading…" : "Nothing here yet."}</p>}
    {items.map(({c,item}) => <article key={c.id + item.id}>
      <strong>{c.private ? "" : "# "}{label(c)}</strong>
      <div className={styles.card}>
        <div className={styles.meta}>{participantName(item.sender)} · {formatTimestamp(item.at, "short")}</div>
        <MessagePreview text={item.text} />
        {!!item.replies && <div><strong>{participantName(item.author)}</strong><MessagePreview text={item.last} /></div>}
        <Button variant="link" onClick={() => jump(c.id, item.id)}>
          {item.replies ? "Open thread · " + formatCount(item.replies) : "View message"}
        </Button>
      </div>
    </article>)}
  </section>;
}

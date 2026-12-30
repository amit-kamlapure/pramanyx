"use client";

import { Popover } from "@radix-ui/themes";
import { EvidenceTag, PointAnalysis, Opinions, usePointSelection } from "./PointAnalysis";
import { lazy, Suspense } from "react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { formatCount, formatTableNumber, formatFileSize, formatTimestamp } from "@/lib/format";
import { Textarea } from "@/components/ui/textarea";
import type { MissionDiscussion, RoomState } from "@/lib/record";
import { readPosition, type useReadPositions } from "./channelState";
import styles from "./ChannelMessages.module.css";
import ui from "./ChannelThread.module.css";

export type Post = MissionDiscussion["posts"][number];
const SlackAnswer = lazy(() => import("./SlackAnswer").then(m => ({default:m.SlackAnswer})));
const Shared = lazy(() => import("./Discuss").then(m => ({default:m.Shared})));
const Breakdown = lazy(() => import("./Discuss").then(m => ({default:m.Breakdown})));
const Watch = lazy(() => import("./Watch").then(m => ({default:m.Watch})));
export const position = (post: Post) => post.at + "/" + post.id;

type Props = {
  room?: RoomState; busy?: boolean;
  manage?: (change:{action:string;[key:string]:unknown})=>Promise<boolean>;
  correct?: (post:Post)=>void;
  focused?: string; analyze?: () => void;
  posts: Post[]; reader: string; channel: string; by: string; limited: boolean;
  reply?: (root: Post) => void; mark: ReturnType<typeof useReadPositions>;
  onReact?: (id: string, emoji: string) => void;
  onPin?: (post: Post) => void;
  onDownload?: (post: Post) => void;
};

const emoji = ["👍", "❤️", "🎉", "👀", "✅", "🙏", "😂", "🚀"];
export const participantName = (id: string) => id.replace(/^(user|agent):/i, "");

function webLink(value: string) {
  try {
    const url = new URL(value);
    if (/^https?:$/.test(url.protocol) && !url.username && !url.password) return url;
  } catch { /* Leave malformed links as text. */ }
}

// Parse once for both display and filtering. Code and URLs are opaque to mention matching.
type Part = { kind: "text" | "code" | "block" | "link" | "mention" | "mine" | "italic"; text: string; bold?: boolean };
export function parts(text: string, by: string): Part[] {
  const result: Part[] = [];
  const token = /```([\s\S]*?)```|`([^`\n]+)`|https?:\/\/[^\s<>"`]+|(?<![\p{L}\p{N}_.+%@-])@(?:user:|agent:)?[\p{L}\p{N}_][\p{L}\p{N}_.%+@-]*|\*\*([^*\n]+)\*\*|\*([^*\n]+)\*/giu;
  let start = 0;
  for (const match of text.matchAll(token)) {
    const [raw, block, code, bold, italic] = match;
    if (match.index > start) result.push({ kind: "text", text: text.slice(start, match.index) });
    start = match.index + raw.length;
    if (block !== undefined) result.push({ kind: "block", text: block.replace(/^\r?\n|\r?\n$/g, "") });
    else if (code) result.push({ kind: "code", text: code });
    else if (italic) result.push({ kind: "italic", text: italic });
    else if (bold) {
      // Bold spans cannot contain another asterisk. Preserve their links and mentions.
      for (const part of parts(bold, by)) result.push({ ...part, bold: true });
    } else if (raw.startsWith("@")) {
      const handle = raw.replace(/\.+$/, "");
      const mine = participantName(handle.slice(1)).toLowerCase() === participantName(by).toLowerCase();
      result.push({ kind: mine ? "mine" : "mention", text: handle });
      start -= raw.length - handle.length;
    } else {
      let link = raw.replace(/[.,;:!?']+$/, "");
      if (link.endsWith(")") && link.split(")").length > link.split("(").length) link = link.slice(0, -1);
      result.push({ kind: webLink(link) ? "link" : "text", text: link });
      start -= raw.length - link.length;
    }
  }
  if (start < text.length) result.push({ kind: "text", text: text.slice(start) });
  return result;
}

function searchTerms(query: string, by: string) {
  const terms: string[] = [];
  const senders: string[] = [];
  for (const [, phrase, word] of query.toLowerCase().matchAll(/"([^"]+)"|(\S+)/g)) {
    if (word?.startsWith("from:") && word.length > 5) {
      const sender = word.slice(5).replace(/^@/, "");
      senders.push(participantName(sender === "me" ? by.toLowerCase() : sender));
    } else terms.push(phrase || word);
  }
  const escaped = terms.map(term => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const pattern = terms.length ? new RegExp("(" + escaped.join("|") + ")", "giu") : null;
  return {
    matches(p: Post) {
      if (senders.length && !senders.includes(participantName(p.sender.toLowerCase()))) return false;
      const content = [p.text, p.sender, p.by, p.conversation, p.attachment?.name].join("\n").toLowerCase();
      return terms.every(term => content.includes(term));
    },
    highlight(text: string): ReactNode {
      return pattern ? text.split(pattern).map((piece, i) =>
        i % 2 ? <mark className={ui.hit} key={i}>{piece}</mark> : piece) : text;
    },
  };
}

function richText(content: Part[], highlight: (text: string) => ReactNode) {
  return content.map(({ kind, text, bold }, i) => {
    const value = bold ? <strong>{highlight(text)}</strong> : highlight(text);
    switch (kind) {
      case "italic": return <em key={i}>{value}</em>;
      case "block": return <pre key={i}><code>{value}</code></pre>;
      case "code": return <code key={i}>{value}</code>;
      case "link": return <a key={i} href={text} target="_blank" rel="noopener noreferrer">{value}</a>;
      case "mention": case "mine": return <span key={i} className={ui[kind]}>{value}</span>;
      case "text": return <span key={i}>{value}</span>;
    }
  });
}

export function MessagePreview({ text }: { text: string }) {
  return <div className={ui.body}>{richText(parts(text, ""), value => value)}</div>;
}

// Agent prose and the trace have different audiences. Keep short answers
// readable, and leave the original column names available on hover.
function label(value: string) {
  if (!/^[a-z][a-z0-9_]*$/.test(value)) return value;
  const words = value.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function AgentNotes({ text, by }: { text: string; by: string }) {
  const lines = text.trim().split(/\n+/);
  const fields = lines.map(line => line.match(/^\s*(?:[-*]\s+)?\*{0,2}([^:*]{1,32}):\*{0,2}\s+(.+)$/));
  const render = (line: string) => richText(parts(line, by), value => value);
  if (fields.every(Boolean)) return <dl className={ui.notes}>{fields.map((field, i) =>
    <div key={i}><dt>{field![1]}</dt><dd>{render(field![2])}</dd></div>)}</dl>;
  return <div className={ui.prose}>{render(text.replace(/^[*-] /gm, "• "))}</div>;
}

function Evidence({ post, by }: { post: Post; by: string }) {
  const withheld = post.failed || post.unverified;
  const grid = !withheld ? post.grid : null;
  const sources = !withheld ? post.sources : undefined;
  const notes = !withheld ? post.details : undefined;
  const scalar = grid?.columns.length === 1 && grid.rows.length === 1 && (grid.row_count ?? 1) === 1;
  const value = scalar ? grid.rows[0][0] : null;
  const repeated = value != null && post.text.replaceAll(",", "").split(/[^\p{L}\p{N}.-]+/u)
    .some(token => token.replace(/\.$/, "") === String(value));
  const table = grid && !repeated;
  if (!notes && !table && !sources?.length && !post.receipt && !post.models?.length) return null;
  return <details className={ui.proof} onToggle={event => {
    const node = event.currentTarget;
    if (node.open) node.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }}>
    <summary><Icon name="chevr" size={14} />
      {withheld ? "Request details" : notes || table || sources?.length ? "How I checked" : "Details"}
    </summary>
    <div className={ui.proofBody}>
      {notes && <AgentNotes text={notes} by={by} />}
      {table && <div className={ui.evidence}>
        <table><thead><tr>{grid.columns.map((col, i) => <th key={i} title={col} scope="col">{label(col)}</th>)}</tr></thead>
          <tbody>{grid.rows.map((r, i) => <tr key={i}>{r.map((cell, j) =>
            <td key={j}>{typeof cell === "number" ? formatTableNumber(cell) : String(cell ?? "—")}</td>)}</tr>)}</tbody>
        </table>
        {!!grid.row_count && grid.row_count > grid.rows.length &&
          <p>Showing {formatCount(grid.rows.length)} of {formatCount(grid.row_count)} rows</p>}
      </div>}
      {!!sources?.length && <div className={ui.sources}><Icon name="table" size={14} />
        {sources.map(source => <span key={source} title={source}>{label(source)}</span>)}
      </div>}
      <div className={ui.trace}>
        <span>Asked by {participantName(post.by)}</span>
        {!!post.models?.length && <span>{post.models.join(", ")}</span>}
        {!withheld && post.receipt && <a href={`/receipt/${encodeURIComponent(post.receipt)}`} target="_blank" rel="noreferrer">View evidence · {post.receipt}</a>}
      </div>
    </div>
  </details>;
}

function readSaved(key: string) {
  const ids: string[] = JSON.parse(localStorage.getItem(key) || "[]");
  if (!Array.isArray(ids) || !ids.every(id => typeof id === "string")) throw Error("Invalid saved messages");
  return new Set(ids);
}

function useSaved(key: string) {
  const [saved, setSaved] = useState(new Set<string>());
  const [error, setError] = useState(false);
  useEffect(() => {
    function load(event?: StorageEvent) {
      if (event?.key && event.key !== key) return;
      try { setSaved(readSaved(key)); setError(false); }
      catch { setSaved(new Set()); setError(true); }
    }
    load();
    window.addEventListener("storage", load);
    return () => window.removeEventListener("storage", load);
  }, [key]);
  function toggle(id: string) {
    try {
      const next = readSaved(key);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      if (next.size) localStorage.setItem(key, JSON.stringify([...next]));
      else localStorage.removeItem(key);
      setSaved(next);
      setError(false);
    } catch { setError(true); }
  }
  return { saved, toggle, error };
}

// Only carry routing identifiers. A message link must pass the normal channel access checks.
function messageLink(channel: string, post: Post) {
  const coworker = window.location.pathname.startsWith("/coworker");
  const url = new URL(coworker ? "/coworker?view=channels" : "/?tab=missions", window.location.origin);
  if (coworker) {
    const conn = new URLSearchParams(window.location.search).get("conn");
    if (conn) url.searchParams.set("conn", conn);
    const space = new URLSearchParams(window.location.search).get("workspace_id");
    if (space) url.searchParams.set("workspace_id", space);
  } else url.searchParams.set("id", post.ref);
  url.searchParams.set("missionChannel", channel);
  url.searchParams.set("missionMessage", channel + "." + post.id);
  return url.href;
}

function Actions({ post, channel, saved, toggle, onReact }: {
  post: Post; channel: string; saved: boolean; toggle: () => void; onReact: Props["onReact"];
}) {
  const [copy, setCopy] = useState("");
  async function copyLink() {
    const link = messageLink(channel, post);
    try { await navigator.clipboard.writeText(link); setCopy("copied"); }
    catch { setCopy(link); }
  }
  useEffect(() => {
    if (copy !== "copied") return;
    const timer = window.setTimeout(() => setCopy(""), 2500);
    return () => window.clearTimeout(timer);
  }, [copy]);
  const label = saved ? "Remove from saved" : "Save message";
  return <div className={ui.actions}>
    {copy && <span role="status">{copy === "copied" ? "Link copied" :
      <>Copy manually · <a href={copy}>Message link</a></>}</span>}
    {onReact && <Popover.Root>
      <Popover.Trigger>
        <Button size="icon-xs" variant="ghost" title="Add reaction" aria-label="Add reaction"><Icon name="mood" size={16} /></Button>
      </Popover.Trigger>
      <Popover.Content size="1" align="end" aria-label="Reactions">
        <div className={ui.picker}>{emoji.map(symbol => <Popover.Close key={symbol}>
          <Button size="icon" variant="ghost" aria-label={symbol}
            aria-pressed={!!post.reactions?.some(r => r.emoji === symbol && r.mine)}
            onClick={() => onReact(post.id, symbol)}>{symbol}</Button>
        </Popover.Close>)}</div>
      </Popover.Content>
    </Popover.Root>}
    <Button size="icon-xs" variant="ghost" title={label} aria-label={label} aria-pressed={saved} onClick={toggle}>
      <Icon name="bookmark" size={16} />
    </Button>
    <Button size="icon-xs" variant="ghost" title="Copy message link" aria-label="Copy message link" onClick={copyLink}>
      <Icon name="link" size={16} />
    </Button>
  </div>;
}

function AnalysisProgress({ post, manage, busy }: {post: Post; manage?: Props["manage"]; busy?: boolean}) {
  const [draft, setDraft] = useState<string | null>(null);
  if (!post.analysis_state) return null;
  const labels = {
    checking: "Checking the data…", interrupted: "Check interrupted", finished: "Check finished",
    review: "Review needed", clarified: "Clarification recorded",
    waiting: "Waiting for " + (post.needs_input ? "your clarification" : participantName(post.clarification_for || "the requester")),
  };
  return <div className={ui.trace}>
    <span role="status">{labels[post.analysis_state]}</span>
    {manage && post.needs_input && (draft === null ?
      <Button size="xs" variant="ghost" disabled={busy} onClick={() => setDraft("")}>Clarify in thread</Button> :
      <div style={{display:"grid", gap:6}}>
        <Textarea aria-label="Shared clarification" maxLength={2000} disabled={busy}
          value={draft} onChange={e => setDraft(e.target.value)} />
        <span>Everyone in this thread can read your reply. It won’t start another analysis.</span>
        <div>
          <Button size="xs" disabled={busy || !draft.trim()} onClick={async () => {
            if (await manage({action:"clarify", post:post.id, text:draft.trim()})) setDraft(null);
          }}>Post clarification</Button>
          <Button size="xs" variant="ghost" disabled={busy} onClick={() => setDraft(null)}>Cancel</Button>
        </div>
      </div>)}
  </div>;
}

export function ChannelMessages(props: Props) {
  // Remount even on an in-place reader change. Never reuse private filters or bookmarks.
  const scope = "pramanyx.channel.saved." + JSON.stringify([props.reader, props.channel]);
  return <Messages key={scope} scope={scope} {...props} />;
}

function PointTools({post}: {post:Post}) {
  const grid = post.shared && "snapshot" in post.shared ? post.shared.snapshot : post.grid;
  const selection = usePointSelection(grid);
  return grid ? <PointAnalysis post={post} grid={grid} {...selection} /> : null;
}

function Messages({ room, manage, busy, correct, posts, reader, channel, by, limited, reply, mark, onReact, onDownload, onPin, scope, focused, analyze }: Props & { scope: string }) {
  const [failed, fail] = useState(false);
  const [query, search] = useState("");
  const [savedOnly, filterSaved] = useState(false);
  const [mentions, filterMentions] = useState(false);
  const local = useSaved(scope);
  const {error}=local;
  const saved=new Set([...local.saved,...(room?.saved??[])]);
  async function toggle(id:string) {
    if(busy)return;
    if(!manage) return local.toggle(id);
    if(await manage({action:"save",post:id,active:!saved.has(id)}) && local.saved.has(id)) local.toggle(id);
  }
  const [editing,setEdit]=useState<{id:string;version:string;text:string}>();
  const mutation=useRef(manage);
  mutation.current=manage;
  const filtering = !!query.trim() || savedOnly || mentions;
  const [confirmed,confirmRead] = useState("");
  const through = readPosition(reader,channel,room?.read_through);
  const boundary = through > confirmed ? through : confirmed;
  const firstUnread=posts.find(p=>p.sender!==by && position(p)>boundary);
  const [target, setTarget] = useState(() => {
    if (focused || typeof window === "undefined") return "";
    const linked = new URLSearchParams(window.location.search).get("missionMessage");
    if(linked?.startsWith(channel + ".")) return linked.slice(channel.length + 1);
    return room?.read_through && firstUnread ? firstUnread.id : "";
  });
  const bottom = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const latest = posts.at(-1)?.id;
  const initialMessage = useRef(latest);
  const ownLatest = posts.at(-1)?.sender === by;
  useEffect(() => {
    const node = bottom.current;
    if (node && !target && !filtering && (!focused || latest !== initialMessage.current)
        && (follow.current || (focused && ownLatest))) node.scrollTop = node.scrollHeight;
  }, [latest, filtering, target, focused, ownLatest]);
  const destination = useRef<HTMLDivElement>(null);
  const found = !!target && posts.some(p => p.id === target);
  useEffect(() => {
    if (target && found) {
      destination.current?.focus({ preventScroll: true });
      destination.current?.scrollIntoView({ block: "center" });
    }
  }, [target, found]);
  function jump(id = "") {
    search(""); filterSaved(false); filterMentions(false);
    setTarget(id);
  }

  const last = useRef<HTMLDivElement>(null);
  const incoming = posts.filter(p => p.sender !== by).at(-1);
  const cursor = incoming && position(incoming);
  const fresh = cursor && cursor>boundary;
  const incomingId=incoming?.id;
  const sending=useRef("");
  async function acknowledge(id:string, through:string) {
    if(!mutation.current) { fail(!mark(reader,channel,through)); return; }
    if(sending.current===through)return;
    sending.current=through;
    const ok=await mutation.current({action:"read",post:id});
    if(ok) {
      confirmRead(previous=>previous>through?previous:through);
      mark(reader,channel,through);
      fail(false);
    }
    else { sending.current=""; fail(true); }
  }
  useEffect(() => {
    if (focused || (target && target !== incomingId) || filtering || !fresh || !last.current || !cursor || failed || !window.IntersectionObserver) return;
    // A background tab, unopened channel or a reader still up the page stays unread.
    let visible = false;
    const seen = () => {
      if (visible && !document.hidden && incomingId) void acknowledge(incomingId,cursor);
    };
    const observer = new IntersectionObserver(entries => {
      visible = entries.some(e => e.isIntersecting);
      seen();
    });
    document.addEventListener("visibilitychange", seen);
    observer.observe(last.current);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", seen);
    };
  }, [reader, channel, cursor, fresh, mark, failed, filtering, incomingId, focused, target]);

  const content = useMemo(() => new Map(posts.map(p => [p.id, parts(p.text, by)])), [posts, by]);
  const { matches, highlight } = searchTerms(query, by);
  const results = filtering ? posts.filter(p => (!savedOnly || saved.has(p.id)) &&
    (!mentions || content.get(p.id)?.some(part => part.kind === "mine")) && matches(p)).reverse() : [];
  const replies = new Map<string, Post[]>();
  const roots = new Set(posts.filter(p => !p.reply_to).map(p => p.id));
  for (const p of posts) {
    if (!p.reply_to) continue;
    const group = replies.get(p.reply_to) ?? [];
    group.push(p);
    replies.set(p.reply_to, group);
  }
  function message(p: Post) {
    const following=room?.following?.includes(p.id);
    const followLabel=following?"Unfollow thread":"Follow thread";
    const conversation = p.conversation && webLink(p.conversation);
    const source = p.origin && posts.find(root => root.slack_root && root.id === p.reply_to);
    return <div key={p.id} tabIndex={p.id === target ? -1 : undefined} ref={node => {
      if (p === incoming) last.current = node;
      if (p.id === target) destination.current = node;
    }} className={styles.message + " " + ui.message}>
      <div className={styles.author} data-agent={p.sender.startsWith("agent:") || undefined} aria-hidden="true">
        {p.sender.startsWith("agent:") ? <Icon name="agents" size={20} /> : participantName(p.sender).slice(0, 1).toUpperCase()}</div>
      <div className={ui.heading}>
        <div className={styles.meta}><strong title={p.sender}>{highlight(participantName(p.sender))}</strong>
          {p.agent && !p.routed && p.agent !== "coworker" && <Badge>Agent</Badge>}
          {!p.agent && p.by !== p.sender && <> · requested by {highlight(participantName(p.by))}</>}
          {" · "}<time dateTime={p.at}>{formatTimestamp(p.at, "short")}</time>{p.revision > 0 && <> · <a href={`/?tab=missions&id=${encodeURIComponent(p.ref)}`}>Mission v{p.revision}</a></>}
          {p === incoming && fresh && <> <Badge>Unread</Badge></>}</div>
        <div className={ui.actions}>
        {manage && !focused && !filtering && p.sender!==by && position(p)>boundary &&
          <Button variant="ghost" size="icon-xs" title="Mark read through here" aria-label="Mark read through here"
            onClick={()=>void acknowledge(p.id,position(p))}><Icon name="check" size={15}/></Button>}
        {manage && !p.reply_to && <Button variant="ghost" size="icon-xs" title={followLabel}
          aria-label={followLabel} aria-pressed={following} disabled={busy}
          onClick={()=>void manage({action:"follow",post:p.id,active:!following})}><Icon name="bell" size={15}/></Button>}
        {manage && p.editable && room?.writable!==false && <Button variant="ghost" size="icon-xs" title="Edit message"
          aria-label="Edit message" disabled={busy} onClick={()=>setEdit({id:p.id,version:p.edit_id||"",text:p.text})}>
          <Icon name="edit" size={15}/></Button>}
        {correct && p.sender===by && p.ask_connection && !p.slack_root && !p.point &&
          <Button variant="ghost" size="icon-xs" title="Revise as a follow-up" aria-label="Revise as a follow-up"
            onClick={()=>correct(p)}><Icon name="edit" size={15}/></Button>}
        {onPin && <Button variant="ghost" size="icon-xs" aria-label={p.pinned ? "Unpin message" : "Pin message"}
          title={p.pinned ? "Unpin message" : "Pin message"} aria-pressed={!!p.pinned}
          onClick={() => onPin(p)}><Icon name="pin" size={15} /></Button>}
        <Actions post={p} channel={channel} saved={saved.has(p.id)} toggle={() => toggle(p.id)} onReact={onReact} />
        </div>
      </div>
      {manage && editing?.id===p.id && <div className={ui.body}>
        <Textarea autoFocus aria-label="Correct message" value={editing.text} maxLength={2000}
          onChange={e=>setEdit({...editing,text:e.target.value})} onKeyDown={e=>{if(e.key==="Escape") setEdit(undefined);}}/>
        <Button size="xs" variant="outline" disabled={!editing.text.trim() || busy} onClick={async()=>{
          if(await manage({action:"edit",post:p.id,version:editing.version,text:editing.text})) setEdit(undefined);
        }}>Save correction</Button>
        <Button size="xs" variant="ghost" onClick={()=>setEdit(undefined)}>Cancel</Button>
      </div>}
      {!!p.history?.length && <details className={ui.body}><summary>Edited · Previous versions</summary>
        {p.history.map((v,i)=><p key={i}>{v}</p>)}</details>}
      {p.analysis_state && <AnalysisProgress key={p.id} post={p} manage={room?.writable === false ? undefined : manage} busy={busy} />}
      {p.evidence && <EvidenceTag data={p.evidence} />}
      {p.method && !p.failed && !p.unverified && <div className={ui.trace}>{p.method==="calculation"
        ? "Calculated from saved values" : p.method==="breakdown" ? "Live breakdown · Both days reconciled"
        : "Analyst assessment · Check evidence before attributing cause"}</div>}
      {p.check && <div className={ui.trace}>
        <strong>{p.check==="mix" ? "Campaign mix" : "Attribution coverage"}</strong>
        {p.constraints && <span>{p.constraints}</span>}
        {p.agent && <span>{p.failed || p.unverified ? "Unresolved" : "Independent finding"} · No combined conclusion</span>}
      </div>}
      {p.text !== p.attachment?.name &&
        <div className={styles.text + " " + ui.body}>{richText(content.get(p.id)!, highlight)}</div>}
      {(p.agent || p.watch_event) && !!p.warnings?.length && <div className={ui.body}>{p.warnings.map(note => <p key={note}>{note}</p>)}</div>}
      {p.watch_source && p.watch_agent && <Suspense fallback={null}>
        <Watch source={p.watch_source} agent={p.watch_agent} revision={p.watch_event}/>
      </Suspense>}
      {source && p.agent && <Suspense fallback={<p>Opening saved answer…</p>}>
        <SlackAnswer post={p} analyze={analyze ?? (reply ? () => reply(source) : undefined)} />
      </Suspense>}
      {p.agent && <Evidence post={p} by={by} />}
      {p.method==="analysis" && !filtering && <Opinions posts={posts} answer={p} />}
      {p.shared && <Suspense fallback={null}><Shared content={p.shared} post={p} /></Suspense>}
      {p.method==="breakdown" && p.grid && !p.unverified && !p.failed
        ? <Suspense fallback={null}><Breakdown post={p} connection={posts.find(q=>q.id===p.answer_to)?.ask_connection}/></Suspense>
        : !source && p.agent && p.grid && <PointTools post={p} />}
      {conversation && <a href={p.conversation} target="_blank" rel="noopener noreferrer">
        Open conversation on {highlight(conversation.hostname)} · linked by {highlight(participantName(p.by))}
      </a>}
      {p.attachment && <div className={ui.attachment}>
        <Button type="button" size="sm" variant="outline" disabled={!onDownload}
          aria-label={"Download " + p.attachment.name} title={p.attachment.name} onClick={() => onDownload?.(p)}>
          <Icon name="download" size={16} />
          <span>{highlight(p.attachment.name)}</span>
        </Button>
        {formatFileSize(p.attachment.size)}
      </div>}
      {!!p.reactions?.length && <div className={ui.reactions}>{p.reactions.map(r =>
        <Button key={r.emoji} variant="secondary" size="xs" aria-pressed={r.mine} disabled={!onReact}
          title={onReact ? (r.mine ? "Remove reaction" : "Add reaction") : undefined}
          onClick={() => onReact?.(p.id, r.emoji)}>{r.emoji} {r.count}</Button>)}</div>}
    </div>;
  }
  const unavailable = target && !found && <div role="status">Linked message outside available records.</div>;
  if (!posts.length) return <div className={styles.empty}>
    {unavailable}{limited ? "No messages in the available records." : "No messages yet."}
  </div>;
  return <>
    <div className={ui.tools}>
      <Input type="search" aria-label="Search messages" placeholder={focused ? "Search this thread" : "Search messages"} leading={<Icon name="search" />}
        title={'Search words, "exact phrases" or from:me'} className={ui.search} value={query}
        onChange={e => { setTarget(""); search(e.target.value); }}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === "Escape") { e.preventDefault(); jump(); }
          if (e.key === "Enter" && results.length) { e.preventDefault(); jump(results[0].id); }
        }} />
      <Button variant="secondary" size="xs" title="Mentions of you" aria-pressed={mentions}
        onClick={() => { setTarget(""); filterMentions(!mentions); }}>
        <span aria-hidden="true">@</span>Mentions
      </Button>
      <Button variant="secondary" size="xs" aria-pressed={savedOnly} title={manage?"Saved messages":"Saved in this browser"}
        onClick={() => { setTarget(""); filterSaved(!savedOnly); }}><Icon name="bookmark" />Saved</Button>
      {firstUnread && manage && !focused && firstUnread!==incoming &&
        <Button variant="ghost" size="xs" onClick={()=>jump(firstUnread.id)}>First unread</Button>}
      {fresh && !focused && <Button size="xs" variant="outline" onClick={() => incomingId && void acknowledge(incomingId,cursor)}>
        Mark channel read
      </Button>}
    </div>
    {unavailable}
    {failed && <p role="alert">Couldn’t save your read position. Try marking the channel read again.</p>}
    {error && <p role="alert">This browser couldn’t access saved messages.</p>}
    {filtering && <div className={ui.tools}>
      <span role="status">{results.length ? results.length + (results.length === 1 ? " result" : " results") :
        "No matches"}{limited && " in available records"}</span>
      <Button variant="link" size="xs" onClick={() => jump()}>Clear filters</Button>
    </div>}
    <div className={styles.timeline} ref={bottom} onScroll={e => {
      const el = e.currentTarget;
      follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 85;
    }} data-filtering={filtering || undefined} data-focused={focused || undefined}>
    {(filtering ? results : posts).map((p, index, list) => {
      if (!focused && !filtering && p.reply_to && roots.has(p.reply_to)) return null;
      const thread = !focused && !filtering ? replies.get(p.id) : undefined;
      // Leave the original chart in the conversation. Keep follow-ups together
      // in its own thread unless a search or a message link needs to show them.
      const compact = p.slack_root && reply && thread && thread.length > 1 &&
        !thread.some(r => r.id === target);
      const day = new Date(p.at);
      const newDay = !filtering && Number.isFinite(day.valueOf()) && (!index ||
        new Date(list[index-1].at).toDateString() !== day.toDateString());
      return <article className={`aug-item ${styles.thread} ${ui.thread}`} key={p.id} data-testid="channel-thread">
        {newDay && <div className={ui.day}>{day.toDateString() === new Date().toDateString()
          ? "Today" : day.toLocaleDateString(undefined, {weekday:"long",month:"short",day:"numeric",year:"numeric"})}</div>}
        {p.reply_to && !roots.has(p.reply_to) && <p>Original message outside available records.</p>}
        {message(p)}
        {thread && <div className={styles.replies + " " + ui.replies}>
          {(compact ? thread.filter(r => r.answer_to === p.id) : thread).map(message)}
        </div>}
        {filtering ? <Button size="xs" variant="link" onClick={() => jump(p.id)}>Jump to message</Button> :
          reply && !p.reply_to && <Button size="xs" variant="link" onClick={() => reply(p)}>
            {compact ? `View thread · ${thread!.length} replies` : thread ? `Reply in thread (${thread.length})` : "Reply"}
          </Button>}
      </article>;
    })}
    </div>
  </>;
}

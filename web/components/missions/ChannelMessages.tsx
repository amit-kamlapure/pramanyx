"use client";

import { Popover } from "@radix-ui/themes";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { formatCount, formatTableNumber, formatFileSize, formatTimestamp } from "@/lib/format";
import type { MissionDiscussion } from "@/lib/record";
import { unread, type useReadPositions } from "./channelState";
import styles from "./ChannelMessages.module.css";
import ui from "./ChannelThread.module.css";

export type Post = MissionDiscussion["posts"][number];
export const position = (post: Post) => post.at + "/" + post.id;

type Props = {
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

export function ChannelMessages(props: Props) {
  // Remount even on an in-place reader change. Never reuse private filters or bookmarks.
  const scope = "pramanyx.channel.saved." + JSON.stringify([props.reader, props.channel]);
  return <Messages key={scope} scope={scope} {...props} />;
}

function Messages({ posts, reader, channel, by, limited, reply, mark, onReact, onDownload, onPin, scope }: Props & { scope: string }) {
  const [failed, fail] = useState(false);
  const [query, search] = useState("");
  const [savedOnly, filterSaved] = useState(false);
  const [mentions, filterMentions] = useState(false);
  const { saved, toggle, error } = useSaved(scope);
  const filtering = !!query.trim() || savedOnly || mentions;
  const [target, setTarget] = useState(() => {
    if (typeof window === "undefined") return "";
    const linked = new URLSearchParams(window.location.search).get("missionMessage");
    return linked?.startsWith(channel + ".") ? linked.slice(channel.length + 1) : "";
  });
  const bottom = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const latest = posts.at(-1)?.id;
  useEffect(() => {
    const node = bottom.current;
    if (node && !target && !filtering && follow.current) node.scrollTop = node.scrollHeight;
  }, [latest, filtering, target]);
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
  const fresh = cursor && unread(reader, channel, cursor);
  useEffect(() => {
    if (filtering || !fresh || !last.current || !cursor || failed || !window.IntersectionObserver) return;
    // A background tab, unopened channel or a reader still up the page stays unread.
    let visible = false;
    const seen = () => {
      if (visible && !document.hidden) fail(!mark(reader, channel, cursor));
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
  }, [reader, channel, cursor, fresh, mark, failed, filtering]);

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
    const conversation = p.conversation && webLink(p.conversation);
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
        {onPin && <Button variant="ghost" size="icon-xs" aria-label={p.pinned ? "Unpin message" : "Pin message"}
          title={p.pinned ? "Unpin message" : "Pin message"} aria-pressed={!!p.pinned}
          onClick={() => onPin(p)}><Icon name="pin" size={15} /></Button>}
        <Actions post={p} channel={channel} saved={saved.has(p.id)} toggle={() => toggle(p.id)} onReact={onReact} />
        </div>
      </div>
      {p.text !== p.attachment?.name &&
        <div className={styles.text + " " + ui.body}>{richText(content.get(p.id)!, highlight)}</div>}
      {p.agent && !!p.warnings?.length && <div className={ui.body}>{p.warnings.map(note => <p key={note}>{note}</p>)}</div>}
      {p.agent && <Evidence post={p} by={by} />}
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
      <Input type="search" aria-label="Search messages" placeholder="Search messages" leading={<Icon name="search" />}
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
      <Button variant="secondary" size="xs" aria-pressed={savedOnly} title="Saved in this browser"
        onClick={() => { setTarget(""); filterSaved(!savedOnly); }}><Icon name="bookmark" />Saved</Button>
      {fresh && <Button size="xs" variant="outline" onClick={() => fail(!mark(reader, channel, cursor))}>
        Mark channel read
      </Button>}
    </div>
    {unavailable}
    {failed && <p role="alert">This browser couldn’t save your read position.</p>}
    {error && <p role="alert">This browser couldn’t access saved messages.</p>}
    {filtering && <div className={ui.tools}>
      <span role="status">{results.length ? results.length + (results.length === 1 ? " result" : " results") :
        "No matches"}{limited && " in available records"}</span>
      <Button variant="link" size="xs" onClick={() => jump()}>Clear filters</Button>
    </div>}
    <div className={styles.timeline} ref={bottom} onScroll={e => {
      const el = e.currentTarget;
      follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 85;
    }} data-filtering={filtering || undefined}>
    {(filtering ? results : posts).map(p => {
      if (!filtering && p.reply_to && roots.has(p.reply_to)) return null;
      const thread = !filtering && replies.get(p.id);
      return <article className={`aug-item ${styles.thread} ${ui.thread}`} key={p.id} data-testid="channel-thread">
        {p.reply_to && !roots.has(p.reply_to) && <p>Original message outside available records.</p>}
        {message(p)}
        {thread && <div className={styles.replies + " " + ui.replies}>{thread.map(message)}</div>}
        {filtering ? <Button size="xs" variant="link" onClick={() => jump(p.id)}>Jump to message</Button> :
          reply && !p.reply_to && <Button size="xs" variant="link" onClick={() => reply(p)}>
            {thread ? `Reply in thread (${thread.length})` : "Reply"}
          </Button>}
      </article>;
    })}
    </div>
  </>;
}

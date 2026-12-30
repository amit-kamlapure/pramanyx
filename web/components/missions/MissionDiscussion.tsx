"use client";

import { useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useExperience } from "@/lib/profiles";
import { participantName, parts, ChannelMessages, MessagePreview, position, type Post } from "./ChannelMessages";
import { CollabDrafts, unread, useLiveChannel, useChannelRead, useChannelRefresh, useReadPositions } from "./channelState";
import styles from "./ChannelMessages.module.css";
import { Gate, Section, useLoad } from "@/components/record/kit";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatTableNumber, formatTimestamp } from "@/lib/format";
import { MessageField, type Upload } from "./MessageField";
import { PointAnalysisContext, type PointAnalysisActions } from "./PointAnalysis";
import { getActiveWorkspace } from "@/lib/workspace";
import { collabHub, RecordError, askCollab, type CollabAgent, channelFile, privateDiscussion, teamDiscussion, channelDiscussion, type MissionChannel, missionDiscussion, postDiscussion, type MissionDetail, type OutcomeComparison } from "@/lib/record";

const row = { display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" } as const;
const number = (n?: number | null) => n == null ? "unknown" : formatTableNumber(n);
const valid = (s: string) => !!s.trim() && Number.isFinite(Number(s));

function Comparison({ item, m, save, busy }: {
  item: OutcomeComparison; m: MissionDetail; save: (data: object) => Promise<boolean>; busy: boolean;
}) {
  const { limits, usage, outcome, checks, decision, actual, baseline } = item;
  const [base, setBase] = useState("");
  const [direction, setDirection] = useState(m.objective.direction || "up");
  const [cost, setCost] = useState("");
  const [time, setTime] = useState("");
  const [evidence, setEvidence] = useState("");
  const { canWrite } = useExperience();
  const canSave = valid(cost) && valid(time) && Number(cost) >= 0 && Number(time) >= 0 &&
    (limits ? !!evidence.trim() : valid(base));
  return <div className="aug-item aug-fs-sm" data-testid="mission-comparison" style={{ display: "grid", gap: 6 }}>
    <strong>{item.question} · {decision} · Result {item.result}</strong>
    {item.withheld ? <div>Outcome evidence withheld.</div> : <>
      <div>{limits && limits.revision !== m.version ? `Mission v${limits.revision}` : [m.objective.metric, m.objective.unit].join(" ")} · Measured {number(actual)} · Baseline {number(baseline)}
        {limits && ` (${limits.direction})`} · Change {number(item.delta)} · {checks.metric}</div>
      {outcome && <div>Outcome {outcome} · {item.measured}
        {item.booked_baseline != null && item.booked_baseline !== baseline &&
          <> · Booked baseline {number(item.booked_baseline)} differs from the pre-recorded comparison.</>}</div>}
      {limits && <>
        <div>Cost (USD) {number(usage?.cost)} / {number(limits.cost)} · {checks.cost}
          {" · "}Service (seconds) {number(usage?.seconds)} / {number(limits.seconds)} · {checks.service}</div>
        <div>Limits set by {limits.by} · {formatTimestamp(limits.at)} · decision {item.source}</div>
      </>}
      {usage && <div>Reported by {usage.by} · {formatTimestamp(usage.at)} · {usage.evidence}</div>}
      {!outcome && <div>Book the measured result under Open decision. Missing measurements stay unknown.</div>}
      {!!outcome && !limits && <div>No limits recorded before measurement.</div>}
      {canWrite && ((!limits && !outcome) || (limits && actual != null && !usage)) && <>
        <div>{limits ? "Report observed cost and elapsed service time." : "Set comparison limits once, before booking an outcome."}</div>
        <div style={row}>
          {!limits && <>
            <label>Baseline<Input type="number" aria-label="Comparison baseline" value={base} onChange={e => setBase(e.target.value)} /></label>
            <label>Goal<SelectField aria-label="Comparison goal" value={direction} onChange={e => setDirection(e.target.value)}>
              <option value="up">Increase</option><option value="down">Decrease</option><option value="hold">Hold</option>
            </SelectField></label>
          </>}
          <label>{limits ? "Cost" : "Cost limit"} (USD)
            <Input type="number" min="0" value={cost} onChange={e => setCost(e.target.value)} /></label>
          <label>{limits ? "Service" : "Service limit"} (seconds)
            <Input type="number" min="0" value={time} onChange={e => setTime(e.target.value)} /></label>
          {limits && <label>Evidence<Input value={evidence} maxLength={500} onChange={e => setEvidence(e.target.value)} /></label>}
          <Button size="xs" disabled={busy || !canSave} onClick={() => save({
            decision, cost: Number(cost), seconds: Number(time),
            ...(limits ? { kind: "usage", outcome, evidence } : { kind: "limits", baseline: Number(base), direction }),
          })}>{limits ? "Record usage" : "Record limits"}</Button>
        </div>
      </>}
    </>}
  </div>;
}

function linkedMessage(channel: string | null) {
  const params = new URLSearchParams(window.location.search);
  const link = params.get("missionMessage");
  if (!channel || params.get("missionChannel") !== channel || !link?.startsWith(channel + ".")) return;
  return /^[\w-]+\.[\w-]+$/.test(link) && link.length <= 256 ? link : undefined;
}

export function MissionDiscussion({ m, refresh }: { m: MissionDetail; refresh: unknown }) {
  const load = useLoad(() => {
    const params = new URLSearchParams(window.location.search);
    return missionDiscussion(m.id, params.get("id") === m.id ? linkedMessage(params.get("missionChannel")) : undefined);
  }, [m.id, refresh]);
  return <Gate load={load} what="mission discussion">{data =>
    <Thread key={m.id} mission={m.id} m={m} data={data} loading={load.loading} reload={load.reload} />
  }</Gate>;
}

export function ChannelReader({ channel, creating, children, agents, conn }: {
  agents?: CollabAgent[]; conn?: string;
  channel: MissionChannel; creating: boolean; children: ReactNode;
}) {
  const connection = channel.private ? channel.connections[0] : undefined;
  const read = useMemo(() => {
    const fetchRoom = connection ? privateDiscussion(connection) : channel.team ? teamDiscussion : channelDiscussion;
    return (id: string, workspace: string, signal: AbortSignal) =>
      fetchRoom(id, workspace, signal, linkedMessage(channel.id));
  }, [connection, channel.team, channel.id]);
  const load = useChannelRead(read, channel.mission);
  if (!load.data) return <Gate load={load} what="channel">{() => null}</Gate>;
  return <Thread agents={agents} connectionId={conn} key={channel.mission} mission={channel.mission} channelInfo={channel} creating={creating}
    data={load.data} loading={load.loading} reload={load.reload} failure={load.error}>{children}</Thread>;
}

function Thread({ m, mission, data, loading, reload, channelInfo, creating, children, failure, agents = [], connectionId }: {
  agents?: CollabAgent[]; connectionId?: string;
  mission: string; m?: MissionDetail; data: Awaited<ReturnType<typeof channelDiscussion>> & { comparisons?: OutcomeComparison[] };
  channelInfo?: MissionChannel; creating?: boolean; children?: ReactNode;
  loading: boolean; reload: () => void; failure?: string;
}) {
  const { canWrite, canAnalyze, allows, workspace } = useExperience();
  const [details, inspect] = useState(false);
  const drafts = useContext(CollabDrafts);
  const draftKey = (id: string) => JSON.stringify([data.reader, data.audience, mission, id]);
  function resume(id?: string) {
    if (!id || !channelInfo || !canWrite || channelInfo.reader !== data.reader) return;
    const draft = drafts?.get(draftKey(id));
    if (!draft) return;
    const reply = data.posts.find(p => p.id === draft.replyId);
    // Never turn an unavailable thread reply into a top-level post.
    if (draft.replyId && !reply) return;
    return { ...draft, reply };
  }
  const [initial] = useState(() => creating ? undefined : resume(channelInfo?.id));
  const [reply, setReply] = useState<Post | undefined>(() => {
    if (initial || !(channelInfo?.private || channelInfo?.team) || !canWrite) return initial?.reply;
    const params = new URLSearchParams(window.location.search);
    const linked = linkedMessage(channelInfo.id);
    const target = data.posts.find(p => (p.channel || "General") === channelInfo.name &&
      linked === channelInfo.id + "." + p.id);
    if (!target || (!target.slack_root && params.get("thread") !== "1")) return;
    return target.reply_to ? data.posts.find(p => p.id === target.reply_to && !p.reply_to &&
      (p.channel || "General") === channelInfo.name) : target;
  });
  const composer = useRef<HTMLDivElement>(null);
  const mark = useReadPositions();
  // A thread refresh can resolve a newer mission than the one open in the reader.
  // Never rebind an in-progress message or comparison to its new audience token.
  const [audience] = useState(data.audience);
  const [upload, attach] = useState<Upload | undefined>(initial?.upload);
  const [text, edit] = useState(initial?.text ?? "");
  const [conversation, setConversation] = useState(initial?.conversation ?? "");
  const [handoff, setHandoff] = useState(initial?.handoff ?? false);
  const [linkStatus, setLinkStatus] = useState("");
  const [channel, select] = useState<string | null>(() => {
    const params = new URLSearchParams(window.location.search);
    const requested = channelInfo?.id ?? params.get("missionChannel");
    if (creating && channelInfo && data.channels.some(c => c.id === requested)) return "";
    return requested ? data.channels.find(c => c.id === requested)?.name ?? null : "General";
  });
  const [draft, setDraft] = useState("");
  const active = channel || draft.trim();
  const current = data.channels.find(c => c.name === active);
  const posts = data.posts.filter(p => (p.channel || "General") === active);
  // Mission reviews keep unrelated decisions visible while drafting a reply.
  const focused = channelInfo?.private || channelInfo?.team ? reply : undefined;
  const threadPosts = focused ? posts.filter(p => p.id === focused.id || p.reply_to === focused.id) : posts;
  const missionLink = "/?tab=missions&id=" + encodeURIComponent(mission);
  const team = !!channelInfo?.team;
  const privateConn = channelInfo?.private ? channelInfo.connections[0] : undefined;
  const channelLink = current && (team || privateConn ? "/coworker?view=channels&conn=" + encodeURIComponent(privateConn || mission) : missionLink)
    + "&missionChannel=" + current.id + (team || privateConn ? "&workspace_id=" + encodeURIComponent(workspace) : "");
  const conn = m?.scope.connections[0];
  const incoming = new Map<string, string>();
  for (const p of data.posts) {
    if (p.sender !== data.by) incoming.set(p.channel || "General", position(p));
  }
  const validChannel = /^[\p{L}\p{N}_][\p{L}\p{N}_ .-]{0,47}$/u.test(active);
  function chooseChannel(value: string) {
    const previous = value === active ? undefined : resume(data.channels.find(c => c.name === value)?.id);
    select(value);
    setReply(previous?.reply);
    setHumanOnly(previous?.humanOnly ?? false);
    if (value !== active) {
      edit(previous?.text ?? "");
      setConversation(previous?.conversation ?? "");
      setHandoff(previous?.handoff ?? false);
      attach(previous?.upload);
    }
    setDraft("");
    setError("");
    setLinkStatus("");
  }
  async function send(data: object) {
    if (validChannel && await save({ ...data, channel: active })) {
      if (!focused) chooseChannel(active);
      return true;
    }
    return false;
  }
  const [error, setError] = useState("");
  const [asking, setAsking] = useState("");
  const retry = useRef<{ key: string; id: string } | null>(null);
  const pointRetries = useRef(new Map<string,string>());
  const [humanOnly, setHumanOnly] = useState(initial?.humanOnly ?? false);
  const direct = channelInfo?.agent;
  const handles = new Set(parts(text, data.by).filter(p => p.kind === "mention").map(p => p.text.slice(1).toLowerCase()));
  const mentions = agents.filter(a => handles.has(a.handle.toLowerCase()));
  const previousQuestions = new Set(posts.filter(p => p.ask_connection === connectionId).map(p => p.id));
  const prior = reply && posts.filter(p => p.reply_to === reply.id && p.agent && p.answer_to && previousQuestions.has(p.answer_to)).at(-1);
  const inferred = prior && agents.find(a => a.id === (prior.routed ? "coworker" : prior.agent));
  const agent = handoff ? undefined : direct || mentions[0] || (!humanOnly && inferred) || undefined;
  const [pending, setPending] = useState(false);
  const busy = pending || loading;
  const stale = data.audience !== audience || data.mission !== mission ||
    (channelInfo && channelInfo.reader !== data.reader);
  async function manage(change: {action:string; [key:string]:unknown}) {
    if (!current || !connectionId || !canWrite || stale || failure || getActiveWorkspace() !== workspace) return false;
    const reading = change.action === "read";
    try {
      if (!reading) { setPending(true); setError(""); }
      await collabHub(connectionId,workspace,"manage",{
        ...change,channel:active,subject:mission,audience,destination:team?"team":privateConn?"private":"mission"
      });
      if (!reading) reload();
      return true;
    } catch (err) {
      if (!reading) setError(err instanceof RecordError ? err.message : "Couldn’t save this change. Try again.");
      return false;
    } finally {
      if (!reading) setPending(false);
    }
  }
  const sync = current?.saved && canWrite && connectionId && !failure && !stale ? manage : undefined;
  const writable = canWrite && current?.writable !== false;
  const paused = !!stale || busy || !!failure || (!!m && !!(text || conversation || error || upload || reply));
  useLiveChannel(mission, team, privateConn, data.cursor, paused, reload);
  useChannelRefresh(reload, paused, m ? 30000 : 8000);
  useEffect(() => {
    if (!asking || !channelInfo) return;
    const update = window.setInterval(reload, 3500);
    return () => window.clearInterval(update);
  }, [asking, channelInfo, reload]);
  const currentId = current?.id;
  const cacheKey = channelInfo && channel && currentId ? draftKey(currentId) : undefined;
  useEffect(() => {
    if (!drafts || !cacheKey) return;
    if (asking || failure || stale || !canWrite || !(text || reply || upload || conversation)) {
      drafts.delete(cacheKey);
      return;
    }
    drafts.set(cacheKey, { text, replyId: reply?.id, humanOnly, upload, conversation, handoff });
  }, [asking, drafts, cacheKey, failure, stale, canWrite, text, reply, humanOnly, upload, conversation, handoff]);
  useEffect(() => {
    if (!channelInfo || !currentId || !channel || stale || failure) return;
    const url = new URL(window.location.href);
    if (url.searchParams.get("missionChannel") === currentId && url.searchParams.get("view") === "channels") return;
    url.searchParams.set("view", "channels");
    url.searchParams.set("missionChannel", currentId);
    url.searchParams.delete("missionMessage");
    window.history.replaceState(null, "", url);
    window.dispatchEvent(new Event("coworker-channel-change"));
  }, [channelInfo, channel, currentId, stale, failure]);
  useEffect(() => {
    if (channelInfo && (stale || failure)) window.dispatchEvent(new Event("coworker-channel-change"));
  }, [channelInfo, stale, failure]);
  if (failure) return <div role="alert">Couldn’t refresh this channel. {failure}.{" "}
    <Button disabled={loading} onClick={reload}>Retry</Button>
  </div>;
  if (stale) return <Section label="Mission thread">
    <div role="alert">Mission or audience changed. Review the latest mission before posting.</div>
    {text && <p className="break-words">Unsent draft · {text}</p>}
    {conversation && <p className="break-words">Unsent link · {conversation}</p>}
    <Button size="xs" onClick={() => window.location.reload()}>Reload mission and discard drafts</Button>
  </Section>;
  if (channel === null) return <Section label="Mission thread">
    <div role="alert">This channel is unavailable to the current audience.</div>
    <Button size="xs" onClick={() => chooseChannel("General")}>Open General</Button>
  </Section>;
  async function save(data: object) {
    setPending(true); setError("");
    try {
      await postDiscussion(mission, audience, data, team, privateConn);
      reload();
      window.dispatchEvent(new Event("coworker-channel-change"));
      return true;
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); return false; }
    finally { setPending(false); }
  }
  async function download(post: Post) {
    try {
      const file = await channelFile(mission, team, privateConn, post.id, workspace, new AbortController().signal);
      if (getActiveWorkspace() !== workspace || !composer.current?.isConnected && canWrite) return;
      const bytes = Uint8Array.from(atob(file.data), c => c.charCodeAt(0));
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
      a.download = file.name;
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    } catch { setError("Unable to download. Check your access and try again."); }
  }
  const locked = !!text || !!conversation || !!reply || !!upload;
  const Frame = channelInfo ? ChannelFrame : Section;
  const interrupted = channelInfo && (!locked || focused && !text && !upload && !conversation) && !busy && threadPosts.find(p =>
    p.retry_id && p.by === data.by && p.ask_connection === connectionId && p.addressed);
  async function ask(target: CollabAgent, resumePost?: Post) {
    if (!connectionId || !channelInfo || busy) return;
    const message = resumePost?.text ?? text.trim();
    const root = resumePost ? resumePost.reply_to : reply?.id;
    if (workspace !== getActiveWorkspace()) { setError("Workspace changed. Reopen this conversation."); return; }
    const key = JSON.stringify([workspace, connectionId, mission, audience, active, target.id, message, root]);
    const id = resumePost?.retry_id ?? (retry.current?.key === key ? retry.current.id : crypto.randomUUID().replaceAll("-", ""));
    retry.current = { key, id };
    setPending(true); setError(""); setAsking(target.name);
    if (cacheKey) drafts?.delete(cacheKey);
    edit(""); if (!focused) setReply(undefined);
    try {
      await askCollab(connectionId, workspace, {
        destination: team ? "team" : privateConn ? "private" : "mission", subject: mission, audience,
        channel: active, target: target.id, text: message, reply_to: root || "",
        ...(resumePost?.point && {point:resumePost.point, check:resumePost.check}),
        request_id: id,
      });
      retry.current = null;
      setHumanOnly(false);
      window.dispatchEvent(new Event("coworker-channel-change"));
    } catch (e) {
      if (!resumePost && workspace === getActiveWorkspace()) {
        edit(text); setReply(reply);
      }
      setError(e instanceof RecordError && !e.message.startsWith("{") ? e.message :
        "Couldn’t reach this agent. Check the thread before retrying.");
    } finally { setAsking(""); setPending(false); reload(); }
  }
  const runPoint: PointAnalysisActions["run"] = async (root, point, message, targets, checks) => {
    if (pending || !connectionId || !current || !canWrite || workspace !== getActiveWorkspace()) return false;
    const parent = posts.find(p => p.id === root && !p.reply_to);
    if (!parent || (!team && !direct)) return false;
    const selected = targets.map(id => (direct ? [direct] : agents).find(a=>a.id===id));
    if (selected.some(a=>!a) || (targets.length && !canAnalyze)) {
      setError("Access changed. Reopen the conversation."); return false;
    }
    const base = {channel:active, text:message, reply_to:root, point};
    if (!targets.length) {
      if (!team || !await save({kind:"message", ...base})) return false;
    } else {
      setPending(true); setError(""); setAsking(selected.map(a=>a?.name).join(" and "));
      try {
        const results = await Promise.allSettled(targets.map((target,index)=>{
          const contract = checks ? index === 0
            ? {check:"mix", text:"How much of the rate change came from campaign mix and how much from performance within groups?"}
            : {check:"coverage", text:"Were the same eligible sessions measured in both periods?"} : {};
          const body = {...base, ...contract, destination: team ? "team" : "private", subject:mission, audience,target};
          const key = JSON.stringify(body);
          const id = pointRetries.current.get(key) || crypto.randomUUID().replaceAll("-","");
          pointRetries.current.set(key,id);
          return askCollab(connectionId,workspace,{...body,request_id:id});
        }));
        if (results.some(result=>result.status==="rejected")) {
          setError("An analyst couldn’t respond. Retry the same selection to resume without duplicating answers.");
          return false;
        }
        pointRetries.current.clear();
      } finally {
        setAsking(""); setPending(false); reload();
        window.dispatchEvent(new Event("coworker-channel-change"));
      }
    }
    if (!focused && !locked && workspace === getActiveWorkspace() && composer.current?.isConnected) {
      const url = new URL(location.href);
      url.searchParams.set("missionMessage", current.id + "." + root);
      url.searchParams.set("thread", "1");
      window.history.replaceState(null,"",url);
      setReply(parent);
    }
    return true;
  };
  const sendMessage = async () => {
    if (busy || !validChannel || (!text.trim() && !upload) || (handoff && !conversation.trim())) return;
    if (agent && connectionId && channelInfo) {
      if (mentions.length > 1) { setError("Choose one agent per question."); return; }
      if (upload) { setError("Post the file separately. Agents only receive your question."); return; }
      await ask(agent);
      return;
    }
    if (await send({ kind: handoff ? "handoff" : "message", text: text.trim() || upload?.name, ...(upload && { attachment: upload }),
      ...(handoff && { conversation }), ...(reply && { reply_to: reply.id }) })) {
      if (cacheKey) drafts?.delete(cacheKey);
      edit(""); attach(undefined); setConversation(""); setHandoff(false);
    }
  };
  return <div className={channelInfo ? styles.coworker : undefined}>
    {children}
    <Frame label={privateConn ? channelInfo!.title : channelInfo ? (channel ? "# " + channel : "New channel") : "Mission thread"} action={<Button variant="ghost" size="xs" disabled={busy} aria-label="Refresh thread" title="Refresh thread" onClick={() => { setError(""); reload(); }}>{channelInfo ? <Icon name="refresh" /> : "Refresh thread"}</Button>}>
      <div className={"aug-fs-sm " + (channelInfo ? styles.stream : "")} data-testid="mission-thread" style={{ display: "grid", gap: 8, overflowWrap: "anywhere" }}>
        <div className={channelInfo ? styles.channelHeader : undefined} style={row}>
          {privateConn && <h2 className="font-semibold"><Icon name="lock" size={15} /> {channelInfo?.title}</h2>}
          {focused && <div className={styles.threadBar}>
            <span>Thread · {Math.max(0,threadPosts.length - 1)} {threadPosts.length === 2 ? "reply" : "replies"}</span>
            <Button size="xs" variant="ghost" disabled={pending || !!text || !!upload || !!conversation}
              title={text || upload || conversation ? "Finish or clear this reply first" : "Return to the conversation"}
              onClick={() => {
                const url = new URL(location.href);
                url.searchParams.delete("missionMessage");
                url.searchParams.delete("thread");
                window.history.replaceState(null, "", url);
                setReply(undefined); setHumanOnly(false);
              }}><Icon name="back" size={14} />All messages</Button>
          </div>}
          {!privateConn && <SelectField style={{ maxWidth: "100%" }} aria-label={team ? "Team channel" : "Mission channel"} disabled={busy || locked} value={channel ? "#" + channel : ""} onChange={e => chooseChannel(e.target.value.slice(1))}>
            {data.channels.map(c => <option key={c.id} value={"#" + c.name}># {c.name}{channelInfo && unread(data.reader, c.id, incoming.get(c.name) || "", c.read_through) ? " · Unread" : ""}</option>)}
            {canWrite && <option value="">New channel…</option>}
          </SelectField>}
          {canWrite && !channel && <Input aria-label="Channel name" placeholder="Channel name" maxLength={48}
            disabled={busy || locked} value={draft} onChange={e => setDraft(e.target.value)} />}
          {!channel && draft && !validChannel && <span role="alert">Start with a letter or number. Use spaces, periods, hyphens or underscores.</span>}
          {canWrite && !channel && <Button size="xs" disabled={busy || locked || !validChannel}
            onClick={() => current ? chooseChannel(active) : send({ kind: "channel" })}>
            {current ? "Open channel" : "Create channel"}
          </Button>}
          {channel && channelLink && <>
            {m && allows("coworker") && <a href={"/coworker?view=channels&missionChannel=" + currentId +
              (conn ? "&conn=" + encodeURIComponent(conn) : "")}>Open in Coworker</a>}
            <Button size="xs" variant="ghost" onClick={async () => {
              try {
                await navigator.clipboard.writeText(new URL(channelLink, window.location.origin).href);
                setLinkStatus("Link copied. Only current participants can open it.");
              } catch { setLinkStatus("Copy the channel link manually."); }
            }} aria-label="Copy channel link" title="Copy channel link">{channelInfo ? <Icon name="copy" /> : "Copy channel link"}</Button>
            {linkStatus && <span role="status">{linkStatus} <a href={channelLink}>Channel link</a></span>}
          </>}
          {channelInfo && !team && !privateConn && <a href={channelLink || missionLink}>Open mission</a>}
          {channelInfo && <Button variant="ghost" size="xs" aria-label="Channel details" title="Channel details"
            aria-expanded={details} onClick={() => inspect(!details)}><Icon name="info" size={18} /></Button>}
        </div>
        {!team && !privateConn && <div className={styles.meta}>{channelInfo
          ? <><strong>{channelInfo.title}</strong> · Participants · {data.members.map(member => member.replace(/^user:/, "") + (member === data.by ? " (you)" : "")).join(", ")}</>
          : <>From {data.by} · Audience {data.members.join(", ")}</>} · Messages cannot approve actions.</div>}
        {data.limited && <div>Some records may be outside the scan limit.</div>}
        {channel && current && <PointAnalysisContext.Provider value={writable && connectionId && (team || direct && canAnalyze)
          ? {agents:canAnalyze ? (direct ? [direct] : agents) : [],team,busy:pending,run:runPoint,
            watch:canAnalyze && allows("catalog") ? {connection:connectionId,workspace,audience} : undefined} : null}>
          <ChannelMessages key={current.id + (focused?.id ?? "")}
          room={current} manage={sync} busy={pending}
          correct={direct && writable && !pending && !text && !upload ? post => {
            const root=posts.find(p=>p.id===(post.reply_to||post.id));
            if (!root) return;
            setReply(root); edit(post.text); setHumanOnly(false);
            composer.current?.querySelector<HTMLTextAreaElement>("[data-message]")?.focus();
          } : undefined}
          posts={threadPosts} reader={data.reader} focused={focused?.id}
          analyze={focused ? () => composer.current?.querySelector<HTMLTextAreaElement>("[data-message]")?.focus() : undefined}
          channel={current.id} by={data.by}
          onDownload={download}
          onPin={canWrite && !pending ? post => {
            void save({kind: "pin", channel: active, reply_to: post.id, active: !post.pinned});
          } : undefined}
          onReact={canWrite && !pending ? (id, emoji) => {
            const mine = posts.find(p => p.id === id)?.reactions?.some(r => r.mine && r.emoji === emoji);
            void save({ kind: "reaction", channel: active, text: emoji, reply_to: id, active: !mine });
          } : undefined} limited={data.limited} mark={mark}
          reply={writable && !locked && !pending ? root => {
            if (privateConn || team) {
              const url = new URL(location.href);
              // Keep a linked reply pinned across thread refreshes even outside the room scan.
              const linked = linkedMessage(current.id);
              if (!posts.some(p => p.reply_to === root.id && linked === current.id + "." + p.id)) {
                url.searchParams.set("missionMessage", current.id + "." + root.id);
              }
              url.searchParams.set("thread", "1");
              window.history.replaceState(null, "", url);
            }
            setReply(root); setHumanOnly(false);
            composer.current?.querySelector<HTMLTextAreaElement>("[data-message]")?.focus();
          } : undefined} /></PointAnalysisContext.Provider>}
        {current?.writable === false ? <p>{current.mode==="archived"?"Archived channel":"Only the channel owner can post here."}</p>
          : !canWrite ? <p>You have read-only access to this discussion.</p> : (channel || m) &&
          <div className={styles.composer} ref={composer}>
            {interrupted && <div className={styles.context}>
              <span>Answer interrupted · {interrupted.text}</span>
              <Button size="xs" onClick={() => {
                const target = [direct, ...agents].find(a => a?.id === interrupted.addressed);
                if (target) void ask(target, interrupted);
                else setError("That agent is no longer available.");
              }}>Retry answer</Button>
            </div>}
            {reply && !focused && <div className={styles.context}>
              <span>Replying to {participantName(reply.sender)} · {reply.text}</span>
              <Button size="xs" variant="ghost" disabled={pending} onClick={() => setReply(undefined)}>Cancel reply</Button>
            </div>}
            <div style={row}>
              {!direct && <Button size="xs" variant="ghost" disabled={busy || !validChannel || !!upload}
                aria-label={handoff ? "Remove link" : "Link conversation"} title={handoff ? "Remove link" : "Link conversation"}
                onClick={() => { setHandoff(!handoff); setConversation(""); setError(""); }}>
                {handoff ? "Remove link" : channelInfo ? <Icon name="link" size={17} /> : "Link conversation"}
              </Button>}
              {handoff && <>
                <Input style={{ flex: 1 }} aria-label="Conversation permalink" type="url" disabled={busy}
                  placeholder="Slack or Teams message, GitHub issue or pull request" maxLength={1000}
                  value={conversation} onChange={e => setConversation(e.target.value)} />
                <div>Share the permalink and summary with this channel only. Nothing is sent externally.
                  Use a direct link without access tokens. The other service controls access.</div>
              </>}
              {(agent || asking) && <div className={styles.route} role="status">
                <Icon name="agents" size={16} />
                {asking ? asking + " is working…" : direct ? "Private · " + direct.name : "Ask " + agent?.name}
                {!direct && !mentions.length && !pending && <Button size="xs" variant="ghost" onClick={() => setHumanOnly(true)}>Reply without agent</Button>}
              </div>}
              <MessageField direct={!!direct} agents={handoff || direct ? [] : agents} label={handoff ? "Handoff summary" : privateConn ? "Private message" : team ? "Team message" : "Mission message"}
                disabled={pending || !validChannel} upload={upload} attach={attach}
                people={direct ? [] : Array.from(new Set([...data.members, data.by, ...posts.map(p => p.sender)]))}
                text={text} edit={edit} handoff={handoff} send={sendMessage}
                placeholder={handoff ? "What needs follow-up?" : reply ? "Reply in thread" : privateConn ? "Message " + channelInfo?.title : "Message #" + active + (agents.length ? " · @ to mention a person or agent" : "")} />
              <Button size="sm" disabled={busy || !validChannel || (!text.trim() && !upload) || (handoff && !conversation.trim())}
                onClick={sendMessage} aria-label={handoff ? "Save handoff" : reply ? "Post reply" : "Post message"}>
                {handoff ? "Save handoff" : channelInfo ? <><Icon name="send" />{reply ? "Reply" : "Send"}</> : reply ? "Post reply" : "Post message"}
              </Button>
              {!reply && !team && !privateConn && <Button variant="outline" size="xs" disabled={busy || !validChannel || locked}
                onClick={() => send({ kind: "status" })}>Ask agent for status</Button>}
            </div>
          </div>}
      </div>
    </Frame>
    {details && channelInfo && <aside className={styles.details} aria-label="Channel details">
      <div style={row}><h2>Details</h2><span className="flex-1" />
        <Button variant="ghost" size="icon" aria-label="Close details" onClick={() => inspect(false)}><Icon name="close" /></Button>
      </div>
      <h3>{privateConn ? channelInfo.title : "# " + active}</h3>
      <p>{team ? "Shared with teammates who have matching access to this connection." :
        privateConn ? "Only the people in this conversation can read it." : channelInfo.title}</p>
      {current && sync && <Button variant="outline" disabled={pending} aria-pressed={current.muted}
        onClick={()=>void sync({action:"mute",active:!current.muted})}>
        {current.muted?"Include in catch-up":"Mute in catch-up"}</Button>}
      {current?.owner && <p>Owner · {participantName(current.owner)}</p>}
      {current?.owner===data.by && current && sync && <label>Posting
        <SelectField value={current.mode} disabled={pending} onChange={e=>void sync({
          action:"policy",version:current.policy_id,mode:e.target.value
        })}>
          <option value="open">All channel members</option>
          <option value="announcements">Owner only</option>
          <option value="archived">Archive · read only</option>
        </SelectField>
      </label>}
      <details open><summary>{team ? "Contributors" : "Participants"}</summary>
        {Array.from(new Set([...data.members, ...posts.map(p => p.sender)])).map(id => <p key={id}>{participantName(id)}{id === data.by && " (you)"}</p>)}
      </details>
      <details open><summary>Pinned messages</summary>
        {!posts.some(p => p.pinned) && <p>No pins yet.</p>}
        {posts.filter(p => p.pinned).map(p => <div key={p.id}><strong>{participantName(p.sender)}</strong><MessagePreview text={p.text} /></div>)}
      </details>
      <details open><summary>Shared files</summary>
        {!posts.some(p => p.attachment) && <p>No files yet.</p>}
        {posts.filter(p => p.attachment).map(p =>
          <Button key={p.id} variant="link" onClick={() => download(p)}><Icon name="download" />{p.attachment?.name}</Button>)}
      </details>
    </aside>}
    {error && <div role="alert">{error}</div>}
    {m && data.comparisons && <Section label="Outcome evaluation" meta="Compared with recorded limits">
      {!data.comparisons.length && <div className="aug-fs-sm">Unknown · Link a decision to compare its result.</div>}
      {data.comparisons.map(item => <Comparison key={item.decision + (item.limits?.id ?? "")}
        item={item} m={m} busy={busy} save={save} />)}
    </Section>}
  </div>;
}

function ChannelFrame({ label, action, children }: { label: string; action?: ReactNode; children: ReactNode }) {
  return <section className={styles.frame} aria-label={label}>
    <div className={styles.refresh}>{action}</div>
    {children}
  </section>;
}

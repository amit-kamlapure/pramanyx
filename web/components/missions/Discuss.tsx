"use client";

import { Dialog } from "@radix-ui/themes";
import { Chart } from "@/components/Chart";
import { Watch } from "./Watch";
import { BriefingMetric } from "./BriefingMetric";
import { PointAnalysis, isRevenueChange, usePointSelection } from "./PointAnalysis";
import type { Post } from "./ChannelMessages";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { useExperience } from "@/lib/profiles";
import { formatTimestampWithOffset } from "@/lib/format";
import { getActiveWorkspace } from "@/lib/workspace";
import { shareAnalysis, teamDiscussion, type SharedAnalysis, type ShareReview } from "@/lib/record";
import ui from "./ChannelThread.module.css";

function changeGrid(grid:{columns:string[];rows:unknown[][]}) {
  if (!isRevenueChange(grid)) return;
  return {columns:[grid.columns[0],grid.columns[3]],rows:grid.rows.map(r=>[r[0],r[3]])};
}

export function Breakdown({post,connection}:{post:Post;connection?:string}) {
  const {canWrite,canAnalyze} = useExperience();
  const grid = post.grid!;
  const chart = changeGrid(grid);
  const selection = usePointSelection(chart,"bar");
  return <div className={ui.slackAnswer}>
    {chart && <><strong>Revenue change by {chart.columns[0].toLowerCase()} · USD</strong>
      <span className={ui.trace}>{grid.columns[1]} compared with {grid.columns[2]} UTC</span>
      <Chart {...chart} chartType="bar" heightScale={0.8} onSelect={selection.onSelect} /></>}
    <PointAnalysis post={post} grid={grid} {...selection} />
    {connection && post.agent && canWrite && canAnalyze && <div>
      <Discuss connection={connection} answer={post.id} agent={post.agent} />
    </div>}
  </div>;
}

export function Shared({content,post}:{content:SharedAnalysis;post?:Post}) {
  const grid = "snapshot" in content ? content.snapshot : undefined;
  const chart = grid && changeGrid(grid);
  const limits = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!post && grid?.warnings.length) limits.current?.focus();
  },[post,grid]);
  const selection = usePointSelection(chart ?? grid,chart && "bar");
  if ("link" in content) return <a className={ui.privateLink} href={content.link}>Open original · Private access required</a>;
  const {at,scope,warnings,figures,columns,rows} = content.snapshot;
  return <div className={ui.snapshot}>
    <strong>Snapshot · {at.endsWith(" UTC") ? at : formatTimestampWithOffset(at)}</strong>
    {!!warnings.length && <div ref={limits} className={ui.limits} role="note"
      tabIndex={-1} aria-label="Result limitations">
      {warnings.map((w,i) => <p key={i}>{w}</p>)}
    </div>}
    {scope && <p>{scope}</p>}
    {content.snapshot.revision && <span>Revision {content.snapshot.revision} · {Object.entries(content.snapshot.versions ?? {})
      .map(([name,v]) => name+" v"+v).join(" · ")}</span>}
    {figures.map((f,i) => <div key={i}>{content.snapshot.revision ? <BriefingMetric label={f.label}/> : f.label} · <strong>{f.value}</strong> {f.note}</div>)}
    {!post && grid?.monitor && <small>Channel members can start a separate watch for this scope. Sharing does not start one.</small>}
    {post && rows.length>1 && columns.length>1 && <Chart columns={chart?.columns ?? columns} rows={chart?.rows ?? rows}
      chartType={chart ? "bar" : undefined} heightScale={0.84}
      showLabels={false} onSelect={selection.onSelect} />}
    {post && grid && <PointAnalysis post={post} grid={grid} {...selection} />}
    {post && grid?.monitor && <Watch source={post.id} agent={grid.monitor.agent}/>}
    {!!rows.length && <div className={ui.evidence}><table>
      <thead><tr>{columns.map((c,i) => <th key={i}>{c}</th>)}</tr></thead>
      <tbody>{rows.map((r,i) => <tr key={i}>{r.map((v,j) =>
        <td key={j}>{typeof v === "string" ? v : JSON.stringify(v)}</td>)}</tr>)}</tbody>
    </table></div>}
  </div>;
}

type Props = {connection:string; agent:string; answer:string};

export function Discuss(props:Props) {
  return <Dialog.Root>
    <Dialog.Trigger><Button variant="outline" size="xs">Discuss with team</Button></Dialog.Trigger>
    <Dialog.Content maxWidth="540px"><Review {...props} /></Dialog.Content>
  </Dialog.Root>;
}

function Review({connection,agent,answer}:Props) {
  const {workspace} = useExperience();
  const [rooms, setRooms] = useState<Awaited<ReturnType<typeof teamDiscussion>>>();
  const [destination, choose] = useState("");
  const [mode, select] = useState<"link"|"snapshot">("link");
  const [note, edit] = useState("");
  const [review, show] = useState<ShareReview>();
  const [posted, done] = useState("");
  const [error, fail] = useState("");
  const [busy, wait] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    teamDiscussion(connection,workspace,abort.signal).then(data => {
      if (!abort.signal.aborted) setRooms(data);
    }).catch(() => {if (!abort.signal.aborted) fail("Couldn’t load team channels.");});
    return () => abort.abort();
  },[connection,workspace]);
  async function submit() {
    if (!rooms || busy || !destination || !note.trim() || workspace !== getActiveWorkspace()) return;
    wait(true); fail("");
    try {
      const result = await shareAnalysis(connection,workspace,{agent,answer,audience:rooms.audience,
        destination,note,mode,confirm:review?.digest});
      if ("id" in result) done(result.id);
      else show(result);
    } catch (e) {
      fail(e instanceof Error ? e.message : "Check your channel before retrying.");
    } finally { wait(false); }
  }
  const url = new URLSearchParams({view:"channels",workspace_id:workspace,conn:connection,
    missionChannel:destination,missionMessage:destination+"."+posted});
  return <div className={ui.share}>
    <Dialog.Title>{posted ? "Shared" : review ? "Review before sharing" : "Discuss with team"}</Dialog.Title>
    <Dialog.Description>Only members with access to this team channel can read your post. Your private conversation stays private.</Dialog.Description>
    {review ? <>
      <strong>#{review.preview.channel}</strong>
      <p className="whitespace-pre-wrap">{review.preview.text}</p>
      <Shared content={review.preview.shared} />
    </> : <fieldset disabled={busy} className={ui.share}>
      <SelectField aria-label="Share to channel" value={destination} onChange={e => choose(e.target.value)}>
        <option value="">{rooms ? "Choose a team channel" : "Loading channels…"}</option>
        {rooms?.channels.map(c => <option key={c.id} value={c.id}>#{c.name}</option>)}
      </SelectField>
      <label><input type="radio" checked={mode==="link"} name="mode" onChange={()=>select("link")} /> Note and private link
        <span>Only you can open the original DM. No figures are included.</span></label>
      <label><input type="radio" checked={mode==="snapshot"} name="mode" onChange={()=>select("snapshot")} /> Note and reviewed figures
        <span>Channel members will see the values shown in the preview.</span></label>
      <textarea aria-label="Team note" placeholder="What should the team discuss?" rows={3} maxLength={500}
        value={note} onChange={e=>edit(e.target.value)} />
    </fieldset>}
    {error && <p role="alert">{error}</p>}
    <div className="flex justify-end gap-2">
      <Dialog.Close><Button variant="ghost" disabled={busy}>{posted ? "Close" : "Cancel"}</Button></Dialog.Close>
      {review && !posted && <Button variant="outline" disabled={busy} onClick={()=>{ show(undefined); fail(""); }}>Edit</Button>}
      {posted ? <a href={"/coworker?"+url}>Open discussion</a> :
        <Button disabled={busy || !destination || !note.trim()} onClick={submit}>
          {busy ? "Working…" : review ? "Share to #"+review.preview.channel : "Review post"}
        </Button>}
    </div>
  </div>;
}

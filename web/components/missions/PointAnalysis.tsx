"use client";

import { createContext, useContext, useState } from "react";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { pickOf } from "@/components/charts/selection";
import { formatPreciseNumber } from "@/lib/format";
import type { CollabAgent, SelectedPoint, PointAnalysisEvidence } from "@/lib/record";
import type { Post } from "./ChannelMessages";
import ui from "./ChannelThread.module.css";

export interface PointAnalysisActions {
  watch?: {connection:string; audience:string; workspace:string};
  agents: CollabAgent[];
  team: boolean;
  busy: boolean;
  run: (root:string, point:SelectedPoint, text:string, targets:string[], checks?:boolean) => Promise<boolean>;
}

export const PointAnalysisContext = createContext<PointAnalysisActions | null>(null);

type Grid = {columns:string[]; rows:unknown[][]};
export function isRevenueChange({columns}:Grid) {
  return columns.length===4 && ["Acquisition channel","Country"].includes(columns[0]) &&
    columns[3]==="Change (USD)" && columns.slice(1,3).every(c=>/^\d{4}-\d{2}-\d{2}$/.test(c));
}
const numeric = (v:unknown) => (typeof v === "number" || typeof v === "string" && /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(v.trim())) && Number.isFinite(Number(v));

export function selectedRow(grid:Grid, datum: Record<string,unknown>, type?:string) {
  const {columns,rows} = grid;
  const pick = pickOf(datum, columns, rows, type);
  const matches = rows.map((row,i) => {
    const matched = columns.some(c => Object.hasOwn(datum,c)) || !!pick;
    const same = columns.every((c,j) => {
      if (pick?.field === c && String(pick.value) === String(row[j])) return true;
      if (!Object.hasOwn(datum,c)) return pick?.field !== c;
      if (String(datum[c]) === String(row[j])) return true;
      const value = datum[c];
      return typeof row[j] === "string" && /^\d{4}-\d{2}-\d{2}$/.test(row[j]) &&
        (value instanceof Date || typeof value === "number") && Number(value) === Date.parse(row[j]);
    });
    return matched && same ? i : -1;
  }).filter(i => i >= 0);
  return matches.length === 1 ? matches[0] : -1;
}

export function EvidenceTag({data}:{data:PointAnalysisEvidence}) {
  return <div className={ui.anchor}>
    <strong>{data.field}</strong>
    {data.cells.map((cell,i) => <span key={i}>{i ? "vs " : ""}{cell.label} · <b>{cell.value}</b></span>)}
    <details><summary>Source</summary>
      <div>{data.scope}</div>
      <span>{data.at}{data.revision ? " · Revision "+data.revision : ""}</span>
      {Object.entries(data.versions ?? {}).map(([k,v]) => <span key={k}> · {k} v{v}</span>)}
      {data.receipt && <a href={"/receipt/"+encodeURIComponent(data.receipt)}> · View receipt</a>}
      {data.warnings.map((w,i) => <div key={i}>{w}</div>)}
    </details>
  </div>;
}

export function usePointSelection(grid?:Grid|null,type?:string) {
  const [selection, select] = useState<number>();
  const actions = useContext(PointAnalysisContext);
  function onSelect(datum:Record<string,unknown>) {
    if (grid && actions) select(selectedRow(grid,datum,type));
  }
  return {selection,select,onSelect: actions ? onSelect : undefined};
}

export function PointAnalysis({post,grid,selection,select}:{
  post:Post; grid:Grid; selection?:number; select:(id?:number)=>void;
}) {
  const actions = useContext(PointAnalysisContext);
  const [field, measure] = useState<number>();
  const [baseline, compare] = useState<number>();
  const [text, edit] = useState("");
  const [target, choose] = useState("");
  const [other, second] = useState("");
  const [mode, setMode] = useState<"agent"|"note">("agent");
  const {columns,rows} = grid;
  const fields = columns.map((name,i)=>({name,i})).filter(({name,i})=>
    columns.indexOf(name) === columns.lastIndexOf(name) && rows.some(r=>numeric(r[i])));
  if (!actions || !fields.length || !rows.length || post.unverified || post.failed) return null;
  const {agents,team,busy,run} = actions;
  const breakdown = isRevenueChange(grid);
  const column = field ?? fields[fields.length-1].i;
  const options = rows.map((row,i)=>({i, row})).filter(({row})=>numeric(row[column]));
  const label = (row:unknown[],i:number) => {
    const keys = breakdown ? String(row[0]) : row.filter((_,j)=>j!==column).map(String).join(" · ");
    const briefing = post.origin?.source==="Slack briefing" ||
      (post.shared && "snapshot" in post.shared && post.shared.snapshot.revision);
    const usd = breakdown || briefing && columns[column].toLowerCase()==="revenue";
    const shown = formatPreciseNumber(Number(row[column]),usd
      ? {style:"currency",currency:"USD"} : {maximumSignificantDigits:10},"en-US");
    return (keys || "Row "+(i+1))+"  ·  "+shown;
  };
  const picked = options.find(o=>o.i===selection);
  const base = options.find(o=>o.i===baseline && o.i!==selection);
  const analyst = target || agents[0]?.id;
  const note = team && (mode === "note" || !agents.length);
  const send = async (preset?:string) => {
    if (!picked || busy || preset && !base) return;
    const targets = preset ? [analyst] : note ? [] : [analyst,...(other ? [other] : [])];
    const saved = await run(post.reply_to || post.id, {source:post.id, row:picked.i,column,baseline:base?.i},
      preset || text.trim(),targets);
    if (saved && !preset) edit("");
  };
  if (selection === undefined) return <div className={ui.trace}>
    <Button size="xs" variant="outline" onClick={()=>select(-1)}>Analyze a point</Button>
    <span>Choose a value here or select a chart mark</span>
  </div>;
  return <fieldset className={ui.analyze} disabled={busy}>
    <div className={ui.heading}>
      <strong>Analyze a point</strong>
      <Button size="xs" variant="ghost" onClick={()=>select(undefined)}>Close</Button>
    </div>
    <div className={ui.choices}>
      {fields.length>1 && <label>Measure<SelectField value={column} onChange={e=>{measure(+e.target.value);compare(undefined);}}>
        {fields.map(({name,i})=><option key={i} value={i}>{name}</option>)}
      </SelectField></label>}
      <label>{fields.length===1 ? fields[0].name : "Point"}
        <SelectField aria-label="Selected point" value={picked?.i ?? ""} onChange={e=>select(e.target.value==="" ? -1 : +e.target.value)}>
          <option value="">Choose a point</option>
          {options.map(({row,i})=><option key={i} value={i}>{label(row,i)}</option>)}
        </SelectField>
      </label>
      {options.length>1 && <label>Compare with
        <SelectField aria-label="Compare with" value={base?.i ?? ""} onChange={e=>compare(e.target.value==="" ? undefined : +e.target.value)}>
          <option value="">No comparison</option>
          {options.filter(o=>o.i!==picked?.i).map(({row,i})=><option key={i} value={i}>{label(row,i)}</option>)}
        </SelectField>
      </label>}
    </div>
    {team && !note && picked && base && analyst && analyst!=="coworker" && other && other!==analyst && <div className={ui.trace}>
      <Button size="xs" variant="outline" onClick={()=>void run(post.reply_to || post.id,
        {source:post.id,row:picked.i,column,baseline:base.i}, "", [analyst,other], true)}>
        Request independent checks
      </Button>
      <span>First analyst checks campaign mix. Second checks attribution and coverage. Each posts a separate finding and receipt here.</span>
    </div>}
    {picked && base && analyst && <div className={ui.trace}>
      <Button variant="outline" size="xs" onClick={()=>void send("Compare these saved values.")}>Compare saved values</Button>
      <span>Posts the difference in this thread without running a new query.</span>
    </div>}
    {picked && base && !team && post.origin?.source==="Slack briefing" && columns[column].toLowerCase()==="revenue" &&
      <div className={ui.trace}>
        <span>Check live revenue</span>
        <Button variant="outline" size="xs" onClick={()=>void send("Compare revenue by acquisition channel for these two days.")}>By acquisition channel</Button>
        <Button variant="outline" size="xs" onClick={()=>void send("Compare revenue by country for these two days.")}>By country</Button>
      </div>}
    {team && agents.length>0 && <div className={ui.trace}>
      <Button size="xs" variant={note ? "ghost" : "secondary"} aria-pressed={!note} onClick={()=>setMode("agent")}>Ask analysts</Button>
      <Button size="xs" variant={note ? "secondary" : "ghost"} aria-pressed={note} onClick={()=>setMode("note")}>Team note</Button>
    </div>}
    {team && !note && <div className={ui.choices}>
      <label>Analyst<SelectField value={analyst} onChange={e=>{choose(e.target.value);second("");}}>
        {agents.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
      </SelectField></label>
      {agents.filter(a=>a.id!=="coworker").length>1 && analyst!=="coworker" &&
        <label>Second opinion<SelectField value={other} onChange={e=>second(e.target.value)}>
          <option value="">None</option>
          {agents.filter(a=>a.id!==analyst && a.id!=="coworker").map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
        </SelectField></label>}
    </div>}
    <textarea aria-label={note ? "Point note" : "Analysis question"} maxLength={1500} rows={2}
      value={text} onChange={e=>edit(e.target.value)}
      placeholder={note ? "What should the team check?" : "What would you like to know about this point?"}/>
    <div className={ui.heading}>
      <span className={ui.trace}>{team ? "Visible to this channel" : "Private · "+agents[0]?.name}
        {!note && " · Analysts may query live data"}</span>
      <Button size="sm" disabled={!picked || !text.trim() || (!note && !analyst)} onClick={()=>void send()}>
        {note ? "Post note" : other ? "Ask both analysts" : "Ask about point"}
      </Button>
    </div>
  </fieldset>;
}

/** Compare only answers to the same question, reader, root and saved selection. */
export function Opinions({posts,answer}:{posts:Post[];answer:Post}) {
  const question = posts.find(q=>q.id===answer.answer_to);
  if (!question?.point || !question.evidence || answer.failed || answer.unverified) return null;
  const ids = new Set(posts.filter(q=>q.by===question.by && q.reply_to===question.reply_to &&
    q.text===question.text && JSON.stringify(q.point)===JSON.stringify(question.point)).map(q=>q.id));
  const replies = posts.filter(p=>p.answer_to && ids.has(p.answer_to) && p.method==="analysis" &&
    p.agent && !p.unverified && !p.failed && !p.routed);
  if (replies.at(-1)?.id!==answer.id) return null;
  const answers = new Map(replies.map(p=>[p.agent,p]));
  if (answers.size<2) return null;
  return <details className={ui.opinions} open>
    <summary>Compare analyst answers</summary>
    <div className={ui.choices}>{Array.from(answers.values()).map(p=><section key={p.id}>
      <strong>{p.sender.replace(/^agent:/,"")}</strong>
      <p>{p.text}</p>
      {p.details && p.details!==p.text && <p>{p.details}</p>}
      {p.warnings?.map((w,i)=><p key={i}>{w}</p>)}
      {p.receipt ? <a href={"/receipt/"+encodeURIComponent(p.receipt)}>View evidence</a> : <small>No linked receipt</small>}
    </section>)}</div>
  </details>;
}

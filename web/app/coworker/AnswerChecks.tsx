"use client";

import { useEffect, useRef, useState } from "react";
import { usePramanyxChat } from "@/lib/usePramanyxChat";
import { newSessionId, projectThread } from "@/lib/chatTurn";
import { doorFor } from "@/lib/chatDoors";
import { getDatasets, getTraces, runWorkbenchQuery } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { formatCount } from "@/lib/format";
import { parseSamples, resultOf, stats, usage, type Sample, type Result } from "./answerCheckData";
import styles from "./AnswerChecks.module.css";

function Attempt({conn,schema,question,finish}:{conn:string;schema:string;question:string;finish:(r:Result)=>void}) {
  const [id]=useState(newSessionId);
  const sent=useRef(0), ended=useRef(false), trace=useRef("");
  const {messages,sendMessage,status,error}=usePramanyxChat({
    connectionId:conn,sessionId:id,resume:false,body:{surface:"ask_panel"},
    onData:part=>{
      if(part.type==="data-route") trace.current=(part.data as {trace_id?:string}).trace_id||"";
    },
  });
  useEffect(()=>{
    if(sent.current) return;
    sent.current=performance.now();
    void sendMessage({text:question,metadata:{mode:"ask"}},{body:{...doorFor("ask","auto",true,"auto"),schema}});
  },[question,schema,sendMessage]);
  const running=status==="submitted"||status==="streaming";
  const turn=projectThread(messages,{streaming:running,transportError:error?.message})[0]?.turn;
  useEffect(()=>{
    if(running||ended.current||!sent.current||(!turn&&!error)) return;
    if(status==="ready" && !messages.some(m=>m.role==="assistant") && !error) return;
    ended.current=true;
    const ms=performance.now()-sent.current;
    finish(turn?resultOf(turn,id,trace.current,ms):{question,id,traceId:trace.current,ms,text:"",sql:[],grids:[],cached:false,problem:error?.message||"Missing answer"});
  },[running,status,turn,messages,error,finish,id,question]);
  async function recover(button:HTMLButtonElement) {
    button.disabled=true;
    try {
      const {traces}=await getTraces({limit:200,q:trace.current||question});
      const t=traces.find(x=>x.conn_id===conn && x.session_id===id && x.question===question &&
        (!trace.current || x.trace_id===trace.current));
      if(!t || t.ok==null || t.duration_ms==null) throw Error("No completed trace yet");
      const res=await fetch(getApiBase()+"/chat-sessions/"+encodeURIComponent(id)+"/messages",{cache:"no-store"});
      if(!res.ok) throw Error("Saved answer unavailable");
      const saved=projectThread(await res.json()).filter(x=>x.assistantMsg && x.turn.question===question);
      if(saved.length!==1) throw Error("No unique saved answer");
      if(ended.current) return;
      ended.current=true;
      finish({...resultOf(saved[0].turn,id,t.trace_id,t.duration_ms),trace:t,recovered:true});
    } catch (e) {
      button.disabled=false;
      button.textContent=(e as Error).message+" · Retry recovery";
    }
  }
  return <div role="status"><strong>Asking Coworker</strong> · {question}
    {!running && !messages.length && <Button size="sm" onClick={e=>void recover(e.currentTarget)}>Recover saved answer</Button>}
    {turn?.statusText && <p>{turn.statusText}</p>}</div>;
}

const seconds=(ms?:number|null)=>ms==null?"—":(ms/1000).toFixed(2)+"s";
function evidence(r:Result) {
  return {answer:r.text,problem:r.problem||undefined,rows:r.grids.map(g=>[g.columns,...g.rows]),expected:r.reference,
    error:r.referenceError,sql:r.sql,cache:r.cached};
}

export default function AnswerChecks({conn}:{conn:string}) {
  const [options,setOptions]=useState<string[]>([]), [schema,setSchema]=useState("");
  const [suite,load]=useState<Sample[]>([]),[rows,setRows]=useState<Result[]>([]);
  const [running,start]=useState(false), [msg,note]=useState(""), [review,show]=useState(false);
  const [raw,input]=useState(""), [marks,mark]=useState("");
  const [pausing,pause]=useState(false);
  const [checking,check]=useState(false);
  const active=useRef(true);
  useEffect(()=>{
    active.current=true;
    const ctl=new AbortController();
    getDatasets(conn,ctl.signal).then(d=>{if(!ctl.signal.aborted)setOptions(d.schemas.filter(s=>!s.off).map(s=>s.name));})
      .catch(e=>{if(!ctl.signal.aborted)note(e.message);});
    return ()=>{active.current=false;ctl.abort();};
  },[conn]);
  function parse(s:string) {
    input(s);
    try {load(parseSamples(s));note("");}catch(e){load([]);note((e as Error).message);}
  }
  function update(id:string,change:Partial<Result>) {
    setRows(old=>old.map(r=>r.id===id?{...r,...change}:r));
  }
  async function refresh() {
    try {
      // On older APIs a connection filter drops model events carrying only
      // a trace ID. Match the complete traces inside the run's time window.
      const {traces}=await getTraces({limit:200,since:new Date(performance.timeOrigin).toISOString()});
      setRows(old=>old.map(r=>{
        const t=traces.find(x=>x.conn_id===conn && (r.traceId ? x.trace_id===r.traceId : x.session_id===r.id && x.question===r.question));
        return t ? {...r,trace:t} : r;
      }));
    } catch(e) {note((e as Error).message);}
  }
  async function controls(results:Result[]) {
    check(true);
    for(const [i,r] of results.entries()){
      if(!active.current) return;
      if(r.reference) continue;
      try{
        const ref=await runWorkbenchQuery(conn,suite[i].sql,500,undefined,undefined,schema);
        if(ref.error||ref.truncated||ref.row_count!==ref.rows.length) throw Error(ref.error||"Incomplete reference");
        update(r.id,{reference:ref.rows,referenceError:undefined});
      } catch(e) {update(r.id,{referenceError:(e as Error).message});}
    }
    check(false);
    await refresh();
  }
  function finish(r:Result) {
    const next=[...rows,r];
    setRows(next);
    if(next.length===suite.length){start(false);void controls(next);}
    else { if(pausing){start(false);pause(false);} void refresh(); }
  }
  const n=rows.length, summary=stats(rows);
  const locked=!!n||running;
  function grade(){
    try{
      const entries=marks.trim().split("\n").map(l=>l.match(/^(\d+) (Correct|Partial|Wrong|Unanswered) (.+)$/));
      const ids=new Set<number>();
      const changes=entries.map(m=>{
        const i=Number(m?.[1])-1;
        if(!m||ids.has(i)||!rows[i]?.reference||(rows[i].problem&&m[2]==="Correct")) throw Error("Check row, verdict, reference and note.");
        ids.add(i);
        return {i,verdict:m[2] as Result["verdict"],note:m[3]};
      });
      setRows(old=>old.map((r,i)=>{const c=changes.find(v=>v.i===i);return c?{...r,verdict:c.verdict,note:c.note}:r;}));
      mark(""); note("");
    }catch(e){note((e as Error).message);}
  }
  return <div className={styles.page}>
    <header><strong>Coworker · {schema||"Choose a dataset"}</strong>
      <span>{n} of {suite.length} complete</span>
      {running?<Button size="sm" variant="ghost" disabled={pausing} onClick={()=>pause(true)}>{pausing?"Pausing…":"Pause after this answer"}</Button>:
        n<suite.length?<Button size="sm" disabled={!schema||checking} onClick={()=>start(true)}>{n?"Resume":"Run "+suite.length+" questions"}</Button>:null}
      {!!n && <Button size="sm" variant="ghost" onClick={refresh}>Refresh usage</Button>}
    </header>
    {!locked && <>
      <p>Each question starts a fresh chat. Reference SQL runs separately after the last answer. Only the question and selected scope go to Coworker.</p>
      <SelectField aria-label="Dataset" value={schema} onChange={e=>setSchema(e.target.value)}>
        <option value="">Choose dataset</option>{options.map(s=><option key={s}>{s}</option>)}
      </SelectField>
      <input type="file" accept=".json" aria-label="Import question set" onChange={async e=>{const f=e.target.files?.[0];if(f)parse(await f.text());}}/>
      <textarea rows={5} aria-label="Question set" placeholder={'[{"question":"…","sql":"SELECT …"}]'} value={raw} onChange={e=>parse(e.target.value)}/>
      {suite.length>0 && <details><summary>Review {suite.length} questions and reference statements</summary><pre>{raw}</pre></details>}
    </>}
    {msg&&<p role="alert">{msg}</p>}
    {locked && <>
      <div className={styles.stats}>
        <div>Accuracy<strong>{summary.reviewed===n&&n?Math.round(summary.correct*100/n)+"%":summary.reviewed+"/"+n+" reviewed"}</strong></div>
        <div>Correct under 10s<strong>{summary.fast}/{n}</strong></div>
        <div>Median<strong>{seconds(summary.median)}</strong></div>
        <div>p95<strong>{seconds(summary.p95)}</strong></div>
        <div>Reported tokens<strong>{summary.coverage?formatCount(summary.tokens):"—"}</strong></div>
      </div>
      <p>{summary.under}/{n} under 10s · {summary.coverage}/{n} with usage · {rows.filter(r=>r.cached).length} cached · {rows.filter(r=>r.reference).length} references checked</p>
      {running&&suite[n]&&<Attempt key={n} question={suite[n].question} conn={conn} schema={schema} finish={finish}/>}
      {checking&&<p role="status">Running independent reference queries…</p>}
      {!running&&n===suite.length&&!checking&&rows.some(r=>!r.reference)&&<Button size="xs" onClick={()=>controls(rows)}>Retry missing references</Button>}
      {!!n&&<details open={review} onToggle={e=>show(e.currentTarget.open)}><summary>Review evidence and record verdicts</summary>
        <p>Check each answer and query against the reference. Use one line per row with number, verdict (Correct, Partial, Wrong or Unanswered) and reason.</p>
        <textarea rows={3} aria-label="Review notes" value={marks} onChange={e=>mark(e.target.value)}/>
        <Button size="sm" disabled={!marks.trim()} onClick={grade}>Record review</Button>
        {review&&rows.map((r,i)=><pre key={r.id}>{i+1} {JSON.stringify(evidence(r))}</pre>)}
      </details>}
      {rows.some(r=>r.recovered)&&<p>* Recovered from the saved chat. Time is the server duration for this row.</p>}
      <table><thead><tr><th>Question</th><th>Review</th><th>Time</th><th>Calls</th><th>Tokens</th></tr></thead>
        <tbody>{rows.map((r,i)=><tr key={r.id}><td><details><summary>{i+1}. {r.question}</summary>
          <strong>{r.note}</strong><p>{r.problem||r.text}</p>
          <pre>{JSON.stringify(r.grids)}</pre><p>Coworker SQL</p><pre>{r.sql.join("\n")}</pre>
          <p>Independent reference</p><pre>{suite[i].sql}{"\n"}{r.referenceError||JSON.stringify(r.reference)}</pre>
          <p>Trace {r.traceId||r.trace?.trace_id||"unavailable"} · {seconds(r.trace?.duration_ms)} · {r.trace?.prompt_tokens??"—"} in · {r.trace?.completion_tokens??"—"} out</p>
        </details></td><td>{r.verdict||(r.problem?"Check":"Pending")}</td><td>{seconds(r.ms)}{r.recovered?"*":""}</td><td>{r.trace?.llm_calls??"—"}</td><td>{usage(r.trace)==null?"—":formatCount(usage(r.trace)!)}</td></tr>)}</tbody>
      </table>
      <p>Time runs from sending to answer completion. Reference checks and trace lookups are excluded. Missing usage is unknown. Reviews stay in this tab.</p>
    </>}
  </div>;
}

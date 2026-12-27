"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { CoworkerMark } from "@/components/ui/brand";
import type { ChatSessionSummary } from "@/components/ThreadsRail";
import { getMetrics } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { relTime } from "@/lib/format";
import { useExperience } from "@/lib/profiles";
import { privateChannels } from "@/lib/record";
import { useSearchVisibility } from "@/lib/searchVisibility";
import s from "./Start.module.css";

type Shortcut={id:string; title:string; detail:string; at:string; href?:string; session?:string};
export function Start({connection,connectionName,select,suggestions,fill,children}:{
  connection:string;connectionName?:string;select:(id:string)=>void;suggestions:string[];fill:(text:string)=>void;children:ReactNode;
}) {
  const {workspace,allows}=useExperience();
  const access=useSearchVisibility();
  const key=JSON.stringify(["coworker.home",workspace,access.key,connection]);
  const [data,set]=useState<{key:string;rows:Shortcut[];pins:string[]}>();
  const [questions,suggest]=useState<string[]>([]);
  useEffect(()=>{
    if(!connection || !access.can("semantic"))return;
    const abort = new AbortController();
    getMetrics(connection, undefined, abort.signal).then(rows=>{
      if(abort.signal.aborted)return;
      const eligible=rows.filter(m=>m.status==="approved" && (m.connection===connection || m.connection==="*")
        && !access.blocked(m.label||m.name) && !access.blocked(m.name));
      const labels=eligible.map(m=>m.label||m.name);
      suggest(eligible.flatMap((m,i)=>{
        const label=labels[i];
        const scope=labels.filter(v=>v===label).length>1 ? m.home_schema || m.schema_name : "";
        if(!scope && labels.filter(v=>v===label).length>1)return [];
        const question="Show "+label+(scope?" in "+scope:"")+(m.time_column?" by month.":".");
        return question.length<=84?[question]:[];
      }));
    }).catch(()=>{if(!abort.signal.aborted)suggest([]);});
    return ()=>abort.abort();
  },[connection,key]);
  const prompts=Array.from(new Set([...questions,...suggestions.filter(q=>q.length<=90)])).slice(0,3);
  const [edit,toggle]=useState(false);
  const [error,warn]=useState("");
  const chats=allows("conversations"), rooms=allows("record")&&chats;
  useEffect(()=>{
    const abort=new AbortController();
    const signal=abort.signal;
    async function load(){
      const [sessions,dm]=await Promise.all([
        chats?fetch(getApiBase()+"/chat-sessions?conn_id="+encodeURIComponent(connection),{signal})
          .then(r=>r.ok?r.json():[]).catch(()=>[]):[],
        rooms?privateChannels(connection,workspace,signal).catch(()=>null):null,
      ]);
      if(signal.aborted) return;
      const rows:Shortcut[]=Array.isArray(sessions)?sessions.map((t:ChatSessionSummary)=>({
        id:"chat."+t.session_id,title:t.title,detail:"Conversation",at:t.last_at,session:t.session_id
      })):[];
      for(const c of dm?.channels??[]) if(c.agent||c.at) rows.push({
        id:"room."+c.id,title:c.title,at:c.at,detail:c.agent?"Analyst DM":"Private chat",
        href:"/coworker?"+new URLSearchParams({view:"channels",workspace_id:workspace,conn:connection,missionChannel:c.id})
      });
      let pins:string[]=[];
      try {const v=JSON.parse(localStorage.getItem(key)||"[]");if(Array.isArray(v))pins=v;} catch {}
      set({key,pins,rows:rows.sort((a,b)=>b.at.localeCompare(a.at))});
    }
    void load();
    return ()=>abort.abort();
  },[key,chats,rooms,connection,workspace]);
  const rows=data?.key===key?data.rows.filter(r=>r.title&&!access.blocked(r.title)):[];
  const pinned=rows.filter(r=>data?.pins.includes(r.id));
  const recent=rows.filter(r=>r.at).slice(0,3);
  function pin(row:Shortcut){
    if(!data||data.key!==key)return;
    const pins=data.pins.includes(row.id)?data.pins.filter(x=>x!==row.id):[row.id,...data.pins];
    try {localStorage.setItem(key,JSON.stringify(pins));set({...data,pins});warn("");}
    catch {warn("This browser could not save the pin.");}
  }
  const item=(r:Shortcut,choose=false)=>{
    const body=<><Icon name={r.href?"agents":"message"} size={17}/><span>{r.title}
      <small>{r.detail}{r.at?" · "+relTime(r.at)+" ago":""}</small></span></>;
    if(choose)return <Button key={r.id} variant="link" className={s.item} aria-pressed={data?.pins.includes(r.id)}
      onClick={()=>pin(r)}>{body}<Icon name={data?.pins.includes(r.id)?"check":"plus"}/></Button>;
    return r.href?<a className={s.item} key={r.id} href={r.href}>{body}</a>:
      <Button key={r.id} variant="link" className={s.item} onClick={()=>select(r.session!)}>{body}</Button>;
  };
  return <div className={s.page}>
    <section className={s.center} aria-label="Start a conversation">
      <CoworkerMark size={46}/>
      <h2>How can I help you?</h2>
      {children}
      {connectionName && <small>Scope · {connectionName}</small>}
      <div className={s.suggest}>{prompts.map(q=>
        <Button key={q} title={q} variant="link" onClick={()=>fill(q)}><Icon name="spark" size={17}/><span>{q}</span></Button>)}</div>
      {chats && <div className={s.cards}>
        <section><h3><Icon name="clock"/>Recent</h3>
          {recent.map(r=>item(r))}
          {!recent.length&&<p>{data?"Your recent conversations will appear here.":"Loading conversations…"}</p>}
        </section>
        <section><h3><Icon name="pin"/>Pinned
          <Button size="icon-sm" variant="ghost" aria-label={edit?"Finish editing pins":"Edit pinned shortcuts"}
            onClick={()=>toggle(!edit)}><Icon name={edit?"check":"edit"} size={16}/></Button></h3>
          {error&&<p role="alert">{error}</p>}
          <div className={s.pins}>{(edit?rows:pinned).map(r=>item(r,edit))}</div>
          {!edit&&!pinned.length&&<><p>Keep a go-to analyst or conversation here.</p>
            {rows.some(r=>r.href)?rows.filter(r=>r.href).slice(0,2).map(r=>
              <Button variant="ghost" key={r.id} className={s.pin} onClick={()=>pin(r)}><Icon name="plus"/>{r.title}</Button>):
              <Button variant="ghost" className={s.pin} disabled={!rows.length} onClick={()=>toggle(true)}>Choose shortcuts</Button>}</>}
        </section>
      </div>}
    </section>
  </div>;
}

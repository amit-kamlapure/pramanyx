"use client";

import { useEffect, useState } from "react";
import { getMetrics, getMetricVersions, type Metric } from "@/lib/api";
import css from "./QueryHistory.module.css";

type Revision = {name:string; version:number; schema:string; owner?:string};
export type Calculation = {metrics:Revision[]; groups:string[]; filters:string[]; joins:string[]};

function formula(metric:Partial<Metric>) {
  const text=metric.measure || metric.sql;
  if(!text)return "Formula unavailable";
  return [text,metric.source && "From "+metric.source,metric.filters?.length && "Filters · "+metric.filters.join(" AND ")]
    .filter(Boolean).join("\n");
}

function Definition({conn,revision}:{conn:string;revision:Revision}){
  const {name,version,schema,owner}=revision;
  const [state,set]=useState<{before?:Partial<Metric>;today?:Metric;error?:boolean}>();
  useEffect(()=>{
    let live=true;
    async function read(){
      const choices=(await getMetrics(conn,schema)).filter(m=>m.name===name &&
        (!owner || m.connection===owner) && (m.connection===conn || m.connection==="*"));
      if(choices.length!==1) throw new Error();
      const today=choices[0];
      if(today.version===version) return {today,before:today};
      const versions=await getMetricVersions(name,today.connection||conn,schema);
      return {today,before:versions.find(v=>v.version===version)?.definition};
    }
    read().then(data=>{if(live)set(data);},()=>{if(live)set({error:true});});
    return ()=>{live=false;};
  },[conn,name,version,schema,owner]);
  if(!state)return <p>Checking the recorded version…</p>;
  if(state.error || !state.today)return <p>Definition unavailable under current access.</p>;
  const {before,today}=state;
  return <>
    <strong>{today.label || name} · Approved at run time · v{version}</strong>
    {before?<pre className={css.sql}>{formula(before)}</pre>:<p>The original definition is unavailable.</p>}
    <p>Today · {today.status || "Status unknown"} · v{today.version ?? "unknown"}
      {today.version===version?" · Same version":""}</p>
    {today.version!==version && <pre className={css.sql}>{formula(today)}</pre>}
  </>;
}

export function HowCalculated({conn,facts,manual=false,children}:{
  conn:string;facts:Calculation;manual?:boolean;children?:React.ReactNode;
}){
  const [open,setOpen]=useState(false);
  return <details className={css.calculation} onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>How calculated</summary>
    {open && <>
      <p>Scope · {facts.groups.join(" · ") || "Whole statement"}</p>
      <p>Filters · {facts.filters.join(" · ") || "None recorded"}</p>
      <p>Relationship path · {facts.joins.join(" → ") || "No joins recorded"}</p>
      {manual && !!facts.metrics.length && <p>Matching aggregate in manual SQL. Check the population and joins against the approved definition.</p>}
      {facts.metrics.map(m=><Definition key={JSON.stringify(m)} conn={conn} revision={m}/>)}
      {children}
    </>}
  </details>;
}

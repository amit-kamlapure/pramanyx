"use client";

import { useEffect, useState, lazy, Suspense, useEffectEvent } from "react";
import { AnswerProse } from "@/components/chat/AnswerProse";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import type { VizConfig } from "@/components/charts/vizConfig";
import type { DataRecipe, Recipe } from "@/lib/reportElement";
import { dashboardImageUrl } from "@/lib/api";
import { hostStateOf } from "@/lib/dashboards/hostStatus";
import { ReportModules } from "@/components/dashboards/ReportModules";
import { EditionEvidence } from "@/components/brief/blocks/EditionEvidence";
import { EditionReport } from "@/components/dashboards/EditionReport";
import { ResultChartCard } from "@/components/charts/ResultChartCard";
import { DeepAnswer } from "@/components/ChatMessage";
import { Button } from "@/components/ui/button";
import { manualBlocks, reportBlocks, resolve, unavailable } from "./sources";

const Dashboard=lazy(()=>import("@/components/dashboards/ComposedDashboard").then(m=>({default:m.ComposedDashboard})));
type Read=Awaited<ReturnType<typeof resolve>>;

export function useRead<T>(key:string,load:()=>Promise<T>):{data?:T;error?:string}{
  const latest=useEffectEvent(load);
  const [result,setResult]=useState<{key:string;data?:T;error?:string}>();
  useEffect(()=>{
    if(!key) return;
    let active=true;
    const timer=window.setTimeout(()=>{
      if(active){active=false;setResult({key,error:"Reading the source took too long. Try again."});}
    },30000);
    latest().then(data=>{if(active)setResult({key,data});},err=>{
      if(active)setResult({key,error:err instanceof Error ? err.message : unavailable});
    }).finally(()=>window.clearTimeout(timer));
    return ()=>{active=false;window.clearTimeout(timer);};
  },[key]);
  return result?.key===key ? result : {};
}

type Editor={title?:string;onViz?:(config:VizConfig)=>void};
function Report({data,r,onViz,title}:Editor & {data:Exclude<Read,{kind:"app"}>;r:DataRecipe}){
  const [cited,setCited]=useState("");
  const edition=data.kind==="brief"?data.edition:undefined;
  const s=data.source;
  const sources=edition?.sources ?? (s?{[s.id]:s}:{});
  const period=edition?.period;
  const answer=data.kind==="answer" && r.view==="original" ? data.turn : null;
  const blocks=r.view==="original" ? (r.kind==="brief"?reportBlocks(edition?.blocks??[],r.item):[]) : s?manualBlocks(r,s):[];
  if(title && r.view!=="original" && blocks.length) blocks[blocks.length-1].title=title;
  const ownSourceLink=blocks.some(b=>b.source===s?.id && b.type!=="lead" && b.type!=="quiet");
  const renderBlocks = (blocks: ReturnType<typeof reportBlocks>) => blocks.length ? <ReportModules period={period?.period} blocks={blocks} sources={sources} figures={period?.measured??[]}
        currency={edition?.currency_code??""} connectionId={r.connection} schema={r.schema} onCite={setCited}
        onDrill={()=>{}} onDrillBack={()=>{}} onDecide={()=>{}} drilling="" trails={{}}/> : <p>{unavailable}</p>;
  const fields=[r.label,r.value,r.compare,r.series,r.column,r.x,...r.columns??[]];
  if(fields.some(f=>f && !s?.columns.includes(f))) return <p>{unavailable}</p>;
  return <>
    {title && (r.view==="targets" || r.view==="metrics") && <h3 className="aug-fs-h2">{title}</h3>}
    {period && r.kind==="brief" && <small className="aug-fs-sm">{edition?.reader && typeof edition.reader!=="string" ? edition.reader.name || "Organisation" : r.reader || "Organisation"} · {period.start}{period.start!==period.last_day && " – "+period.last_day}</small>}
    {edition && r.kind==="brief" && ["metrics","targets","original"].includes(r.view) ?
      <EditionReport edition={edition} recipe={r} blocks={blocks} render={renderBlocks}/> :
      answer || r.view==="chart" ? <>
        {answer?.deepReport ? <DeepAnswer report={answer.deepReport}/> : <>
          {answer?.headline && <strong>{answer.headline}</strong>}
          {answer?.narrative?.narrative && <AnswerProse text={answer.narrative.narrative}/>}
          {!!s?.rows.length && <ResultChartCard columns={s.columns} rows={s.rows} chartType={answer?.chartType} chartConfig={answer?.chartConfig} config={r.viz as VizConfig} onConfigChange={onViz} pencil={!!onViz} answerCaption/>}
        </>}
      </> : renderBlocks(blocks)}
    {s && !ownSourceLink && <Button size="xs" variant="ghost" onClick={()=>setCited(cited?"":s.id)}>{cited?"Hide source":"View source"}</Button>}
    {cited && <EditionEvidence source={sources[cited]??null} used={Object.values(sources)} onPick={setCited} onClose={()=>setCited("")}/>}
  </>;
}

export function ElementView(props:Editor & {recipe:Recipe}){
  const r=props.recipe;
  return <ErrorBoundary key={JSON.stringify(r)} label="Couldn’t display this report.">
    {r.kind==="story"?<ReportModules blocks={[{id:"story",type:r.view,title:props.title,text:r.text}]} sources={{}} figures={[]} currency=""
      connectionId={r.connection} schema={r.schema} onCite={()=>{}} onDrill={()=>{}} onDrillBack={()=>{}} onDecide={()=>{}} drilling="" trails={{}}/>
      :<Content recipe={r} title={props.title} onViz={props.onViz}/>}
  </ErrorBoundary>;
}
function Content({recipe:r,onViz,title}:Editor & {recipe:Exclude<Recipe,{kind:"story"}>}){
  const [tick,setTick]=useState(0);
  const key=JSON.stringify([r,tick]);
  const {data,error}=useRead(key,()=>resolve(r));
  if(error) return <div role="status">{error} <Button size="xs" variant="outline" onClick={()=>setTick(t=>t+1)}>Retry</Button></div>;
  if(!data) return <span role="status">Reading source…</span>;
  if(data.kind==="app" && r.kind==="app"){
    const images=Object.fromEntries(Object.entries(data.data.images??{}).map(([id,stamp])=>[id,{...stamp,url:dashboardImageUrl(r.connection,id)}]));
    return <Suspense fallback="Reading app…"><Dashboard spec={data.spec} cards={data.cards}
      host={hostStateOf(data.data.range.status,data.cards)} doors={{onRefresh:()=>setTick(t=>t+1)}}
      sym={data.data.currency_symbol} images={images} schema={r.schema} connectionId={r.connection} dashboardId={r.app}/></Suspense>;
  }
  return data.kind!=="app" && r.kind!=="app"?<Report key={key} title={title} data={data} r={r} onViz={onViz}/>:null;
}

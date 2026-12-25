"use client";

import { useState } from "react";
import { getCatalogTree, getGroups, readBriefingEdition } from "@/lib/api";
import { fromServerReader, readerOptions, toServerReader } from "@/lib/briefingEdition";
import { recipe as definition, views, type DataRecipe, type Recipe, type View } from "@/lib/reportElement";
import { MAX_LABEL } from "@/lib/dashboards/catalog";
import { useExperience } from "@/lib/profiles";
import { Textarea } from "@/components/ui/textarea";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { answers, availableViews, briefChoices, runs, sameSource, type Choice, type Scope } from "./sources";
import { ElementView, useRead } from "./ElementView";

type Origin=Recipe["kind"];
type Period=Extract<Recipe,{kind:"brief"}>["range"];
type Selection={label:string;value:string};
export function Select({label,value,options,change}:{label:string;value:string;options:Selection[];change:(value:string)=>void}){
  return <label className="grid min-w-0 gap-1 aug-fs-sm">{label}
    <SelectField aria-label={label} value={value} onChange={e=>change(e.target.value)} style={{width:"100%",maxWidth:"100%"}}>
      {options.map(o=><option key={o.value} value={o.value}>{o.label}</option>)}
    </SelectField></label>;
}
const periods=[{value:"yesterday",label:"Day"},{value:"last_week",label:"Week"},{value:"last_month",label:"Month"},{value:"last_year",label:"Year"}];
const slots:Partial<Record<View,("x"|"label"|"column"|"value"|"compare"|"series")[]>>={
  progress:["label","value"],line:["x","value"],map:["label","value"],control:["column"],compare:["label","value","compare"],
  multiples:["x","value","series"],heat:["label","value","series"],
};
function display(base:DataRecipe,view:View,cols:string[]):DataRecipe{
  const r={...base,view,label:undefined,value:undefined,x:undefined,column:undefined,compare:undefined,series:undefined};
  return {...r,...Object.fromEntries((slots[view]??[]).map((field,i)=>[field,cols[i]]))};
}
function shortName(value:string,max:number) {
  if(value.length<=max) return value;
  const cut=value.slice(0,max-1);
  const space=cut.lastIndexOf(" ");
  return (space>max/2?cut.slice(0,space):cut)+"…";
}
function Designer({choices,save,busy,editing}:{choices:Choice[];editing?:Choice;save:(c:Choice)=>void;busy:boolean}){
  const [index,setIndex]=useState(()=>editing ? choices.findIndex(c=>sameSource(c.recipe,editing.recipe)) : 0);
  const c=choices[index]??choices[0];
  const [draft,setDraft]=useState<Choice|undefined>(()=>index>=0?editing:undefined);
  const r=draft?.recipe??c?.recipe;
  const name=draft?.name??editing?.name??shortName(c?.name??"",MAX_LABEL);
  if(!c || !r || r.kind==="story" || c.recipe.kind==="story") return <p>No report content found. Choose another source or finish the analysis first.</p>;
  const options=choices.map(({recipe:d,name},i)=>({value:String(i),label:(d.kind==="brief" && d.source?"Data · ":"")+name.slice(0,96)}));
  if(index<0) return <>
    <p>Choose the content that should replace “{editing?.name}”.</p>
    <Select label="Content" value="choose" options={[{value:"choose",label:"Choose content"},...options]}
      change={v=>{if(v!=="choose")setIndex(Number(v));}}/>
  </>;
  const source=c.source;
  const cols=source?.columns??[];
  const set=(recipe:Recipe)=>{setDraft({name,recipe});};
  const fields=r.kind!=="app"?slots[r.view]??[]:[];
  const distinct=r.kind==="app" || new Set(fields.map(f=>r[f])).size===fields.length;
  const outcome=definition.safeParse(r);
  return <>
    <div className="grid gap-3 sm:grid-cols-2">
      <Select label="Content" value={String(index)} options={options} change={v=>{setIndex(Number(v));setDraft(undefined);}}/>
      {r.kind!=="app" && c.recipe.kind!=="app" && <Select label="Display" value={r.view}
        options={availableViews(c.recipe,source).filter(v=>v!=="chart").map(value=>({value,label:views[value]}))}
        change={v=>{if(c.recipe.kind!=="app" && c.recipe.kind!=="story")set(display(c.recipe,v as View,cols));}}/>}
    </div>
    {r.kind!=="app" && fields.length>0 && <div className="grid gap-2 sm:grid-cols-3">{fields.map(f=>
      <Select key={f} label={({label:"Category",value:"Measure",compare:"Baseline",series:"Series",x:"X axis",column:"Filter by"})[f]}
        value={r[f]??""} options={cols.map(value=>({value,label:value}))} change={v=>set({...r,[f]:v})}/>)}</div>}
    <label className="grid gap-1 aug-fs-sm">Module name<Input value={name} maxLength={MAX_LABEL}
      onChange={e=>setDraft({name:e.target.value,recipe:r})}/></label>
    {distinct?<div className="overflow-auto max-h-[38vh]"><ElementView recipe={r} title={name}/></div>:<p>Choose a different field for each axis.</p>}
    {!outcome.success && <p role="alert">Choose a supported display and fields before saving.</p>}
    <div><Button size="sm" disabled={busy||!distinct||!name.trim()||!outcome.success} onClick={()=>{if(outcome.success)save({name,recipe:outcome.data});}}>Apply to app</Button></div>
  </>;
}
function StoryEditor({scope,editing,save,busy}:{scope:Scope;editing?:Choice;save:(c:Choice)=>void;busy:boolean}){
  const initial=editing?.recipe.kind==="story"?editing.recipe:undefined;
  const [name,rename]=useState(editing?.name??"");
  const [body,write]=useState(initial?.text??"");
  const [view,displayAs]=useState<"lead"|"quiet">(initial?.view??"lead");
  const recipe={kind:"story" as const,connection:scope.connection,workspace:scope.workspace,text:body.trim(),view};
  return <>
    <Select label="Display" value={view} change={v=>displayAs(v==="lead"?"lead":"quiet")}
      options={[{value:"lead",label:"Lead story"},{value:"quiet",label:"In brief"}]}/>
    <label>Report title<Input value={name} maxLength={MAX_LABEL} onChange={e=>rename(e.target.value)}/></label>
    <label>Story<Textarea rows={4} value={body} maxLength={4000} onChange={e=>write(e.target.value)}/></label>
    {recipe.text && <ElementView recipe={recipe} title={name}/>}
    <div><Button size="sm" disabled={busy||!name.trim()||!recipe.text} onClick={()=>save({name,recipe})}>Apply to app</Button></div>
  </>;
}

export function Library({scope,save,busy,editing}:{scope:Scope;save:(c:Choice)=>void;busy:boolean;editing?:Choice}){
  const {allows}=useExperience();
  const origins:Selection[]=[];
  if(allows("conversations")) origins.push({value:"answer",label:"Coworker & Data Canvas"});
  if(allows("intelligence")) origins.push({value:"brief",label:"Briefing"});
  origins.push({value:"story",label:"Write a story"});
  const [kind,origin]=useState<Origin>((editing?.recipe.kind??"story") as Origin);
  const original=editing?.recipe;
  const brief=original?.kind==="brief"?original:undefined;
  const custom=brief?.range.preset==="custom"?brief.range:undefined;
  const [readerId,changeReader]=useState(fromServerReader(brief?.reader));
  const [period,changePeriod]=useState<Period>(brief?.range??{preset:"yesterday"});
  const [schema,pickSchema]=useState(brief?.schema??scope.schema);
  const [id,pick]=useState(original?.kind==="answer"?original.run:"");
  const [search,find]=useState("");
  const [query,searchFor]=useState("");
  const readers=useRead(kind==="brief"?"groups":"",async()=>readerOptions((await getGroups()).groups));
  const schemas=useRead(kind==="brief"?"schemas":"",async()=>(await getCatalogTree(scope.workspace)).sections.flatMap(s=>s.entries)
    .find(c=>c.conn_id===scope.connection)?.schemas.map(s=>s.name)??[]);
  const schemaUsed=schema || schemas.data?.find(s=>s==="main"||s==="public") || schemas.data?.[0];
  const group=toServerReader(readerId);
  const source=useRead(kind==="brief"||kind==="story"?"":JSON.stringify([kind,query]),async()=>{
    const listed=await runs(scope,undefined,query);
    if(!query && original?.kind==="answer" && !listed.some(row=>row.id===original.run))
      listed.unshift(...await runs(original,original.run));
    return listed.map(run=>({value:run.id,label:run.question.slice(0,96),run}));
  });
  const selected=source.data?.find(s=>s.value===id)??source.data?.[0];
  const canvas=brief && brief.reader===group && brief.schema===schemaUsed?brief.canvas:scope.canvas;
  const key=kind==="brief"?(schemaUsed||schemas.data||schemas.error?JSON.stringify([kind,schemaUsed,period,group]):""):selected?kind+selected.value:"";
  const choices=useRead<Choice[]>(key,async()=>{
    if(kind==="brief"){
      const e=await readBriefingEdition(scope.connection,period,group,schemaUsed,scope.workspace,canvas);
      if(!e.built) throw Error("No written edition for this period and reader. Open Briefing to write one.");
      return briefChoices(e,{...scope,canvas,schema:schemaUsed,range:period,reader:group});
    }
    if(!selected) return [];
    return answers(scope,selected.run);
  });
  const error=choices.error||source.error;
  return <>
    <Select label="Source" value={kind} options={origins} change={v=>{origin(v as Origin);pick("");}}/>
    {kind==="story"?<StoryEditor scope={scope} editing={editing} save={save} busy={busy}/>:<>
    {kind==="answer" && <div className="flex gap-2"><Input aria-label="Find an answer" placeholder="Search past questions" value={search} onChange={e=>find(e.target.value)}/>
      <Button size="sm" variant="outline" onClick={()=>{pick("");searchFor(search.trim());}}>Search</Button></div>}
    {kind==="brief" && <div className="grid gap-2 sm:grid-cols-3">
      {!!schemas.data?.length && <Select label="Schema" value={schemaUsed??""} options={schemas.data.map(value=>({value,label:value}))} change={pickSchema}/>}
      <Select label="Period" value={period.preset} options={custom?[...periods,{value:"custom",label:custom.start+" – "+custom.end}]:periods}
        change={v=>changePeriod(v==="custom"?custom as Period:{preset:v as Period["preset"]})}/>
      {readers.data && <Select label="Reader" value={readerId} options={readers.data} change={changeReader}/>}
    </div>}
    {selected && <Select label="Question" value={selected.value} options={source.data??[]} change={pick}/>}
    {error?<p role="alert">{error}</p>:choices.data?<Designer key={key} editing={editing} choices={choices.data} save={save} busy={busy}/>:
      source.data?.length===0?<p>No matching answers on this connection.</p>:<p>Reading source…</p>}
    </>}
  </>;
}

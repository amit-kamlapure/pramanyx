import { getDashboard, getRunsPage, readBriefingEdition, runCard,
  type BriefingEdition, type EditionSource, type EditionBlock, type RunListRow } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { projectThread, type PramanyxUIMessage } from "@/lib/chatTurn";
import { readPastRun } from "@/lib/pastRun";
import { GRID, LIMITS, PLACED, type GridKind } from "@/lib/dashboards/catalog";
import { nameOf } from "@/lib/dashboards/names";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { valuesRead } from "@/lib/dashboards/values";
import { reportConfig, type Recipe, type View, type DataRecipe } from "@/lib/reportElement";

export type Entry = {name:string; recipe:Recipe; id:string; revision:number; pins:string[]; archived:boolean};
export type Choice = Pick<Entry, "name"|"recipe"> & {source?:EditionSource};
type Brief = Extract<Recipe,{kind:"brief"}>;
type Answer = Extract<Recipe,{kind:"answer"}>;
type App = Extract<Recipe,{kind:"app"}>;
export type Scope = Pick<Recipe,"connection"|"workspace"|"schema"|"canvas">;
export const unavailable = "This source is unavailable. Check your access or choose a different source.";
export { sameSource } from "@/lib/reportElement";
const presentable = (b:EditionBlock) => b.type !== "decision";
export function briefChoices(edition:BriefingEdition, scope:Scope & Pick<Brief,"range"|"reader">): Choice[] {
  if (!edition.built || !edition.generated_at) return [];
  const base = {...scope, kind:"brief", stamp:edition.generated_at} as const;
  const result:Choice[] = (edition.blocks ?? []).filter(presentable).map(b=>({
    name: b.title || edition.sources?.[b.source ?? ""]?.label || b.kicker || (b.type==="quiet"?"In brief":b.type),
    recipe:{...base,item:b.id,view:"original"},source:edition.sources?.[b.source ?? ""],
  }));
  result.push({name:"Edition heading",recipe:{...base,item:":dateline",view:"original"}});
  const history = edition.continuity;
  if (history?.issues?.length)
    result.push({name:"Earlier reporting",recipe:{...base,item:":history",view:"original"}});
  const measured = edition.period.measured ?? [];
  if (measured.some(f=>f.current != null)) result.push({name:"Key figures",recipe:{...base,item:"metrics",view:"metrics"}});
  if (measured.some(f=>f.held_to)) result.push({name:"Targets",recipe:{...base,item:"targets",view:"targets"}});
  for(const source of Object.values(edition.sources ?? {})){
    if(!source.rows.length || !source.columns.length || source.kind==="decision") continue;
    result.push({name:source.label,source,recipe:{...base,item:"source",source:source.id,view:"table"}});
  }
  return result;
}
const editionPart = (id:string) => id === ":dateline" || id === ":history";
export function reportBlocks(blocks:EditionBlock[], id:string) {
  if (editionPart(id)) return [];
  const items=blocks.filter(presentable);
  const block=items.find(b=>b.id===id);
  if(!block) throw Error(unavailable);
  return items.filter(b=>b===block || b.id===block.listens || (block.type==="control" && b.listens===id));
}
export function availableViews(r:DataRecipe,s?:EditionSource):View[]{
  if(r.view==="metrics" || r.view==="targets") return [r.view];
  const options:View[]=(r.kind==="answer" ? !r.finding : !r.source) ? ["original"] : [];
  if(!s?.rows.length || !s.columns.length) return options;
  options.push("table","control","chart");
  if(s.kind==="check") options.push("figure");
  if(["segment","this_range","usual","change"].every(c=>s.columns.includes(c))) options.push("bridge");
  if(s.columns.length>=2) options.push("line","progress","map");
  if(s.columns.length>=3) options.push("compare","heat","multiples");
  return options;
}
export function manualBlocks(r:DataRecipe,s:EditionSource):EditionBlock[]{
  const {view,label,value,compare,series,x,column,columns,mark,link}=r;
  const b={type:view,source:s.id,id:"display",label,value,compare,series,x,column,columns,mark,link};
  return view==="control" ? [b,{type:"table",source:s.id,id:"filtered",listens:b.id}] : [b];
}

type Run = RunListRow & {canvas_id?:string|null};
export async function runs(scope:Scope, id?:string, query?:string){
  const rows:Run[]=await getRunsPage(200,{workspaceId:scope.workspace,q:id||query});
  return rows.filter(row=>row.connection_id===scope.connection && (!id || row.id===id) &&
    (!row.canvas_id || !scope.canvas || row.canvas_id===scope.canvas));
}
async function turns(run:Run) {
  if(run.kind!=="chat") return projectThread((await readPastRun(run.id)).messages);
  const res=await fetch(getApiBase()+"/chat-sessions/"+encodeURIComponent(run.id)+"/messages"+
    (run.canvas_id?"?canvas_id="+encodeURIComponent(run.canvas_id):""),{cache:"no-store"});
  if(!res.ok) throw Error(unavailable);
  return projectThread(await res.json() as PramanyxUIMessage[]);
}
export async function answers(scope:Scope,run:Run){
  const all=await turns(run);
  return all.flatMap(({assistantMsg,turn})=>{
    if(!assistantMsg || !(turn.headline || turn.columns.length || turn.narrative || turn.deepReport)) return [];
    const name=turn.headline || run.headline || run.question;
    const recipe:Answer={connection:scope.connection,workspace:scope.workspace,schema:scope.schema,canvas:run.canvas_id||undefined,kind:"answer",run:run.id,message:assistantMsg.id,chat:run.kind==="chat",view:"original"};
    const source:EditionSource={id:"answer",label:name,kind:"answer",columns:turn.columns,rows:turn.rows,sql:turn.sql||"",
      status:"ok",facts:{},receipts:[],caveats:[],note:"",error:"",unit:"",better:"none"};
    const findings=(turn.deepReport?.phases??[])
      .filter(p=>p.phase_id!=="intake" && p.status!=="skipped" && !("_hidden" in p && p._hidden))
      .flatMap(p=>p.findings).filter(f=>!!f.finding_id && !f.error && f.columns.length && f.rows.length);
    const choices=[{name,recipe,source,turn}];
    for (const f of findings){
      choices.push({name:f.title||name,recipe:{...recipe,finding:f.finding_id,view:"table"},
        source:{...source,label:f.title||name,columns:f.columns,rows:f.rows,sql:f.sql||""},turn});
    }
    return choices;
  });
}
// A report configured in Apps is a leaf. A personal link can lead back to the
// same app, so it must never be followed as an app source.
function nativeReport(el:DashboardSpec["elements"][string],scope:Scope){
  if(el.type!=="ReportView" || el.props.element) return false;
  const report=reportConfig.safeParse(el.props.report).data;
  return !!report && report.connection===scope.connection && report.workspace===scope.workspace;
}
export function appChoices(scope:Scope,app:string,spec:DashboardSpec, cards:{id:string;title:string}[]):Choice[]{
  return Object.entries(spec.elements).flatMap(([item,el])=>{
    if((el.type==="ReportView" && !nativeReport(el,scope)) || !PLACED.some(t=>t===el.type)) return [];
    const {kind,title}=nameOf(spec.elements,item,id=>cards.find(c=>c.id===id)?.title);
    return [{name:title||kind,recipe:{...scope,kind:"app" as const,app,item,type:el.type}}];
  });
}
// Keep the original conditions and data bindings along the path to the chosen module.
export function isolate(spec:DashboardSpec,r:App):DashboardSpec{
  const elements:DashboardSpec["elements"]={};
  if(spec.elements[r.item]?.type!==r.type || !PLACED.some(t=>t===r.type)) throw Error(unavailable);
  let key=r.item, child="";
  for(;;){
    const el=spec.elements[key];
    if(!el || Object.hasOwn(elements,key) || (el.type==="ReportView" && (key!==r.item || !nativeReport(el,r)))) throw Error(unavailable);
    // The parent's grid coordinates only make sense on the original app.
    // In a linked view use the full column and let text flow to its natural height.
    const props={...el.props};
    if(el.type==="Section"){
      if(props.w!=null) props.w=GRID.columns;
      if(child===r.item && r.type==="Note") delete props.grid;
      if(!props.layout && props.grid==null) props.columns=1;
    }
    if(key===r.item && r.type==="Note"){
      for(const field of ["x","y","w","h"]) delete props[field];
    }else if(key===r.item && props.w!=null){
      props.w=LIMITS[r.type as GridKind]?.w[1]??props.w;
      if(props.x!=null) Object.assign(props,{x:1,y:1});
    }
    elements[key]={...el,props,children:child?[child]:[...el.children??[]]};
    if(key===r.item) for(const id of el.children??[]){
      const action=spec.elements[id];
      if(el.type!=="ObjectDetail" || action?.type!=="ActionButton" || action.children?.length) throw Error(unavailable);
      elements[id]=action;
    }
    if(key===spec.root) break;
    child=key;
    key=Object.keys(spec.elements).find(k=>spec.elements[k].children?.includes(key)) ?? "";
  }
  return {...spec,elements};
}
export async function resolve(r:Exclude<Recipe,{kind:"story"}>) {
  if(r.kind==="app"){
    const data=await getDashboard(r.connection,r.app);
    if(data.connection_id!==r.connection || data.cockpit_id!==r.app) throw Error(unavailable);
    const spec=isolate(data.cockpit.spec as DashboardSpec,r);
    const ids=new Set(Object.values(spec.elements).map(e=>e.props.card));
    const cards=await Promise.all(data.cards.filter(c=>ids.has(c.id)).map(async card=>
      valuesRead(card.sql).length ? {card} : {card,run:await runCard(card.id,null,{compare:true})}));
    return {kind:"app" as const,data,spec,cards};
  }
  if(r.kind==="answer"){
    const [run]=await runs(r,r.run);
    if(!run || (run.canvas_id||"")!==(r.canvas||"") || r.chat!==(run.kind==="chat")) throw Error(unavailable);
    const answer=(await answers(r,run)).find(a=>a.recipe.message===r.message && a.recipe.finding===r.finding);
    if(!answer) throw Error(unavailable);
    return {kind:"answer" as const,...answer};
  }
  const edition=await readBriefingEdition(r.connection,r.range,r.reader,r.schema,r.workspace,r.canvas);
  if(!edition.built) throw Error(unavailable);
  if(!r.source && !["metrics","targets"].includes(r.view) && edition.generated_at!==r.stamp)
    throw Error("This edition has changed. Choose a story from the new edition.");
  const block=edition.blocks?.find(b=>b.id===r.item && presentable(b));
  const source=edition.sources?.[r.source || block?.source || ""];
  if((r.source && !source) || source?.kind==="decision" || (!r.source && !block && !editionPart(r.item) && !["metrics","targets"].includes(r.view))) throw Error(unavailable);
  return {kind:"brief" as const,edition,source};
}

"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { getApiBase } from "./config";
import { NAV_DESTINATIONS } from "./navDestinations";

export type Profile = {
  id: string; name: string; mode: "locked" | "flexible" | "personal"; landing: string;
  sections: {label: string; items: string[]}[]; labels: Record<string, string>;
  required: string[]; hidden: string[]; widgets: string[];
  pins: {kind: "canvas" | "dashboard" | "agent"; id: string; label: string; conn: string}[];
  perspective: string; focus: string[]; onboarding: string; subscriptions: string[];
  users: string[]; groups: string[]; workspace: string; priority: number; is_default: boolean; revision: number;
};
export type AdminData = {
  rows: {id:string;published:Profile|null;draft:Profile|null;revision:number;retired:boolean}[];
  groups: {id:string;name:string}[];
  history: {id:string;revision:number;at:string;actor:string;action:string;value:Profile|null}[];
  usage: Record<string,Record<string,number>>; members: string[];
};

export const legacyAgentOpsId = "control-room";
const aliases = new Map(Object.entries({
  recents: "conversations", chat: "conversations", coworker: "conversations", "canvas-workspace": "canvases",
  health: "intelligence", briefing: "intelligence", evidence: "record", monitors: "schedules", actions: "schedules",
  query: "builder", connections: "catalog", metrics: "semantic", graph: "ontology", intel: "intel-hub",
  hub: "intel-hub", integrations: "settings", playbook: "settings", activity: "security",
  inquiries: "record", decisions: "record", missions: "record", claims: "record", corrections: "record",
  fleet: "agentic-ops", agents: "agentic-ops", [legacyAgentOpsId]: "agentic-ops", "action-centre": "agentic-ops",
  developer: "agentic-ops",
}));
export const primarySection = (id: string) => aliases.get(id) ?? id;
export const catalog = NAV_DESTINATIONS.flatMap(d => d.sections).filter(s => !aliases.has(s.id));
export function makeProfile(): Profile {
  return {id:"", name:"New profile", mode:"flexible", landing:"home", sections:[{label:"", items:["home","inbox"]}],
    labels:{}, required:["home","inbox"], hidden:[], widgets:["needs","recent","pins"], pins:[],
    perspective:"", focus:[], onboarding:"", subscriptions:[], users:[], groups:[], workspace:"", priority:0,
    is_default:false, revision:0};
}
const business = "home intelligence now inbox discover ontology catalog documents conversations canvases dashboards schedules record agentic-ops";
export const templates: Profile[] = [
  ["business","Business",business],
  ["analyst","Analyst",business+" workers intel-hub builder spreadsheets semantic declared-actions memory"],
  ["operator","AI operations",business+" workers ai-factory evals declared-actions memory semantic builder"],
  ["admin","Administration",business+" workers intel-hub ai-factory evals spend security"],
  ["all","All tools",catalog.map(s=>s.id).join(" ")],
].map(([id,name,keys])=>({...makeProfile(),id,name,sections:NAV_DESTINATIONS.map(d=>({
  label:d.id==="home"?"":d.label,items:d.sections.map(s=>s.id).filter(k=>keys.split(" ").includes(k)),
})).filter(s=>s.items.length)}));

type Access = {actor:string; org:string; workspace:string; selected:boolean; signedIn:boolean;
  canDeclareDomains?:boolean; canAnalyze:boolean; canWrite:boolean; canConnect:boolean;
  profile:Profile; base:Profile; choices:{id:string;name:string}[]; canManage:boolean};
type Experience = Access & {ready:boolean; managed:boolean; scope:string; error:string; refresh:()=>void;
  allows:(id:string)=>boolean; choose:(key:string)=>Promise<void>};
const empty: Experience = { actor:"", org:"", workspace:"", selected:false, signedIn:false, profile:makeProfile(),
  canAnalyze:false,canWrite:false,canConnect:false,base:makeProfile(), choices:[],canManage:false,ready:false,managed:true,scope:"",error:"",refresh:()=>{},
  allows:()=>false,choose:async()=>{} };
export const ExperienceContext = createContext<Experience>(empty);
export const useExperience = () => useContext(ExperienceContext);

export class ProfileConflict extends Error {}

async function call<T>(path:string, body?:unknown):Promise<T>{
  const response = await fetch(getApiBase()+"/profiles/"+path, {cache:"no-store", ...(body ? {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)
  } : {})});
  if(!response.ok){
    const detail = (await response.json().catch(()=>null))?.detail;
    const Failure = response.status === 409 ? ProfileConflict : Error;
    throw new Failure(typeof detail==="string"? detail : detail?.[0]?.msg || "Profiles unavailable. Try again.");
  }
  return response.json();
}
export function manage(workspace:string,action:"list"|"save"|"publish"|"retire"|"rollback"|"preview",value?:Profile,version?:number) {
  return call<AdminData & {impact?:{count:number;added:string[];removed:string[];warnings:string[]};saved?:string}>(
    "manage",{workspace,action,value,version});
}
export async function customize(workspace:string,value:Profile,reset=false):Promise<void>{
  await call("preferences",{workspace,action:reset?"reset":"customize",value});
}
const broadcast = "pramanyx.profiles.refresh";
export function useResolvedExperience(workspace:string, enabled=true):Experience {
  const [snapshot,setSnapshot]=useState<{key:string;data?:Access;error?:string}>();
  const seq=useRef(0);
  const load=useCallback(async()=>{
    if(!enabled) return;
    const token=++seq.current;
    try{
      const read=()=>call<Access>("me?workspace="+encodeURIComponent(workspace));
      let data=await read();
      if(token!==seq.current)return;
      if(workspace && data.workspace!==workspace) throw new Error("Profile workspace changed. Reload to continue.");
      if(!data.selected){
        // Import the former local preference once, only when still assigned by the server.
        const key="pramanyx.navigation."+JSON.stringify([data.workspace,data.signedIn?data.org:null,data.actor]);
        let id:string|null=null;
        try {id=localStorage.getItem(key)??localStorage.getItem("pramanyx.navigation."+JSON.stringify([data.workspace,data.org,data.actor]));}catch{}
        if(id && data.choices.some(c=>c.id===id)){
          await call("preferences",{workspace,action:"choose",key:id});
          const next=await read();
          if(next.workspace!==data.workspace || next.actor!==data.actor || next.org!==data.org)
            throw new Error("Profile changed. Reload to continue.");
          data=next;
        }
      }
      if(token===seq.current)setSnapshot(old=>old?.key===workspace && JSON.stringify(old.data)===JSON.stringify(data)
        ?old:{key:workspace,data});
    }catch(e){
      if(token===seq.current)setSnapshot({key:workspace,error:e instanceof Error?e.message:"Profiles unavailable"});
    }
  },[workspace,enabled]);
  useEffect(()=>{
    if(!enabled)return;
    void load();
    const sync=(event:StorageEvent)=>{if(event.key===broadcast)void load();};
    const refreshVisible=()=>{if(!document.hidden)void load();};
    const restore=(event:PageTransitionEvent)=>{if(event.persisted)refreshVisible();};
    const timer=setInterval(refreshVisible,30000);
    document.addEventListener("visibilitychange",refreshVisible);
    window.addEventListener("pageshow",restore);
    window.addEventListener("focus",load);
    window.addEventListener("storage",sync);
    return ()=>{
      ++seq.current;
      clearInterval(timer);
      document.removeEventListener("visibilitychange",refreshVisible);
      window.removeEventListener("pageshow",restore);
      window.removeEventListener("focus",load);
      window.removeEventListener("storage",sync);
    };
  },[load,enabled]);
  const refresh=useCallback(()=>{
    try{localStorage.setItem(broadcast,String(Date.now()));}catch{}
    void load();
  },[load]);
  const choose=useCallback(async(key:string)=>{
    await call("preferences",{workspace,action:"choose",key});
    refresh();
  },[workspace,refresh]);
  return useMemo(()=>{
    const data=enabled && snapshot?.key===workspace?snapshot.data:undefined;
    if(!data)return {...empty,workspace,error:snapshot?.key===workspace?snapshot.error||"":"",refresh};
    const hidden=new Set(data.profile.hidden.map(primarySection));
    const assigned=new Set(data.profile.sections.flatMap(s=>s.items));
    const visible=new Set(catalog.map(t=>t.id).filter(id=>assigned.has(id) && !hidden.has(id)));
    visible.add("settings");
    const allows=(id:string)=>visible.has(primarySection(id)) &&
      ((id!=="chat" && id!=="coworker") || data.canAnalyze===true);
    return {...data,scope:JSON.stringify([data.org,data.actor,data.workspace]),ready:true,managed:true,
      allows,error:"",refresh,choose};
  },[snapshot,workspace,enabled,choose,refresh]);
}

export function useProfileVisit(experience:Experience,route:string){
  const {profile,workspace,allows,ready}=experience;
  const tool=primarySection(route);
  const visible=ready && tool!=="settings" && allows(tool);
  useEffect(()=>{
    if(visible)void call("preferences",{workspace,action:"visit",key:profile.id,tool}).catch(()=>{});
  },[visible,tool,workspace,profile.id]);
}

"use client";

import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { getApiBase } from "./config";
import { NAV_DESTINATIONS } from "./navDestinations";

export type Profile = {
  id: string; name: string; mode: "locked" | "flexible" | "personal"; landing: string;
  sections: {label: string; items: string[]}[]; labels: Record<string, string>;
  required: string[]; hidden: string[]; widgets: string[];
  pins: {kind: "canvas" | "dashboard" | "agent"; id: string; label: string; conn: string}[];
  briefing_group?: string; designation?: string; business_scope?: string; responsibilities?: string; priorities?: string; authority?: string; escalation?: string;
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
  query: "builder", "query-history": "builder", "saved-queries": "builder", connections: "catalog", metrics: "semantic", graph: "ontology", intel: "intel-hub",
  hub: "intel-hub", integrations: "settings", playbook: "settings", activity: "security",
  inquiries: "record", decisions: "record", missions: "record", claims: "record", corrections: "record",
  fleet: "agentic-ops", agents: "agentic-ops", [legacyAgentOpsId]: "agentic-ops", "action-centre": "agentic-ops",
  developer: "agentic-ops", workers: "schedules",
}));
export const primarySection = (id: string) => aliases.get(id) ?? id;
export const catalog = NAV_DESTINATIONS.flatMap(d => d.sections).filter(s => !aliases.has(s.id));
// A profile supplies tool membership only. Always rebuild groups from the product
// catalog, including for older servers, imported drafts and previously saved layouts.
export function fixedSections(ids: Iterable<string>): Profile["sections"] {
  const tools = new Set(ids);
  return NAV_DESTINATIONS.map(group => ({
    label: group.id === "home" ? "" : group.label,
    items: group.sections.map(s => s.id).filter(id => !aliases.has(id) && tools.has(id)),
  })).filter(group => group.items.length);
}

// Presentation only. Authorization and bookmarks use the complete profile.
export function railSections(profile: Profile, contextual: ReadonlySet<string>) {
  return profile.sections.map(group => ({...group, items: group.items.filter(id => !contextual.has(id))}))
    .filter(group => group.items.length);
}

export function fixedNavigation(profile: Profile): Profile {
  return { ...profile, sections: fixedSections(profile.sections.flatMap(s => s.items)), labels: {}, hidden: [] };
}

export function makeProfile(): Profile {
  return {id:"", name:"New profile", mode:"flexible", landing:"home", sections:[{label:"", items:["home","inbox"]}],
    labels:{}, required:["home","inbox"], hidden:[], widgets:["needs","recent","pins"], pins:[],
    perspective:"", focus:[], onboarding:"", subscriptions:[], users:[], groups:[], workspace:"", priority:0,
    is_default:false, revision:0};
}
const business = "home intelligence now inbox discover ontology catalog documents conversations canvases dashboards schedules record agentic-ops";
export const templates: Profile[] = [
  ["business","Business",business],
  ["analyst","Analyst",business+" intel-hub builder spreadsheets semantic declared-actions memory"],
  ["operator","AI operations",business+" ai-factory evals declared-actions memory semantic builder"],
  ["admin","Administration",business+" intel-hub ai-factory evals spend security"],
  ["all","All tools",catalog.map(s=>s.id).join(" ")],
].map(([id,name,keys])=>({...makeProfile(),id,name,sections:fixedSections(keys.split(" "))}));

type Access = {reporting?: {title:string; team:string; manager:string; reports:string[]}; actor:string; org:string; workspace:string; selected:boolean; signedIn:boolean;
  canDeclareDomains?:boolean; canAnalyze:boolean; canWrite:boolean; canConnect:boolean;
  profile:Profile; base:Profile; choices:{id:string;name:string}[]; canManage:boolean};
type Experience = Access & {ready:boolean; managed:boolean; scope:string; error:string; refresh:()=>void;
  allows:(id:string)=>boolean};
const empty: Experience = { actor:"", org:"", workspace:"", selected:false, signedIn:false, profile:makeProfile(),
  canAnalyze:false,canWrite:false,canConnect:false,base:makeProfile(), choices:[],canManage:false,ready:false,managed:true,scope:"",error:"",refresh:()=>{},
  allows:()=>false };
export const ExperienceContext = createContext<Experience>(empty);
export const useExperience = () => useContext(ExperienceContext);

export class ProfileConflict extends Error {}
export const WORKSPACE_UNAVAILABLE = "You no longer have access to this workspace.";


async function call<T>(path:string, body?:unknown, signal?:AbortSignal):Promise<T>{
  const response = await fetch(getApiBase()+"/profiles/"+path, {cache:"no-store", signal, ...(body ? {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)
  } : {})});
  if(!response.ok){
    const detail = (await response.json().catch(()=>null))?.detail;
    if (response.status === 403 && detail?.code === "workspace_access_required") {
      throw new Error(WORKSPACE_UNAVAILABLE);
    }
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
  const activeRequest = useRef<AbortController | null>(null);
  const transientRetry = useRef<number | undefined>(undefined);
  // Cover signed pages before the browser freezes them. Keep the mounted
  // editor and its drafts while we check access on return, including portals.
  const hiddenEpoch = useRef(0);
  const [checkedEpoch, setCheckedEpoch] = useState(0);
  const signed = enabled && snapshot?.key === workspace && snapshot.data?.signedIn;
  useLayoutEffect(() => {
    if (!signed) return;
    const cover = () => {
      document.documentElement.setAttribute("data-checking-workspace", "");
      ++hiddenEpoch.current;
      ++seq.current;
      activeRequest.current?.abort();
    };
    const hide = () => { if (document.hidden) cover(); };
    hide();
    document.addEventListener("visibilitychange", hide);
    window.addEventListener("pagehide", cover);
    return () => {
      document.removeEventListener("visibilitychange", hide);
      window.removeEventListener("pagehide", cover);
      document.documentElement.removeAttribute("data-checking-workspace");
    };
  }, [signed]);
  useLayoutEffect(() => {
    if (signed && !document.hidden && checkedEpoch === hiddenEpoch.current) {
      document.documentElement.removeAttribute("data-checking-workspace");
    }
  }, [checkedEpoch, signed]);
  const load=useCallback(async()=>{
    if(!enabled) return;
    const epoch = hiddenEpoch.current;
    window.clearTimeout(transientRetry.current);
    const token=++seq.current;
    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    try{
      const response = await call<Access>("me?workspace="+encodeURIComponent(workspace), undefined, AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]));
      if(token!==seq.current)return;
      if(workspace && response.workspace!==workspace) throw new Error("Profile workspace changed. Reload to continue.");
      const base = fixedNavigation(response.base);
      const data = { ...response, base, profile: { ...base, pins: response.profile.pins } };
      if(token===seq.current)setSnapshot(old=>old?.key===workspace && JSON.stringify(old.data)===JSON.stringify(data)
        ?old:{key:workspace,data});
      if (!document.hidden) setCheckedEpoch(epoch);
    }catch(e){
      if(token!==seq.current)return;
      setSnapshot({key:workspace,error:e instanceof Error?e.message:"Profiles unavailable"});
      // Fail closed while the local service restarts. A transport failure
      // can recover before the next 30s profile poll, without a manual reload.
      if(e instanceof TypeError || (e instanceof DOMException && e.name==="TimeoutError")) transientRetry.current=window.setTimeout(()=>{
        if(token===seq.current && !document.hidden)void load();
      },3000);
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
      activeRequest.current?.abort();
      window.clearTimeout(transientRetry.current);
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
  return useMemo(()=>{
    const data=enabled && snapshot?.key===workspace?snapshot.data:undefined;
    if(!data)return {...empty,workspace,error:snapshot?.key===workspace?snapshot.error||"":"",refresh};
    const visible=new Set(data.profile.sections.flatMap(s=>s.items));
    visible.add("settings");
    const allows=(id:string)=>visible.has(primarySection(id)) &&
      ((id!=="chat" && id!=="coworker") || data.canAnalyze===true);
    return {...data,scope:JSON.stringify([data.org,data.actor,data.workspace]),ready:true,managed:true,
      allows,error:"",refresh};
  },[snapshot,workspace,enabled,refresh]);
}

export function useProfileVisit(experience:Experience,route:string){
  const {profile,workspace,allows,ready}=experience;
  const tool=primarySection(route);
  const visible=ready && tool!=="settings" && allows(tool);
  useEffect(()=>{
    if(visible)void call("preferences",{workspace,action:"visit",key:profile.id,tool}).catch(()=>{});
  },[visible,tool,workspace,profile.id]);
}

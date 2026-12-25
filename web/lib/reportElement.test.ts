import { describe, expect, it, vi } from "vitest";
import { briefChoices, reportBlocks, resolve, isolate, appChoices, sameSource } from "@/components/elements/sources";
import { reportDashboard } from "./dashboards/start";
import { checkDashboardSpec } from "./dashboards/rules";
import { recipe } from "./reportElement";
import type { BriefingEdition } from "./api";

vi.mock("./pastRun",()=>({readPastRun:async()=>({messages:[]})}));
vi.mock("./api",()=>({getRunsPage:async()=>[{id:"i",kind:"investigation",connection_id:"retail"}]}));
vi.mock("./chatTurn",()=>({projectThread:()=>[{assistantMsg:{id:"response"},turn:{
  headline:"Headline",columns:[],rows:[],deepReport:{phases:[
    {phase_id:"intake",findings:[{finding_id:"internal",columns:["x"],rows:[[42]]}]},
    {phase_id:"sales",findings:[{finding_id:"platform",title:"By platform",columns:["Orders"],rows:[[19]]}]},
  ]},
}}]}));
const scope={workspace:"org",connection:"retail"};
describe("App report sources",()=>{
  it("reads the selected exhibit instead of the report's empty top-level table",async()=>{
    const ref={...scope,kind:"answer",run:"i",message:"response",chat:false,view:"table",finding:"platform"} as const;
    await expect(resolve(ref)).resolves.toMatchObject({source:{label:"By platform",rows:[[19]]}});
    await expect(resolve({...ref,finding:"internal"})).rejects.toThrow();
    await expect(resolve({...ref,connection:"other"})).rejects.toThrow();
  });
  it("keeps the exact exhibit on display edits and refuses a different source",()=>{
    const ref={...scope,kind:"answer",run:"i",message:"response",chat:false,view:"table",finding:"platform"} as const;
    expect(sameSource(ref,{...ref,view:"chart"})).toBe(true);
    expect(sameSource(ref,{...ref,finding:"country"})).toBe(false);
    expect(sameSource(ref,{...ref,message:"other"})).toBe(false);
    const lead={...scope,kind:"brief",reader:"Sales",range:{preset:"yesterday"},item:"lead",stamp:"now",view:"original"} as const;
    expect(sameSource(lead,{...lead,reader:"Finance"})).toBe(false);
    expect(sameSource(lead,{...lead,stamp:"later"})).toBe(false);
  });
  it("reflows a linked note without changing its source app",()=>{
    const spec={root:"page",elements:{
      page:{type:"Cockpit",props:{title:"Trading"},children:["section"]},
      section:{type:"Section",props:{title:"Trading",grid:12},children:["other","note"]},
      note:{type:"Note",props:{text:"Trading scope",w:3,h:2,x:6,y:4},children:[]},
      other:{type:"Note",props:{text:"Other note"},children:[]},
    }};
    const view=isolate(spec,{...scope,kind:"app",app:"app",item:"note",type:"Note"});
    expect(checkDashboardSpec(view).issues).toEqual([]);
    expect(view.elements.section.props.grid).toBeUndefined();
    expect(view.elements.section.children).toEqual(["note"]);
    expect(view.elements.other).toBeUndefined();
    expect(spec.elements.section.props.grid).toBe(12);
    expect(spec.elements.note.props.w).toBe(3);
  });
  it("offers only reporting blocks and carries the filter with its table",()=>{
    const blocks=[{id:"select",type:"control"},{id:"table",type:"table",listens:"select"},
      {id:"priority",type:"decision",listens:"select"}];
    const edition={built:true,generated_at:"now",period:{},blocks} as BriefingEdition;
    expect(briefChoices(edition,{...scope,reader:"",range:{preset:"yesterday"}}).map(c=>c.name)).toEqual(["control","table","Edition heading"]);
    expect(reportBlocks(blocks,"table")).toEqual(blocks.slice(0,2));
    expect(reportBlocks(blocks,"select")).toEqual(blocks.slice(0,2));
    expect(()=>reportBlocks(blocks,"priority")).toThrow();
  });
  it("validates native reports and refuses a second binding, embedded data, priorities or nested apps",()=>{
    const spec=reportDashboard("Sales");
    const slot=Object.values(spec.elements).find(el=>el.type==="ReportView")!;
    const story={...scope,kind:"story",view:"lead",text:"Sales grew."};
    slot.props.element="a".repeat(32);
    expect(checkDashboardSpec(spec).issues.length).toBeGreaterThan(0);
    slot.props.report=story;
    expect(checkDashboardSpec(spec).issues.length).toBeGreaterThan(0);
    delete slot.props.element;
    const [choice]=appChoices(scope,"app",spec,[]);
    expect(choice.recipe.kind).toBe("app");
    if(choice.recipe.kind==="app") expect(checkDashboardSpec(isolate(spec,choice.recipe)).issues).toEqual([]);
    expect(appChoices({...scope,workspace:"other"},"app",spec,[])).toHaveLength(0);
    expect(checkDashboardSpec(spec).issues).toEqual([]);
    for(const invalid of [{...story,view:"decision"},{...story,rows:[[1]]},
      {...scope,kind:"app",app:"other",item:"item",type:"Note"}]){
      slot.props.report=invalid;
      expect(checkDashboardSpec(spec).issues.length).toBeGreaterThan(0);
    }
  });
  it("rejects unconfigured reports as sources and never embeds evidence",()=>{
    const spec=reportDashboard("Daily sales");
    expect(checkDashboardSpec(spec).issues).toEqual([]);
    expect(appChoices(scope,"app",spec,[])).toHaveLength(0);
    const item=Object.keys(spec.elements).find(k=>spec.elements[k].type==="ReportView")!;
    expect(()=>isolate(spec,{...scope,kind:"app",app:"app",item,type:"ReportView"})).toThrow();
    expect(recipe.safeParse({...scope,kind:"app",app:"app",item,type:"Note",rows:[[1]]}).success).toBe(false);
  });
});

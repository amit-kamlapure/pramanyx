import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@/lib/testing";
import type { Operator } from "./profileFormat";
import { QueryHistory } from "./QueryHistory";
import { CONNECTORS } from "@/lib/connectors.gen";
import { layout } from "./QueryGraph";

const node = (id:number,parent:number|null):Operator => ({
  id,parent,name:id===1?"HASH_JOIN":id===3?"FILTER":"SEQ_SCAN",rows:3,scanned:5,ms:id===1?3:1,
  peak:null,bytes:50,details:{Type:"Test"},
});
const nodes = [node(1,null),node(2,1),node(3,1),node(4,3)];
const run = {id:"a",sql:"SELECT count(*) FROM orders",finished:"2026-01-01T11:00:00Z",
  status:"Finished",ms:10,source:"query_workbench",rows:3,available:true};
const profile = {nodes,peak:1024,latency:8,cpu:5,scanned:15,read:1,written:0,spill:0,engine:"DuckDB"};
afterEach(()=>{cleanup();vi.unstubAllGlobals();window.history.replaceState(null,"","/");});

it("keeps inputs below their consumer, centered and separate",()=>{
  const points=layout(nodes);
  expect(points.get(2)!.x).toBeLessThan(points.get(1)!.x);
  expect(points.get(3)!.x).toBeGreaterThan(points.get(1)!.x);
  expect(points.get(4)!.y).toBeGreaterThan(points.get(3)!.y);
});

it("opens a recorded profile, changes overlays and jumps to a ranked operator without executing SQL",async()=>{
  const fetcher=vi.fn(async(url:string)=>({ok:true,json:async()=>({items:[url.includes("run_id=")?{...run,profile}:run]})}));
  vi.stubGlobal("fetch",fetcher);
  render(<QueryHistory conn="abc" connections={[{id:"abc",name:"Training"}]} onConnectionChange={()=>{}}/>);
  fireEvent.click(await screen.findByText(run.sql));
  expect(await screen.findByText(/50% of measured operator time/)).toBeTruthy();
  fireEvent.click(await screen.findByText("View query profile"));
  expect(screen.queryByText("View query profile")).toBeNull();
  expect(screen.queryByText("Memory peak")).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"Rows"}));
  expect(screen.getByText(/Only the query peak/)).toBeTruthy();
  fireEvent.click(screen.getByText("Top operators"));
  expect(screen.getByText("3 ms · 50.0%")).toBeTruthy();
  fireEvent.click(screen.getByText("Join (1)"));
  expect(screen.queryByText("#2 SEQ_SCAN")).toBeNull();
  fireEvent.click(screen.getByText("#1 HASH_JOIN"));
  expect(screen.getByText("#1 · HASH_JOIN")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Find operators"),{target:{value:"SEQ_SCAN"}});
  expect(screen.getByText("Next · 2")).toBeTruthy();
  fireEvent.click(screen.getByText("SQL"));
  expect(screen.getByText("Executed SQL")).toBeTruthy();
  expect(fetcher.mock.calls.every(([url])=>url.includes("/query/history/abc"))).toBe(true);
});

it("clears the details when the new request is refused",async()=>{
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>url.includes("run_id=") ?
    {ok:false,json:async()=>({detail:"Withheld by policy"})} : {ok:true,json:async()=>({items:[run]})}));
  render(<QueryHistory conn="abc" connections={[{id:"abc",name:"Training"}]} onConnectionChange={()=>{}}/>);
  fireEvent.click(await screen.findByText(run.sql));
  expect(await screen.findByText("Withheld by policy")).toBeTruthy();
  expect(screen.queryByText("View query profile")).toBeNull();
});

it("opens a linked run on the full page and clears the link on Escape",async()=>{
  window.history.replaceState(null,"","/?tab=query-history&conn=abc&run=a");
  vi.stubGlobal("fetch",vi.fn(async()=>({ok:true,json:async()=>({items:[{...run,profile}]})})));
  render(<QueryHistory conn="abc" connections={[{id:"abc",name:"Training"}]} onConnectionChange={()=>{}}/>);
  expect(await screen.findByText("View query profile")).toBeTruthy();
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.keyDown(window,{key:"Escape"});
  expect(screen.queryByText("View query profile")).toBeNull();
  expect(window.location.search).toBe("?tab=query-history&conn=abc");
  window.history.replaceState(null,"","/");
});

it("searches across pages without putting SQL into links, and resets the cursor",async()=>{
  const requests:{url:string;body:{search:string;after:string}}[]=[];
  vi.stubGlobal("fetch",vi.fn(async(url:string,init:RequestInit)=>{
    const body=JSON.parse(String(init.body));
    requests.push({url,body});
    return {ok:true,json:async()=>({items:[{...run,sql:body.search || body.after || "First"}],more:true,after:"cursor"})};
  }));
  render(<QueryHistory conn="abc" connections={[{id:"abc",name:"Training"}]} onConnectionChange={()=>{}}/>);
  await screen.findByText("First");
  fireEvent.click(screen.getByText("Next"));
  await screen.findByText("cursor");
  fireEvent.change(screen.getByLabelText("Search all runs"),{target:{value:"sensitive SQL"}});
  await screen.findByText("sensitive SQL");
  expect(requests.at(-1)?.body.after).toBe("");
  expect(requests.every(r=>!r.url.includes("sensitive"))).toBe(true);
  expect(window.location.href).not.toContain("sensitive");
});

it("does not invent a PostgreSQL operator plan or server time",async()=>{
  vi.stubGlobal("fetch",vi.fn(async()=>({ok:true,json:async()=>({items:[{...run,
    profile:{engine:"PostgreSQL",driver:5,fetch:1,nodes:[]}}]})})));
  render(<QueryHistory conn="abc" connections={[{id:"abc",name:"Training"}]} onConnectionChange={()=>{}}/>);
  fireEvent.click(await screen.findByText(run.sql));
  await screen.findByText(/Engine time unavailable/);
  expect(screen.queryByText("View query profile")).toBeNull();
  expect(screen.getByText("Connector fetch")).toBeTruthy();
});

it("refreshes the current filter on return from SQL Editor",async()=>{
  let latest="First";
  vi.stubGlobal("fetch",vi.fn(async(_url:string,init:RequestInit)=>({
    ok:true,json:async()=>({items:[{...run,sql:JSON.parse(String(init.body)).search+" "+latest}]})
  })));
  const history=(active:boolean)=><QueryHistory active={active} conn="abc"
    connections={[{id:"abc",name:"Training"}]} onConnectionChange={()=>{}}/>;
  const view=render(history(true));
  fireEvent.change(screen.getByLabelText("Search all runs"),{target:{value:"Monthly"}});
  await screen.findByText("Monthly First");
  view.rerender(history(false));
  latest="Second";
  view.rerender(history(true));
  await screen.findByText("Monthly Second");
});


it("links a source ID to its own run and labels the absence of physical stages",async()=>{
  const id = "01ef0000-0000-1000-8000-000000000001";
  const warehouse = Object.values(CONNECTORS).find(c => c.fields.some(field => field.key === "http_path"))!;
  const back = vi.fn();
  const copy = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator",{...navigator, clipboard:{writeText:copy}});
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>({ok:true,json:async()=>({items:[url.includes("run_id=")?
    {...run,profile:{engine:warehouse.label,native_id:id,nodes:[]}}:run]})})));
  render(<QueryHistory conn="abc" connections={[{id:"abc",name:"Training"}]} onConnectionChange={()=>{}}
    onReturnToEditor={back}/>);
  fireEvent.click(await screen.findByText(run.sql));
  expect(await screen.findByText(id)).toBeTruthy();
  expect(screen.getByText(/Physical stages unavailable/)).toBeTruthy();
  expect(screen.getByText(/Measured by Pramanyx/)).toBeTruthy();
  expect(screen.queryByText("View query profile")).toBeNull();
  expect(window.location.href).not.toContain(id);
  fireEvent.click(screen.getByText("Copy ID"));
  expect(await screen.findByText("Copied")).toBeTruthy();
  expect(copy).toHaveBeenCalledWith(id);
  fireEvent.click(screen.getByText("Back to SQL Editor"));
  expect(back).toHaveBeenCalledOnce();
});

import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@/lib/testing";
import { OpenInQueryProvider } from "@/lib/openInQuery";
import { SavedQueries } from "./SavedQueries";

afterEach(() => {cleanup();vi.unstubAllGlobals();});

it("opens a scoped draft even when another source uses the same name", async () => {
  const connections = [{id:"east",name:"East"},{id:"west",name:"West"}];
  const queries = connections.map(c => ({id:c.id,connection_id:c.id,name:"Revenue",sql:"select "+c.id,
    updated_at:"2026-12-14T10:00:00Z",schema_name:c.id,owner:c.name,param_defs:{month:{type:"text"}}}));
  const fetcher = vi.fn(async () => ({ok:true,json:async()=>queries}));
  vi.stubGlobal("fetch",fetcher);
  const open = vi.fn();
  const view = (conn:string) => <OpenInQueryProvider value={open}>
    <SavedQueries key={conn} active conn={conn} connections={connections} onConnectionChange={()=>{}}/>
  </OpenInQueryProvider>;
  const {rerender} = render(view("east"));
  fireEvent.click(await screen.findByText("Preview"));
  expect(screen.getByText("select east")).toBeTruthy();
  rerender(view("west"));
  fireEvent.click(await screen.findByText("Preview"));
  expect(screen.queryByText("select east")).toBeNull();
  expect(open).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Open draft"));
  expect(open).toHaveBeenCalledWith({connId:"west",mode:"sql",name:"Revenue",sql:"select west",
    schemaName:"west",paramDefs:queries[1].param_defs});
  expect(fetcher).toHaveBeenCalledTimes(2);
});

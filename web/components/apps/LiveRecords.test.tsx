import { act, createRef } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@/lib/testing";
import { changesBetween, editsOf, noEdits, validBinding, withEdits } from "@/lib/apps/edits";
import { LiveRecords, type StageInput } from "./LiveRecords";
import { LiveAction } from "./LiveAction";
import { ExperienceContext } from "@/lib/profiles";
import { getAppRequest } from "@/lib/api";

const api = vi.hoisted(() => ({
  readSheet: vi.fn(), readRows: vi.fn(), setCells: vi.fn(), runOrPropose: vi.fn(), getDeclaredActions: vi.fn(),
}));
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: () => ({
    getVirtualItems: () => [{index:0,start:0,size:30,key:0}],
    getTotalSize: () => 30, scrollToIndex: () => {}, range: {startIndex:0,endIndex:0},
  }),
}));
vi.mock("@/lib/sheets", async importOriginal => ({...await importOriginal<typeof import("@/lib/sheets")>(),...api, isStale: (e: {status: number}) => e.status === 409}));
vi.mock("@/lib/objects", () => api);
vi.mock("@/lib/api", async orig => ({...await orig<typeof import("@/lib/api")>(), getAppRequest:vi.fn()}));

const binding = {sheet:"s1", fields:["c1","c2"], settings:{target:"c1"}, action:""};
const sheet = {id:"s1", name:"Plan", access:"edit", columns:[
  {id:"c1",name:"Units",kind:"number",role:"stored"}, {id:"c2",name:"Total",kind:"number",role:"computed"}
]};
const rows = {columns:["c2","c1"], rows:[[42,50,25]], changed:{}, versions:{"42":{c1:3}}, total:1};

beforeEach(() => {
  vi.clearAllMocks();
  api.readSheet.mockResolvedValue(sheet);
  api.readRows.mockResolvedValue(rows);
  api.setCells.mockResolvedValue({change_id:"ok"});
});
it("preserves references in the version, never the source value", () => {
  const edits = {...noEdits(),binding};
  expect(changesBetween(noEdits(),edits)).toBe(1);
  expect(editsOf(withEdits("<html></html>",edits))).toEqual(edits);
  expect(validBinding({...binding,sheet:"../other"})).toBe(false);
});
it("previews by column id and commits only after human review with the row and version read", async () => {
  const update = vi.fn();
  render(<LiveRecords binding={binding} onValues={update}/>);
  await waitFor(() => expect(update).toHaveBeenCalledWith({target:25}));
  expect(screen.queryByLabelText("Total")).toBeNull();
  fireEvent.change(screen.getByLabelText("Units"),{target:{value:"30"}});
  await waitFor(() => expect(update).toHaveBeenCalledWith({target:30}));
  fireEvent.click(screen.getByText("Review changes"));
  expect(api.setCells).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Save to sheet"));
  await screen.findByText(/Change ok/);
  expect(api.setCells).toHaveBeenCalledWith("s1",[{column:"c1",row:42,version:3,value:"30",app_before:25}]);
});
it("follows outside edits and protects a draft from conflicts", async () => {
  const update = vi.fn();
  render(<LiveRecords binding={binding} onValues={update}/>);
  await screen.findByLabelText("Units");
  api.readRows.mockResolvedValue({...rows,rows:[[42,70,35]]});
  fireEvent.click(screen.getByText("Refresh"));
  await waitFor(() => expect(update).toHaveBeenCalledWith({target:35}));
  fireEvent.change(screen.getByLabelText("Units"),{target:{value:"30"}});
  fireEvent.click(screen.getByText("Review changes"));
  api.readRows.mockResolvedValue(rows);
  fireEvent.click(screen.getByText("Refresh"));
  await screen.findByText(/source changed/);
  expect(screen.queryByText("Save to sheet")).toBeNull();
  fireEvent.click(screen.getByText("Reapply draft"));
  expect(screen.queryByText("Save to sheet")).toBeNull();
  fireEvent.click(screen.getByText("Review changes"));
  expect(screen.getByText(/Units · 25/)).toBeTruthy();
  expect(api.setCells).not.toHaveBeenCalled();
});
it("accepts only mapped suggestions, freezes review and preserves the connection", async () => {
  const ref = createRef<StageInput>();
  render(<LiveRecords binding={binding} connectionId="theLook" stageRef={ref}/>);
  const field = await screen.findByLabelText("Units") as HTMLInputElement;
  expect(screen.getByRole("link").getAttribute("href")).toContain("&conn=theLook");
  act(() => { ref.current?.("c2","999"); ref.current?.("toString","111"); });
  expect(field.value).toBe("25");
  act(() => ref.current?.("target","38"));
  expect(field.value).toBe("38");
  fireEvent.click(screen.getByText("Review changes"));
  act(() => ref.current?.("target","200"));
  expect(screen.getByText("38")).toBeTruthy();
  expect(api.setCells).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Discard"));
  expect((screen.getByLabelText("Units") as HTMLInputElement).value).toBe("25");
});
it("reviews all changes from a scenario preset together and ignores changes during review", async () => {
  const ref = createRef<StageInput>();
  const inputs = {...binding,settings:{growth:"c1",cost:"c2"}};
  api.readSheet.mockResolvedValue({...sheet, columns:[sheet.columns[0],{...sheet.columns[1],role:"stored"}]});
  render(<LiveRecords binding={inputs} stageRef={ref}/>);
  await screen.findByText("Show fields");
  act(() => {
    ref.current?.("growth","10");
    ref.current?.("cost","0.50");
  });
  expect(api.setCells).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Review changes"));
  expect(screen.getByText("10")).toBeTruthy();
  expect(screen.getByText("0.50")).toBeTruthy();
  act(() => ref.current?.("cost","7"));
  fireEvent.click(screen.getByText("Save to sheet"));
  await screen.findByText(/Change ok/);
  expect(api.setCells).toHaveBeenCalledTimes(1);
  expect(api.setCells).toHaveBeenCalledWith("s1",[
    {column:"c1",row:42,version:3,value:"10",app_before:25},
    {column:"c2",row:42,version:0,value:"0.50",app_before:50},
  ]);
});
it("drops linked values when access disappears",async () => {
  const update = vi.fn();
  api.readSheet.mockResolvedValue({...sheet,access:"view"});
  render(<LiveRecords binding={binding} onValues={update}/>);
  await waitFor(() => expect(update).toHaveBeenCalledWith({target:25}));
  expect(screen.queryByLabelText("Units")).toBeNull();
  api.readSheet.mockRejectedValue({status:403});
  fireEvent.click(screen.getByText("Refresh"));
  await waitFor(() => expect(update).toHaveBeenLastCalledWith(null));
  expect(screen.queryByText("Plan")).toBeNull();
});
it("requires a confirmed declared action and reports pending approval without claiming execution",async () => {
  api.getDeclaredActions.mockResolvedValue({plan:{id:"plan",kind:"side_effect",display_name:"Publish plan",params:[]}});
  api.runOrPropose.mockResolvedValue({status:"proposed",inbox_id:"q1"});
  const done = vi.fn();
  render(<LiveAction connectionId="nw" id="plan" title="Planner" onRun={done}/>);
  fireEvent.click(await screen.findByText("Review action"));
  const confirm = await screen.findByText("Confirm action");
  expect(api.runOrPropose).not.toHaveBeenCalled();
  fireEvent.click(confirm);
  await screen.findByText(/Awaiting approval in Inbox/);
  expect(done).not.toHaveBeenCalled();
});

it("recovers an outstanding App request after reload, then displays the verified outcome",async () => {
  api.getDeclaredActions.mockResolvedValue({plan:{id:"plan",kind:"side_effect",display_name:"Publish plan",params:[]}});
  const row: NonNullable<Awaited<ReturnType<typeof getAppRequest>>> = {
    id:"r1",params:{order_id:21},status:"pending",detail:{app_id:"a1"}, connection_id:"nw",
    schema_name:"",kind:"declared_action",grant_id:"",action_id:"plan",reasoning:"",proposer:"alex",
    source:"cockpit",status_message:"",outcome:{},created_at:"",resolved_at:null,resolved_by:"",
  };
  vi.mocked(getAppRequest).mockResolvedValue(row);
  const done = vi.fn();
  const ui = <ExperienceContext.Provider value={{scope:"org/alex/w1"} as React.ContextType<typeof ExperienceContext>}>
    <LiveAction appId="a1" connectionId="nw" id="plan" title="Planner" onRun={done}/>
  </ExperienceContext.Provider>;
  const page = render(ui);
  await screen.findByText("Request r1");
  expect(getAppRequest).toHaveBeenCalledWith("nw","a1","plan");
  expect((await screen.findByText("Review action") as HTMLButtonElement).disabled).toBe(true);
  expect(done).not.toHaveBeenCalled();
  page.unmount();
  vi.mocked(getAppRequest).mockResolvedValue({...row,status:"executed",detail:{execution_check:"verified"}});
  render(ui);
  await screen.findByText(/Verification verified/);
  expect(done).toHaveBeenCalledTimes(1);
});

it("synchronizes the sheet, scenario and draft without writing or accepting out-of-range suggestions", async () => {
  const ref = createRef<StageInput>();
  const update = vi.fn();
  render(<LiveRecords binding={binding} stageRef={ref} onValues={update}
    limits={{target:{min:0,max:40,step:0.5}}} />);
  await waitFor(() => expect(update).toHaveBeenCalledWith({target:25}));
  act(() => ref.current?.("target","41"));
  act(() => ref.current?.("target","27.25"));
  expect(screen.queryByText("Review changes")).toBeNull();
  act(() => ref.current?.("target","27.5"));
  await waitFor(() => expect(update).toHaveBeenLastCalledWith({target:27.5}));
  fireEvent.click(screen.getByText("Discard"));
  await waitFor(() => expect(update).toHaveBeenLastCalledWith({target:25}));
  expect(api.setCells).not.toHaveBeenCalled();
});

it("re-reads the connected sheet on a save event and ignores unrelated sheets", async () => {
  const {notifySheet} = await import("@/lib/sheetEvents");
  const update = vi.fn();
  render(<LiveRecords binding={binding} onValues={update}/>);
  await waitFor(() => expect(update).toHaveBeenLastCalledWith({target:25}));
  const count = api.readRows.mock.calls.length;
  act(() => notifySheet("another"));
  expect(api.readRows).toHaveBeenCalledTimes(count);
  api.readRows.mockResolvedValue({...rows,rows:[[42,80,40]]});
  act(() => notifySheet("s1"));
  await waitFor(() => expect(update).toHaveBeenLastCalledWith({target:40}));
  expect(api.setCells).not.toHaveBeenCalled();
});

it("edits the native grid and slider as one draft, including undo and review", async () => {
  const slot = document.body.appendChild(document.createElement("div"));
  const ref = createRef<StageInput>();
  const update = vi.fn();
  const inputs = {...binding,fields:["c1"]};
  api.readSheet.mockResolvedValue({...sheet, rules:[], source:{kind:"blank"}});
  try {
    render(<LiveRecords binding={inputs} slot={slot} stageRef={ref} onValues={update} />);
    const grid = await screen.findByRole("grid");
    act(() => ref.current?.("target","36"));
    expect(screen.getByRole("gridcell").textContent).toBe("36");
    expect(screen.getByLabelText("Saved Units").textContent).toBe("25");
    expect(screen.getByText("Plan", {selector:"[role=rowheader]"})).toBeTruthy();
    fireEvent.doubleClick(screen.getByRole("gridcell"));
    const input = screen.getByLabelText("New value for Units");
    fireEvent.change(input, {target:{value:"34"}});
    fireEvent.keyDown(input, {key:"Enter"});
    await waitFor(() => expect(update).toHaveBeenLastCalledWith({target:34}));
    fireEvent.keyDown(grid, {key:"z",ctrlKey:true});
    expect(update).toHaveBeenLastCalledWith({target:36});
    fireEvent.keyDown(grid, {key:"y",ctrlKey:true});
    expect(update).toHaveBeenLastCalledWith({target:34});
    fireEvent.click(screen.getByText("Review changes"));
    expect(api.setCells).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("Save to sheet"));
    await waitFor(() => expect(api.setCells).toHaveBeenCalledWith("s1",
      [{column:"c1",row:42,version:3,value:"34",app_before:25}]));
  } finally { slot.remove(); }
});

it("offers the shared table on an existing binding and undoes an entire preset together", async () => {
  const ref = createRef<StageInput>();
  api.readSheet.mockResolvedValue({...sheet, rules:[], source:{kind:"blank"},
    columns:[sheet.columns[0],{...sheet.columns[1],role:"stored"}]});
  render(<LiveRecords binding={{...binding,settings:{units:"c1",cost:"c2"}}} stageRef={ref}/>);
  fireEvent.click(await screen.findByText("Show table"));
  act(() => {
    ref.current?.("units","28",1);
    ref.current?.("cost","65",1);
  });
  const plan = () => screen.getAllByRole("gridcell").map(cell => cell.textContent);
  expect(plan()).toEqual(["28","65"]);
  fireEvent.click(screen.getByText("Undo"));
  expect(plan()).toEqual(["25","50"]);
  fireEvent.click(screen.getByText("Redo"));
  expect(plan()).toEqual(["28","65"]);
  expect(api.setCells).not.toHaveBeenCalled();
});

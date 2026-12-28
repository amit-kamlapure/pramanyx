// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { change, fireEvent, render, screen, waitFor, within } from "@/lib/testing";
import { setActiveWorkspace } from "@/lib/workspace";
import { PointAnalysisContext } from "./PointAnalysis";
import { Watch } from "./Watch";

afterEach(()=>{setActiveWorkspace(null);vi.unstubAllGlobals();});
const reading={days:["2026-12-24","2026-12-25"],values:["100","88"],metric:"revenue",version:1,
  notes:[],crossed:true,change:"-12"};
const first={kind:"Watch started",revision:1,received:"2026-12-26T12:00:00Z",analyst:"Analyst",reading,
  rule:{direction:"either",percent:10}};
const empty={timeline:[],status:{},available:true,mine:true,revision:0,owner:"me"};
const running={...empty,status:{enabled:true},timeline:[first],revision:1};
const proposal={kind:"Proposed",revision:2,received:first.received,decision:"Check promotion",
  due:"2026-12-27",goal:"at least",target:90,baseline:reading};
const click=async(name:string)=>fireEvent.click(await screen.findByRole("button",{name}));

async function mount(responses:object[],team=false,revision?:number) {
  setActiveWorkspace("shop");
  const calls:Record<string,unknown>[]=[];
  vi.stubGlobal("fetch",async(_url:string,init:RequestInit)=>{
    calls.push(JSON.parse(String(init.body)));
    const reply=responses.shift();
    return reply instanceof Response ? reply : Response.json(reply);
  });
  render(<PointAnalysisContext.Provider value={{agents:[],team,busy:false,run:vi.fn(),
    watch:{connection:"orders",workspace:"shop",audience:"viewer"}}}>
    <Watch agent="a" source="card" revision={revision}/>
  </PointAnalysisContext.Provider>);
  await click(revision?"Review decision":"Watch & decide");
  return calls;
}

it("binds a private threshold and quiet hours to a preview before activation",async()=>{
  const calls=await mount([empty,{preview:"reviewed",reading,filters:{},analyst:"Analyst"},running]);
  change(await screen.findByLabelText("Notifications"),{target:{value:"quiet"}});
  await click("Preview latest days");
  expect(await screen.findByText(/Alert threshold reached/)).toBeVisible();
  expect(calls.map(c=>c.action)).toEqual(["open","preview"]);
  await click("Start private watch");
  await screen.findByRole("button",{name:"Stop watch"});
  expect(calls[2]).toMatchObject({preview:"reviewed",source:"card",agent:"a",team:false,audience:"viewer",
    rule:{quiet_from:22,quiet_until:7,percent:10,metric:"revenue"}});
  expect(calls[2]).not.toHaveProperty("reading");
});

it("does not approve implicitly and shows the saved owner and baseline",async()=>{
  const state={...running,revision:2,stage:"Proposed",timeline:[first,proposal]};
  const calls=await mount([state,{...state,stage:"Approved",revision:3}]);
  await click("Review approval");
  expect(screen.getByText(/will not execute/)).toBeVisible();
  expect(calls).toHaveLength(1);
  await click("Record approval");
  await waitFor(()=>expect(calls[1]).toMatchObject({action:"approve",revision:2}));
  expect(await screen.findByRole("button",{name:"Measure follow-up"})).toBeVisible();
});

it("lets other readers inspect a team decision without owner controls",async()=>{
  await mount([{...running,mine:false,owner:"user:ana",revision:2,stage:"Proposed",timeline:[first,proposal]}],true);
  expect(await screen.findByText("Check promotion")).toBeVisible();
  expect(screen.getByText(/user:ana/)).toBeVisible();
  expect(screen.queryByRole("button",{name:"Review approval"})).toBeNull();
  expect(screen.queryByRole("button",{name:"Stop watch"})).toBeNull();
});

const mark={id:"private-incident-id",opened_revision:1};
const opening={...first,incident:{...mark,transition:"opened"}};
const repeated={kind:"Checked",revision:2,automatic:true,attempt:2,received:"2026-12-27T01:00:05Z",
  reading:{...reading,days:["2026-12-25","2026-12-26"],values:["88","77"],change:"-12.5"},
  incident:{...mark,transition:"continued"}};
const recovered={kind:"Checked",revision:3,automatic:true,attempt:1,received:"2026-12-28T01:00:00Z",
  reading:{...reading,days:["2026-12-26","2026-12-27"],values:["77","78"],change:"1.3",crossed:false},
  incident:{...mark,transition:"recovered"}};
const delayed={...running,mine:false,owner:"user:reviewer",timeline:[opening],
  incident:{...mark,last_breach_revision:1,recovered_revision:null},
  status:{enabled:true,delayed_day:"2026-12-26",attempts:1,due:1798333205,error:"Temporary read failure. Retrying."}};
const resolved={...delayed,status:{enabled:true},timeline:[opening,repeated,recovered],revision:3,
  incident:{...mark,last_breach_revision:2,recovered_revision:3}};

it("separates a missing daily check from the open incident and clears the delay on refresh",async()=>{
  const calls=await mount([delayed,resolved],true);
  const alert=await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Check delayed · 2026-12-26 UTC");
  expect(alert).toHaveTextContent("Attempts · 1");
  expect(alert).toHaveTextContent("Retry scheduled for");
  expect(screen.queryByText(/Next check/)).toBeNull();
  expect(screen.getByText("Last recorded reading · #1")).toBeVisible();
  expect(screen.getByText("Incident #1 · Open")).toBeVisible();
  expect(screen.queryByRole("button",{name:/Latest breach/})).toBeNull();
  await click("Refresh");
  expect(await screen.findByText("Incident #1 · Recovered")).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByText(/Last recorded reading/)).toBeNull();
  expect(calls.map(c=>c.action)).toEqual(["open","open"]);
});

it("opens the exact incident readings for a channel reader without a new request or owner controls",async()=>{
  const calls=await mount([resolved],true);
  const card=await screen.findByRole("region",{name:"Incident evidence"});
  for(const [title,summary,change] of [
    ["First breach · 2026-12-25 UTC · #1",/Watch started · Incident #1 opened/,"-12.00%"],
    ["Latest breach · 2026-12-26 UTC · #2",/Checked · Incident #1 continued · Attempt 2/,"-12.50%"],
    ["Recovery · 2026-12-27 UTC · #3",/Checked · Incident #1 recovered · Attempt 1/,"+1.30%"],
  ] as const) {
    fireEvent.click(within(card).getByRole("button",{name:title}));
    const heading=screen.getByText(summary);
    expect(heading).toHaveFocus();
    expect(heading.closest("details")).toBeVisible();
    expect(heading.closest("details")).toHaveTextContent(change);
  }
  expect(screen.queryByRole("button",{name:/Check now|Stop watch|Propose decision|Approve/})).toBeNull();
  expect(screen.queryByText(/private-incident-id/)).toBeNull();
  expect(calls.map(c=>c.action)).toEqual(["open"]);
});

it("keeps a post's selected revision and distinguishes retry receipts from delayed readings",async()=>{
  const retry={kind:"Retry completed",revision:2,automatic:true,attempt:2,received:first.received};
  await mount([{...delayed,revision:2,status:{enabled:false,error:"Retry limit reached."},timeline:[opening,retry]}],false,1);
  expect(await screen.findByText("Incident #1 · No recovery recorded")).toBeVisible();
  expect(screen.getByText(/Watch started · Incident #1 opened/).closest("details")).toHaveAttribute("open");
  expect(screen.getByText(/Retry completed · Attempt 2/)).toBeVisible();
  expect(screen.getByRole("alert")).toHaveTextContent("Retry limit reached.");
  expect(screen.queryByText(/Check delayed/)).toBeNull();
  expect(screen.queryByRole("button",{name:/Recovery/})).toBeNull();
});

it("clears incident evidence when the refreshed thread is no longer visible",async()=>{
  await mount([delayed,Response.json({detail:"Thread unavailable."},{status:403})],true);
  await screen.findByRole("region",{name:"Incident evidence"});
  await click("Refresh");
  expect(await screen.findByText("Thread unavailable.")).toBeVisible();
  expect(screen.queryByRole("region",{name:"Incident evidence"})).toBeNull();
  expect(screen.queryByText(/Business Fabric history|Check delayed/)).toBeNull();
});

const controlled={...delayed,mine:true,status:{enabled:true},owner:"user:starter",
  handoff:{recipient:null,offer_revision:null,can_accept:false}};
const offer={kind:"Handoff offered",recipient:"user:next",actor:"user:starter",received:first.received,revision:2};
const waiting={...controlled,revision:2,timeline:[opening,offer],
  handoff:{recipient:"user:next",offer_revision:2,can_accept:false}};

it("records acknowledgement and correction without claiming recovery or offering a private transfer",async()=>{
  const ack={kind:"Acknowledged",actor:"user:starter",revision:2,received:first.received,
    opened_revision:1,breach_revision:1};
  const correction={...ack,kind:"Correction recorded",revision:3,correction:"Fixed the mapping"};
  const seen={...controlled,revision:2,timeline:[opening,ack],
    incident:{...controlled.incident,acknowledged_revision:2}};
  const noted={...seen,revision:3,timeline:[opening,ack,correction],
    incident:{...seen.incident,correction_revision:3}};
  const checked={...noted,revision:4,timeline:[...noted.timeline,{...recovered,revision:4}],
    incident:{...noted.incident,recovered_revision:4}};
  const calls=await mount([controlled,seen,noted,checked]);
  await click("Acknowledge");
  expect(await screen.findByText("Acknowledged by user:starter · #2")).toBeVisible();
  expect(screen.queryByRole("button",{name:"Acknowledge"})).toBeNull();
  expect(screen.queryByRole("button",{name:"Hand off watch"})).toBeNull();
  await click("Add correction");
  expect(screen.getByRole("button",{name:"Save correction"})).toBeDisabled();
  change(screen.getByLabelText("Correction to breach #1"),{target:{value:" Fixed the mapping "}});
  await click("Save correction");
  expect(await screen.findByText("Correction by user:starter · #3")).toBeVisible();
  expect(screen.getByText("Incident #1 · Open")).toBeVisible();
  expect(screen.getByText("Only a fresh check can confirm recovery.")).toBeVisible();
  expect(calls.map(c=>c.action)).toEqual(["open","acknowledge","correct"]);
  expect(calls[1]).toMatchObject({incident_id:mark.id,revision:1});
  expect(calls[2]).toMatchObject({incident_id:mark.id,revision:2,correction:"Fixed the mapping"});
  await click("Check now");
  expect(await screen.findByText("Incident #1 · Recovered")).toBeVisible();
  expect(screen.queryByRole("button",{name:"Add correction"})).toBeNull();
});

it("keeps control with the owner through an explicit, cancellable offer",async()=>{
  const calls=await mount([controlled,waiting,{...controlled,revision:3}],true);
  await click("Hand off watch");
  change(screen.getByLabelText("Channel member’s sign-in ID"),{target:{value:"next"}});
  await click("Review handoff");
  expect(screen.getByText(/Offer control .*user:next/)).toBeVisible();
  expect(calls).toHaveLength(1);
  await click("Confirm offer");
  expect(await screen.findByText(/Handoff pending/)).toBeVisible();
  expect(screen.getByRole("button",{name:"Check now"})).toBeVisible();
  expect(calls[1]).toMatchObject({action:"offer_handoff",recipient:"user:next",confirmed:true,revision:1});
  await click("Cancel handoff");
  await screen.findByRole("button",{name:"Hand off watch"});
  expect(calls[2]).toMatchObject({action:"cancel_handoff",offer_revision:2,revision:2});
});

it("requires the named reader to confirm before exposing controls",async()=>{
  const reader={...waiting,mine:false,handoff:{...waiting.handoff,can_accept:true}};
  const calls=await mount([reader,{...controlled,revision:3,owner:"user:next"}],true);
  await click("Review handoff");
  expect(screen.getByText(/Future checks will use your current access/)).toBeVisible();
  expect(screen.queryByRole("button",{name:/Check now|Stop watch|Acknowledge|Add correction/})).toBeNull();
  expect(calls).toHaveLength(1);
  await click("Confirm takeover");
  expect(await screen.findByRole("button",{name:"Acknowledge"})).toBeVisible();
  expect(calls[1]).toMatchObject({action:"accept_handoff",offer_revision:2,revision:2,confirmed:true});
  expect(calls[1]).not.toHaveProperty("recipient");
});

it("removes the previous controller's actions on refresh",async()=>{
  await mount([waiting,{...controlled,mine:false,owner:"user:next",revision:3}],true);
  await screen.findByRole("button",{name:"Cancel handoff"});
  await click("Refresh");
  expect(await screen.findByText("Owner · user:next")).toBeVisible();
  expect(screen.queryByRole("button",{name:/Check now|Stop watch|Acknowledge|Add correction|handoff|Hand off/})).toBeNull();
});

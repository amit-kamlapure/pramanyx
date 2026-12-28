// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { change, fireEvent, render, screen, waitFor } from "@/lib/testing";
import { setActiveWorkspace } from "@/lib/workspace";
import { Discuss } from "./Discuss";

vi.mock("@/lib/profiles",()=>({useExperience:()=>({workspace:"shop"})}));
afterEach(()=>{setActiveWorkspace(null); vi.unstubAllGlobals();});

it("requires a reviewed preview, defaults to a private link and invalidates confirmation after edits",async()=>{
  setActiveWorkspace("shop");
  const requests: Record<string,unknown>[]=[];
  vi.stubGlobal("fetch", async(_url:string,init?:RequestInit)=>{
    if(init?.method!=="POST") return Response.json({audience:"shop-audience",channels:[{id:"ops",name:"Ops"}]});
    const body=JSON.parse(String(init.body));
    requests.push(body);
    const shared=body.mode==="link"?{link:"/coworker?view=channels"}:
      {snapshot:{at:"2026-12-20 UTC",figures:[],scope:"",columns:["amount"],rows:[[42]],warnings:["Incomplete result. Some requested data could not be included."]}};
    return Response.json(body.confirm ? {id:"posted"} :
      {digest:body.mode+"-digest",preview:{text:body.note,channel:"Ops",shared}});
  });
  render(<Discuss connection="orders" answer="a" agent="analyst" />);
  const click = (name:string)=>fireEvent.click(screen.getByRole("button",{name}));
  click("Discuss with team");
  await screen.findByText("Choose a team channel");
  change(screen.getByLabelText("Share to channel"),{target:{value:"ops"}});
  fireEvent.change(screen.getByLabelText("Team note"),{target:{value:"Review daily trends"}});
  expect(requests).toHaveLength(0);
  click("Review post");
  expect(await screen.findByRole("link",{name:/Private access required/})).toBeVisible();
  expect(screen.queryByRole("note")).toBeNull();
  expect(requests).toHaveLength(1);
  expect(requests[0]).toMatchObject({mode:"link",destination:"ops",answer:"a",audience:"shop-audience"});
  click("Edit");
  fireEvent.click(screen.getByRole("radio",{name:/reviewed figures/}));
  click("Review post");
  expect(await screen.findByRole("cell",{name:"42"})).toBeVisible();
  const limits = screen.getByRole("note",{name:"Result limitations"});
  expect(limits).toHaveTextContent("Incomplete result");
  expect(limits).toHaveFocus();
  expect(limits.compareDocumentPosition(screen.getByRole("cell",{name:"42"})) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(requests.every(body=>!body.confirm)).toBe(true);
  click("Share to #Ops");
  await waitFor(()=>expect(requests[2]).toMatchObject({mode:"snapshot",confirm:"snapshot-digest"}));
  expect(await screen.findByRole("link",{name:"Open discussion"})).toBeVisible();
});

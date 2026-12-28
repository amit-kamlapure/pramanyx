// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@/lib/testing";
import { setActiveWorkspace } from "@/lib/workspace";
import { Find } from "./Find";

vi.mock("@/lib/profiles",()=>({useExperience:()=>({workspace:"shop"})}));
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks();});

it("recovers from an offline interval and removes private results on access loss", async()=>{
  setActiveWorkspace("shop");
  const jump=vi.fn();
  const read=vi.fn()
    .mockRejectedValueOnce(new TypeError("Offline"))
    .mockResolvedValueOnce(Response.json({items:[{id:"reply",channel:"private",title:"Dispatch",
      text:"Revised estimate",at:"2026-01-01T12:00:00Z",sender:"user:ana",pos:"cursor"}]}))
    .mockResolvedValueOnce(Response.json({detail:"Forbidden"},{status:403}));
  vi.stubGlobal("fetch",read);
  render(<Find title="Catch up" workspace="shop" conn="orders" jump={jump} back={()=>{}} toggleList={null}/>);
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(JSON.parse(read.mock.calls[0][1].body).show).toBe("Unread");
  expect(read.mock.calls[0][1].headers["X-Pramanyx-Workspace"]).toBe("shop");
  await act(async()=>{window.dispatchEvent(new Event("online"));});
  await waitFor(()=>expect(screen.getByText("Revised estimate")).toBeVisible(),{timeout:3500});
  fireEvent.click(screen.getByRole("button",{name:"Open message"}));
  expect(jump).toHaveBeenCalledWith("private","reply");
  fireEvent.click(screen.getByRole("button",{name:"Refresh messages"}));
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.queryByText("Revised estimate")).toBeNull();
  expect(read).toHaveBeenCalledTimes(3);
});

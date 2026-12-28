// @vitest-environment jsdom
/**
 * A query saved in the SQL Editor is found in ⌘K by its name, and opens in the SQL Editor (audit R9, 2026-12-09: the new
 * user saved "AUDIT UI 12-08 monthly revenue" and could not find it again by its exact name).
 */
import { screen, waitFor } from "@testing-library/react";
import { templates } from "@/lib/profiles";
import { render } from "@/lib/testingProfile";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

vi.mock("@/lib/usePramanyxChat", () => ({
  usePramanyxChat: () => ({ messages: [], sendMessage: vi.fn(), status: "ready", error: null }),
}));
vi.mock("@/lib/schema-context", () => ({ useRichSchema: () => ({ schema: null }) }));
const opened = vi.hoisted(() => ({ openInApp: vi.fn() }));
vi.mock("@/lib/addressOnce", async importOriginal => ({ ...(await importOriginal<typeof import("@/lib/addressOnce")>()), ...opened }));

const { CommandPalette } = await import("@/components/CommandPalette");

const SAVED = [{ id: "sq_1", name: "Monthly revenue 2024", connection_id: "8233e4fd", updated_at: "2026-12-09T02:00:00Z" }];

it("finds a saved query by its name and opens it in the SQL Editor", async () => {
  Element.prototype.scrollIntoView = vi.fn();
  const fetch = vi.fn(async (url: RequestInfo | URL) =>
    new Response(JSON.stringify(String(url).includes("/saved-queries") ? SAVED : []), { status: 200 }));
  vi.stubGlobal("fetch", fetch);
  render(<CommandPalette open onClose={vi.fn()} selectedConn="8233e4fd" onNavigate={vi.fn()}
    onGoToChat={vi.fn()} onOpenRun={vi.fn()} />);
  const user = userEvent.setup();
  await waitFor(() => expect(fetch.mock.calls.some(c => String(c[0]).endsWith("/saved-queries?connection_id=8233e4fd"))).toBe(true));
  await user.type(screen.getByRole("textbox"), "monthly revenue 2024");
  const row = await screen.findByText("Monthly revenue 2024");
  expect(screen.getByText("Saved queries")).toBeInTheDocument();
  await user.click(row);
  expect(opened.openInApp).toHaveBeenCalledWith("/?tab=builder&conn=8233e4fd&query=sq_1");
});


it("opens an authorized analyst for a reader without Agent Ops", async () => {
  Element.prototype.scrollIntoView = vi.fn();
  const ask = vi.fn();
  const reader = {...templates[0], hidden:["agentic-ops"]};
  vi.stubGlobal("fetch",vi.fn(async (url:RequestInfo | URL) =>
    new Response(JSON.stringify(String(url).includes("/record/private-channels/") ?
      {channels:[{agent:{id:"look",name:"The Look Analyst",purpose:"Retail"}}]} : []))));
  render(<CommandPalette open onClose={vi.fn()} workspaceId="w1" selectedConn="8233e4fd" onNavigate={vi.fn()}
    onAskAgent={ask} onGoToChat={vi.fn()} onOpenRun={vi.fn()} />,reader);
  const user = userEvent.setup();
  await user.type(screen.getByRole("textbox"),"The Look Analyst");
  expect(screen.queryByText("Agent Ops")).toBeNull();
  await user.click(await screen.findByRole("button",{name:/Ask The Look Analyst/}));
  expect(ask).toHaveBeenCalledWith("look","8233e4fd");
});

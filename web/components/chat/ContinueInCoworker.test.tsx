// @vitest-environment jsdom
// "Continue in coworker" on every answer (audit R10, 2026-12-09): the conversation carried to the coworker, by the nine
// dots' own way in, and drawn only while a coworker is running.
import { render } from "@/components/renderChatForTest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

type Door = { available: boolean; url?: string | null };
const door = vi.hoisted(() => ({ answer: { available: false } as Door, asked: 0 }));
vi.mock("@/lib/api", () => ({
  fetchCoworkerDoor: () => { door.asked += 1; return Promise.resolve(door.answer); },
  mintCoworkerDelegation: () => Promise.resolve("person-token"),
  startMyCoworker: () => Promise.resolve({ available: false }),
}));

import { coworkerHref } from "@/components/shell/AppSwitcher";

async function fresh() {
  return import("@/components/chat/ContinueInCoworker");
}

describe("continue in coworker", () => {
  afterEach(cleanup);

  it("is not drawn while no coworker is running", async () => {
    door.answer = { available: false };
    const { ContinueInCoworker, ConversationOf } = await fresh();
    const asked = door.asked;
    const { container } = render(<ConversationOf.Provider value={{ sessionId: "s1", connectionId: "c1" }}><ContinueInCoworker /></ConversationOf.Provider>);
    await waitFor(() => expect(door.asked).toBe(asked + 1));
    expect(container.innerHTML).toBe("");
  });

  it("carries the conversation to the coworker's entry page, with the person and the way back", async () => {
    door.answer = { available: true, url: "http://127.0.0.1:3093/?token=abc" };
    const { ContinueInCoworker, ConversationOf } = await fresh();
    const went: string[] = [];
    vi.stubGlobal("location", { ...window.location, href: window.location.href, assign: (to: string | URL) => { went.push(String(to)); } });
    render(<ConversationOf.Provider value={{ sessionId: "76getd3fj8mzpxhkdmafn", connectionId: "8233e4fd" }}>
      <ContinueInCoworker /><ContinueInCoworker />
    </ConversationOf.Provider>);
    const buttons = await screen.findAllByRole("button", { name: "Continue in coworker" });
    expect(buttons).toHaveLength(2);
    fireEvent.click(buttons[0]);
    await waitFor(() => expect(went).toHaveLength(1));
    const to = new URL(went[0]);
    expect(to.origin + to.pathname).toBe("http://127.0.0.1:3093/pramanyx-enter");
    const carried = new URLSearchParams(to.hash.slice(1));
    expect(carried.get("chat")).toBe("76getd3fj8mzpxhkdmafn");
    expect(carried.get("conn")).toBe("8233e4fd");
    expect(carried.get("d")).toBe("person-token");
    expect(carried.get("t")).toBe("abc");
    vi.unstubAllGlobals();
  });

  it("is not drawn on a conversation not yet begun", async () => {
    door.answer = { available: true, url: "http://127.0.0.1:3093/" };
    const { ContinueInCoworker, ConversationOf } = await fresh();
    const { container } = render(<ConversationOf.Provider value={{}}><ContinueInCoworker /></ConversationOf.Provider>);
    await new Promise(r => setTimeout(r, 20));
    expect(container.innerHTML).toBe("");
  });

  it("the nine dots' address carries a conversation only when one is given", () => {
    expect(new URLSearchParams(new URL(coworkerHref("http://localhost:3090/", { chat: "s9" })).hash.slice(1)).get("chat")).toBe("s9");
    expect(coworkerHref("http://localhost:3090/", {})).toBe("http://localhost:3090/pramanyx-enter");
  });
});

// @vitest-environment jsdom
/**
 * A past run asked outside any conversation (a failed deep run opened from Agent runs) is drawn as a conversation of its
 * one turn, which no store holds. Until the 2026-12-10 audit the panel wrote its own new id as `?chat=`, and a reload
 * opened that id — an empty conversation. The address names the run instead (`?run=`), until a question is asked after
 * it; the page opens `?run=` again on load (`app/page.tsx`).
 */
import { act } from "@testing-library/react";
import { render } from "./renderChatForTest";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const shown: { messages: unknown[] } = { messages: [] };

const PAST = [
  { id: "u1", role: "user", metadata: { mode: "investigate" }, parts: [{ type: "text", text: "Our return rate in Jeans looks high." }] },
  { id: "a1", role: "assistant", parts: [
    { type: "text", text: "Stopped before it finished.", providerMetadata: { pramanyx: { channel: "headline" } } },
    { type: "data-done", data: {} },
  ] },
];
const FOLLOW = [
  { id: "u2", role: "user", metadata: { mode: "ask" }, parts: [{ type: "text", text: "And last year?" }] },
];

vi.mock("@/lib/usePramanyxChat", () => ({
  usePramanyxChat: () => ({
    messages: shown.messages,
    sendMessage: vi.fn(), setMessages: vi.fn(), regenerate: vi.fn(), stop: vi.fn(), status: "ready", error: undefined,
    clearError: vi.fn(),
  }),
}));

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getConnections: vi.fn(async () => []),
  getSystemFlags: vi.fn(async () => ({})),
  listUserAgents: vi.fn(async () => []),
  recordOverviewDrill: vi.fn(),
  cancelActiveDeepRun: vi.fn(),
}));

import { ChatPanel } from "./ChatPanel";
import { runInAddress } from "@/lib/pastRun";

beforeEach(() => {
  window.history.replaceState(null, "", "/?tab=chat&conn=thelook");
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ suggestions: [], starters: [] }), { status: 200 })));
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: false, media: q, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  }));
});
afterEach(() => vi.unstubAllGlobals());

const address = () => new URLSearchParams(window.location.search);

describe("a past run asked outside any conversation, opened and reloaded", () => {
  it("is named in the address as the run, never as a conversation no store holds", async () => {
    runInAddress("73eef705");
    shown.messages = PAST;
    render(<ChatPanel connectionId="thelook" initialMessages={PAST as never} address="main" />);
    await act(async () => {});
    expect(address().get("run")).toBe("73eef705");
    expect(address().has("chat")).toBe(false);
  });

  it("once a question is asked after it, the conversation is what the address names", async () => {
    runInAddress("73eef705");
    shown.messages = [...PAST, ...FOLLOW];
    render(<ChatPanel connectionId="thelook" initialMessages={PAST as never} address="main" />);
    await act(async () => {});
    expect(address().get("chat")).toBeTruthy();
    expect(address().has("run")).toBe(false);
  });

  it("a run that is closed leaves the address", () => {
    runInAddress("73eef705");
    runInAddress(null);
    expect(address().has("run")).toBe(false);
    expect(address().get("tab")).toBe("chat");
  });
});

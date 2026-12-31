// @vitest-environment jsdom
/**
 * A turn's "Completed in" is the run's own time (2026-12-10). A page that joined a run under way — a reload, a page that
 * reattached to the stream — started its own clock when it joined and stopped it when the replay ended, and said
 * "Completed in 177ms" over "Answered at the time limit (170 s of 120 s)". A stream the panel joined gets no clock of its
 * own; the run's time arrives with its answer (`took_ms`, measured by the server); a turn the panel sent is still timed.
 */
import { act, fireEvent, screen } from "@testing-library/react";
import { render } from "./renderChatForTest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const chat: { messages: unknown[]; status: string } = { messages: [], status: "ready" };
const sent: string[] = [];

vi.mock("@/lib/usePramanyxChat", () => ({
  usePramanyxChat: () => ({
    messages: chat.messages,
    sendMessage: (m: { text: string }) => { sent.push(m.text); return Promise.resolve(); },
    setMessages: vi.fn(), regenerate: vi.fn(), stop: vi.fn(), status: chat.status, error: undefined, clearError: vi.fn(),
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

const Q = "How many order items were returned in November 2026?";
const user = { id: "u1", role: "user", metadata: { mode: "ask" }, parts: [{ type: "text", text: Q }] };
const answer = (done: boolean, metadata?: Record<string, unknown>) => ({
  id: "a1", role: "assistant", ...(metadata ? { metadata } : {}), parts: [
    { type: "data-converse_step", data: { index: 1, tool: "run_sql", ok: true, detail: "", result_chars: 30 } },
    { type: "text", text: "916 order items were returned in November 2026.", state: "done",
      providerMetadata: { pramanyx: { channel: "headline" } } },
    ...(done ? [{ type: "data-done", data: {} }] : []),
  ] });

const panel = () => <QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="thelook" harness beside /></QueryClientProvider>;

beforeEach(() => {
  chat.messages = [];
  chat.status = "ready";
  sent.length = 0;
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ suggestions: [], starters: [] }), { status: 200 })));
  Element.prototype.scrollTo = () => {};
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: false, media: q, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the time a turn took", () => {
  it("is not timed by a page that joined the run, and reads the run's own time when it comes", async () => {
    chat.status = "streaming";
    chat.messages = [user, answer(false)];
    const { rerender } = render(panel());
    await act(async () => {});
    chat.status = "ready";
    chat.messages = [user, answer(true)];
    rerender(panel());
    await act(async () => {});
    expect(screen.queryByText(/Completed in/)).not.toBeInTheDocument();     // never "Completed in 177ms"
    chat.messages = [user, answer(true, { took_ms: 174_764 })];
    rerender(panel());
    await act(async () => {});
    expect(screen.getByText(/Completed in 2m 55s/)).toBeInTheDocument();
  });

  it("is timed by the page for a turn it sent, until the run's own time says otherwise", async () => {
    let now = 1_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    const { rerender } = render(panel());
    await act(async () => {});
    const box = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: Q } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(sent).toEqual([Q]);
    chat.status = "streaming";
    chat.messages = [user, answer(false)];
    rerender(panel());
    await act(async () => {});
    now += 4_200;
    chat.status = "ready";
    chat.messages = [user, answer(true)];
    rerender(panel());
    await act(async () => {});
    expect(screen.getByText(/Completed in 4\.2s/)).toBeInTheDocument();
    chat.messages = [user, answer(true, { took_ms: 4_000 })];
    rerender(panel());
    await act(async () => {});
    expect(screen.getByText(/Completed in 4\.0s/)).toBeInTheDocument();   // the server's measure of the run wins
    chat.messages = [user, answer(true, { took_ms: 119_902 })];
    rerender(panel());
    await act(async () => {});
    expect(screen.getByText(/Completed in 2m 0s/)).toBeInTheDocument();
  });
});

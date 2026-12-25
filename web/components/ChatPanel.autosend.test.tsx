// @vitest-environment jsdom
/**
 * A question injected from outside — the Briefing's "Open in Ask", or any button that hands the chat a question —
 * is sent into the conversation on screen, and shown there.
 *
 * 2026-10-11: "Open in Ask" landed on an empty chat while its run went on. The panel minted a second session on
 * mount, so the auto-send — bound to the render that set its timer — wrote the question into the first session
 * (the server kept it, with the finished report) while the screen showed the second, empty one.
 */
import { act, render, screen } from "@testing-library/react";
import { StrictMode, useEffect, useReducer, useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Mount with a resolved profile. The default context withholds the chat
// entirely until the shell finishes loading permissions.
vi.mock("@/lib/profiles", async importOriginal => {
  const profiles = await importOriginal<typeof import("@/lib/profiles")>();
  const experience = {
    ready: true, scope: "test", profile: profiles.makeProfile(), allows: () => true, canAnalyze: true, canWrite: true,
  };
  return { ...profiles, useExperience: () => experience };
});

const sent: { session: string; text: string; mount: number }[] = [];
// React's dev double-run mounts the panel, unmounts it and mounts it again: a send made on a mount that was then torn down
// is a send whose stream is cut. Each mount of the chat is numbered; one torn down is noted.
const tornDown = new Set<number>();
let mounts = 0;
let chatStatus = "ready";
const stores = new Map<string, unknown[]>();
const rendered = new Set<string>();     // every session the panel has drawn

vi.mock("@/lib/usePramanyxChat", () => ({
  // The real hook builds one Chat per session id, and that Chat's sendMessage writes into ITS conversation —
  // so a send bound to an earlier session lands where the screen no longer looks. This double keeps that binding.
  usePramanyxChat: ({ sessionId }: { sessionId: string }) => {
    const [, bump] = useReducer((n: number) => n + 1, 0);
    const mount = useRef(0);
    useEffect(() => { const m = ++mounts; mount.current = m; return () => { tornDown.add(m); }; }, []);
    rendered.add(sessionId);
    return {
      messages: stores.get(sessionId) ?? [],
      sendMessage: (m: { text: string }) => {
        sent.push({ session: sessionId, text: m.text, mount: mount.current });
        stores.set(sessionId, [...(stores.get(sessionId) ?? []),
          { id: `u${sent.length}`, role: "user", parts: [{ type: "text", text: m.text }] }]);
        bump();
        return Promise.resolve();
      },
      setMessages: (next: unknown[] | ((prev: unknown[]) => unknown[])) => {
        stores.set(sessionId, typeof next === "function" ? next(stores.get(sessionId) ?? []) : next);
        bump();
      },
      regenerate: vi.fn(), stop: vi.fn(), status: chatStatus, error: undefined, clearError: vi.fn(),
    };
  },
}));

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getConnections: vi.fn(async () => []),
  getSystemFlags: vi.fn(async () => ({})),
  listUserAgents: vi.fn(async () => []),
  recordOverviewDrill: vi.fn(),
  cancelInvestigation: vi.fn(async () => undefined),
  cancelActiveDeepRun: vi.fn(),
}));

import { queueAsk, resetAskPanel, useQueuedAsk } from "@/lib/askPanel";

import { ChatPanel } from "./ChatPanel";

// the Briefing hands over its claim as the question (its own prefix aside)
const QUESTION = "Web Session Conversion Rate has fallen from 100% to 31% (-69%) over the period.";

beforeEach(() => {
  chatStatus = "ready";
  sent.length = 0;
  tornDown.clear();
  stores.clear();
  rendered.clear();
  vi.useFakeTimers();
  // never the live API: the panel's prewarm and starters read through fetch
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ suggestions: [], starters: [], items: [] }), { status: 200 })));
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const settle = () => act(async () => { await vi.advanceTimersByTimeAsync(300); });

describe("a question injected from outside", () => {
  it("is sent once, into the conversation on screen, and shown there", async () => {
    render(<ChatPanel connectionId="c1" initialQuestion={QUESTION} />);
    await settle();
    expect(sent.map(s => s.text)).toEqual([QUESTION]);
    expect(screen.getAllByText(QUESTION).length).toBeGreaterThan(0);
  });

  it("leaves the panel on the conversation it mounted with", async () => {
    render(<ChatPanel connectionId="c1" initialQuestion={QUESTION} />);
    await settle();
    expect(rendered.size).toBe(1);
    expect(sent[0].session).toBe([...rendered][0]);
  });

  it("goes to the new connection's conversation when the reader moves before it is sent", async () => {
    const { rerender } = render(<ChatPanel connectionId="c1" initialQuestion={QUESTION} />);
    rerender(<ChatPanel connectionId="c2" initialQuestion={QUESTION} />);
    await settle();
    expect(sent.map(s => s.text)).toEqual([QUESTION]);
    expect(screen.getAllByText(QUESTION).length).toBeGreaterThan(0);
  });

  it("waits for its connection, and is then sent into the conversation on screen", async () => {
    const { rerender } = render(<ChatPanel connectionId="" initialQuestion={QUESTION} />);
    await settle();
    expect(sent).toEqual([]);                                    // nothing asked of no connection
    rerender(<ChatPanel connectionId="c1" initialQuestion={QUESTION} />);
    await settle();
    expect(sent.map(s => s.text)).toEqual([QUESTION]);
    expect(screen.getAllByText(QUESTION).length).toBeGreaterThan(0);
  });

  it("stays its conversation's until the reader moves to another connection, which starts a new one", async () => {
    const { rerender } = render(<ChatPanel connectionId="c1" initialQuestion={QUESTION} />);
    await settle();
    expect(screen.getAllByText(QUESTION).length).toBeGreaterThan(0);
    rerender(<ChatPanel connectionId="c2" initialQuestion={QUESTION} />);
    await settle();
    expect(screen.queryAllByText(QUESTION)).toEqual([]);         // a new connection, a new conversation
    expect(sent).toHaveLength(1);                                // and the question is not asked again
  });
});

// A chart's own prompt (and the command palette's "Ask in the Ask panel") queues its question for the conversation in front.
// 2026-12-10, through the UI: one chart question opened the hidden panel, and the conversation it mounted asked it TWICE —
// two runs, two turns kept, the second shown as "(resumed conversation)" and holding a second pending change. The effect that
// sends a queued question ran twice on mount (React's dev double-run) and sent from its stale copy the second time.
describe("a question queued from outside the panel", () => {
  beforeEach(() => { resetAskPanel(); });

  function Queued() {
    const q = useQueuedAsk();
    return <span data-testid="queued">{q ? q.text : ""}</span>;
  }

  it("is sent once by a conversation that mounts to take it, and leaves the queue", async () => {
    queueAsk("c1", "Make it a bar chart", "");
    render(<StrictMode><ChatPanel connectionId="c1" beside takesQueued /><Queued /></StrictMode>);
    await settle();
    expect(sent.map(s => s.text)).toEqual(["Make it a bar chart"]);
    expect(tornDown.has(sent[0].mount)).toBe(false);                    // sent on the mount that stays, so its answer is drawn
    expect(screen.getByTestId("queued")).toBeEmptyDOMElement();
  });

  it("waits for the conversation's earlier turns to be read back, so they land under it rather than wiping it", async () => {
    // 2026-12-10: the panel opened on an earlier conversation; the chart's question was sent at once, and that conversation's
    // turns, read back a beat later, replaced the screen — the question and its answer were gone from it.
    const releases: (() => void)[] = [];
    const EARLIER = [{ id: "u0", role: "user", parts: [{ type: "text", text: "An earlier question" }] }];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (String(url).includes("/chat-sessions/s1/messages")) {
        await new Promise<void>(r => { releases.push(r); });
        return new Response(JSON.stringify(EARLIER), { status: 200 });
      }
      return new Response(JSON.stringify({ suggestions: [], starters: [], items: [] }), { status: 200 });
    }));
    queueAsk("c1", "Make it a bar chart", "");
    render(<StrictMode><ChatPanel connectionId="c1" beside takesQueued restoreSessionId="s1" /></StrictMode>);
    await settle();
    expect(sent).toEqual([]);                                             // its earlier turns are not on screen yet
    releases.forEach(r => r());
    await settle();                                                       // the thread is read back and drawn…
    await settle();                                                       // …and then the question goes
    expect(sent.map(s => s.text)).toEqual(["Make it a bar chart"]);
    expect(sent[0].session).toBe("s1");
    expect(screen.getAllByText("An earlier question").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Make it a bar chart").length).toBeGreaterThan(0);
  });

  it("is not taken by a conversation that does not take questions", async () => {
    queueAsk("c1", "Make it a bar chart", "");
    render(<StrictMode><ChatPanel connectionId="c1" beside /><Queued /></StrictMode>);
    await settle();
    expect(sent).toEqual([]);
    expect(screen.getByTestId("queued")).toHaveTextContent("Make it a bar chart");
  });
});

it("keeps an active Ask turn local until the stream finishes", async () => {
  const report = vi.fn();
  chatStatus = "submitted";
  const panel = <ChatPanel connectionId="c1" beside onLocalWork={report} />;
  const view = render(panel);
  await settle();
  expect(report).toHaveBeenLastCalledWith(true);
  chatStatus = "streaming";
  view.rerender(<ChatPanel connectionId="c1" beside onLocalWork={report} />);
  expect(report).toHaveBeenLastCalledWith(true);
  chatStatus = "ready";
  view.rerender(<ChatPanel connectionId="c1" beside onLocalWork={report} />);
  expect(report).toHaveBeenLastCalledWith(false);
});

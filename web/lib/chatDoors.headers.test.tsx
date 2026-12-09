// @vitest-environment jsdom
/**
 * The person's clock and workspace reach the API from every web door (the 2026-12-08 audit, R4).
 *
 * Home Ask, the Ask panel and a Data Canvas all send a turn the same way: the conversation hook posts to the app's own
 * `/api/chat`, and that route posts to the API's `/ask`. The app stamps `X-Pramanyx-Clock` and `X-Pramanyx-Workspace`
 * on the first hop; the route dropped both on the second, so a question asked at these doors read "yesterday" and
 * "last month" in UTC and outside any workspace while every other door read the person's.
 *
 * This drives the whole path with nothing stubbed but the network: the real hook and transport, the real header
 * installers, the real route handler, and — after it — the reattach route. Only the API itself is a stub, and it
 * records what arrived. The API's base is a host NEITHER installer stamps, so a header seen there was carried by the
 * route and by nothing else.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it } from "vitest";

import { CLOCK_HEADER, browserClock, installClockHeader } from "@/lib/clock";
import { usePramanyxChat } from "@/lib/usePramanyxChat";
import { installWorkspaceHeader, setActiveWorkspace } from "@/lib/workspace";

const API = "http://api-upstream.test:9";

interface Arrived { url: string; headers: Headers; body: Record<string, unknown> | null }
const arrived: Arrived[] = [];

const ANSWER =
  'data: {"type":"headline","headline":"Orders by status"}\n\n'
  + 'data: {"type":"done"}\n\n';

beforeAll(() => {
  process.env.PRAMANYX_API_BASE = API;
  const network = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));
    if (url.startsWith(API)) {
      arrived.push({ url, headers, body: typeof init?.body === "string" ? JSON.parse(init.body) : null });
      if (url.includes("/ask/stream/")) return new Response(null, { status: 204 });
      return new Response(ANSWER, { headers: { "content-type": "text/event-stream" } });
    }
    const path = url.replace(/^https?:\/\/[^/]+/, "");
    if (path === "/api/chat") {
      const { POST } = await import("@/app/api/chat/route");
      return POST(new Request("http://localhost/api/chat", { method: "POST", headers, body: init?.body as string }));
    }
    const stream = /^\/api\/chat\/([^/]+)\/stream$/.exec(path);
    if (stream) {
      const { GET } = await import("@/app/api/chat/[id]/stream/route");
      return GET(new Request(`http://localhost${path}`, { headers }), { params: Promise.resolve({ id: stream[1] }) });
    }
    return new Response("{}", { status: 404 });
  };
  window.fetch = network as typeof fetch;
  globalThis.fetch = window.fetch;
  // as the app does on load (`lib/auth.ts`, `app/page.tsx`): each wraps the fetch under it
  installClockHeader("http://api-the-browser-knows.test");
  installWorkspaceHeader();
  globalThis.fetch = window.fetch;
  setActiveWorkspace("ws-berlin");
});

beforeEach(() => { arrived.length = 0; });

/** One question through a door's conversation; resolves with what reached the API's `/ask`. */
async function ask(door: { sessionId: string; body?: Record<string, unknown> }): Promise<Arrived> {
  const { result } = renderHook(() => usePramanyxChat({ connectionId: "8233e4fd", resume: false, ...door }));
  await act(async () => { await result.current.sendMessage({ text: "orders by status last month" }); });
  await waitFor(() => expect(arrived.some(a => a.url === `${API}/ask`)).toBe(true));
  return arrived.find(a => a.url === `${API}/ask`) as Arrived;
}

describe("a question's clock and workspace reach the API", () => {
  const doors: [string, { sessionId: string; body?: Record<string, unknown> }][] = [
    ["Home Ask", { sessionId: "home-1" }],
    ["the Ask panel", { sessionId: "panel-1", body: { surface: "catalog" } }],
    ["a Data Canvas", { sessionId: "canvas-1", body: { canvas_id: "cv_1" } }],
  ];
  it.each(doors)("from %s", async (_name, door) => {
    expect(browserClock()).not.toBe("");                                       // the test has a clock to lose
    const got = await ask(door);
    expect(got.headers.get(CLOCK_HEADER)).toBe(browserClock());
    expect(got.headers.get("X-Pramanyx-Workspace")).toBe("ws-berlin");
    expect(got.body?.question).toBe("orders by status last month");
    expect(got.body?.connection_id).toBe("8233e4fd");
    expect(got.body?.canvas_id ?? null).toBe(door.body?.canvas_id ?? null);
  });

  it("and on the reattach to a run in flight", async () => {
    renderHook(() => usePramanyxChat({ connectionId: "8233e4fd", sessionId: "resume-1" }));
    await waitFor(() => expect(arrived.some(a => a.url === `${API}/ask/stream/resume-1`)).toBe(true));
    const got = arrived.find(a => a.url === `${API}/ask/stream/resume-1`) as Arrived;
    expect(got.headers.get(CLOCK_HEADER)).toBe(browserClock());
    expect(got.headers.get("X-Pramanyx-Workspace")).toBe("ws-berlin");
  });

  it("carries nothing else of the browser's request to the API", async () => {
    const got = await ask({ sessionId: "home-2" });
    expect(got.headers.get("cookie")).toBeNull();
    expect(got.headers.get("authorization")).toBeNull();
  });
});

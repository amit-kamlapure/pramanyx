// @vitest-environment jsdom
/**
 * The rail's one amber count (audit R9, 2026-12-09): the one "Needs you" list's not-opened rows, read from
 * GET /needs-you/count — never a count of its own made from the alerts, the decisions or the sends (those are rows of the
 * list now). And the neutral count of runs in flight.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/record", () => ({ WAITING_CHANGED_EVENT: "pramanyx:waiting-changed" }));
vi.mock("@/lib/events", () => ({ subscribeKernelEvents: vi.fn(() => () => {}) }));

import { useNavCounts } from "./useNavCounts";

// The counts are kept for every tab in localStorage (`lib/acrossTabs.ts`): each test starts as a browser that has read none.
afterEach(() => { vi.clearAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

const server = (badge: number, runs: unknown[] = []) => vi.fn(async (url: string) => ({
  ok: true,
  json: async () => (String(url).includes("/needs-you/count") ? { badge, waiting: badge + 3, lanes: {} } : runs),
}));

describe("useNavCounts", () => {
  it("the badge is the one list's count, and nothing else is read for it", async () => {
    const fetch = server(47, [{ status: "running" }, { status: "done" }]);
    vi.stubGlobal("fetch", fetch);
    const { result } = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(result.current.needsYou).toBe(47));
    expect(result.current.runningRuns).toBe(1);
    const urls = fetch.mock.calls.map(c => String(c[0]));
    expect(urls.some(u => u.includes("/needs-you/count?workspace_id=w1"))).toBe(true);
    // the five reads that made the Monitors and Now badges are gone
    expect(urls.filter(u => /\/alerts|\/record\/|\/departures/.test(u))).toEqual([]);
  });

  // Audit R11 — "running" is one rule: the kernel's jobs on this workspace's connections, what Now lists.
  it("counts what is running now from the jobs on this workspace's connections", async () => {
    const fetch = vi.fn(async (url: string) => ({
      ok: true,
      json: async () => (String(url).includes("/needs-you/count") ? { badge: 0, waiting: 0, lanes: {} }
        : String(url).includes("/jobs?") ? [{ id: "a" }, { id: "b" }, { id: "c" }] : []),
    }));
    vi.stubGlobal("fetch", fetch);
    const { result } = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(result.current.runningNow).toBe(3));
    expect(fetch.mock.calls.map(c => String(c[0]))).toContain("http://localhost:8000/jobs?state=active&workspace_id=w1");
  });

  it("re-reads only what is running when a job starts or ends, never the whole Needs-you count", async () => {
    let jobs = [{ id: "a" }];
    const fetch = vi.fn(async (url: string) => ({
      ok: true,
      json: async () => (String(url).includes("/needs-you/count") ? { badge: 0, waiting: 0, lanes: {} }
        : String(url).includes("/jobs?") ? jobs : []),
    }));
    vi.stubGlobal("fetch", fetch);
    const { subscribeKernelEvents } = await import("@/lib/events");
    const { result } = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(result.current.runningNow).toBe(1));
    const calls = (subscribeKernelEvents as unknown as { mock: { calls: [() => void, { kinds: string[] }][] } }).mock.calls;
    const onJob = calls.find(c => c[1]?.kinds?.includes("job.state"))![0];
    const before = fetch.mock.calls.length;
    jobs = [];
    act(() => onJob());
    await waitFor(() => expect(result.current.runningNow).toBe(0), { timeout: 4000 });
    const read = fetch.mock.calls.slice(before).map(c => String(c[0]));
    expect(read).toEqual(["http://localhost:8000/jobs?state=active&workspace_id=w1"]);
  });

  it("takes the count from the one list read whole in this tab, so the list's head and the badge never disagree", async () => {
    vi.stubGlobal("fetch", server(37));
    const { result } = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(result.current.needsYou).toBe(37));
    const { NEEDS_COUNT_EVENT } = await import("@/lib/needsYou");
    act(() => { window.dispatchEvent(new CustomEvent(NEEDS_COUNT_EVENT, { detail: { badge: 39, workspaceId: "w1" } })); });
    expect(result.current.needsYou).toBe(39);
    // another workspace's list is not this rail's count
    act(() => { window.dispatchEvent(new CustomEvent(NEEDS_COUNT_EVENT, { detail: { badge: 5, workspaceId: "w2" } })); });
    expect(result.current.needsYou).toBe(39);
  });

  it("reads nothing until the workspace is known, then reads each count once, for it", async () => {
    const fetch = server(0);
    vi.stubGlobal("fetch", fetch);
    const { rerender } = renderHook(({ ws, ready }) => useNavCounts(ws, ready), {
      initialProps: { ws: undefined as string | undefined, ready: false } });
    await new Promise(r => setTimeout(r, 0));
    expect(fetch).not.toHaveBeenCalled();
    rerender({ ws: "w1", ready: true });
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
  });

  it("a second tab opened within the minute takes the first tab's reading rather than reading again (R8)", async () => {
    const fetch = server(5);
    vi.stubGlobal("fetch", fetch);
    const first = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(first.result.current.needsYou).toBe(5));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
    const second = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(second.result.current.needsYou).toBe(5));
    // ...but what is running now changes in seconds: each tab reads that one small list itself (audit R11)
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4));
    expect(String(fetch.mock.calls[3][0])).toContain("/jobs?state=active");
  });
});

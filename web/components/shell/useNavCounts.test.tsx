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
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  });

  it("a second tab opened within the minute takes the first tab's reading rather than reading again (R8)", async () => {
    const fetch = server(5);
    vi.stubGlobal("fetch", fetch);
    const first = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(first.result.current.needsYou).toBe(5));
    expect(fetch).toHaveBeenCalledTimes(2);
    const second = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(second.result.current.needsYou).toBe(5));
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});

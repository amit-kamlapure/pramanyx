// @vitest-environment jsdom
/**
 * The rail's amber alert badge counts what waits on a person: an alert not acknowledged — and, since TC-4, not closed
 * by a recovery. A recovery itself waits on nobody.
 */
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { MonitorAlert } from "@/lib/api";

const api = vi.hoisted(() => ({
  getAllAlerts: vi.fn(),
  getDepartureSummary: vi.fn(async () => ({ awaiting: 0 })),
  getDepartures: vi.fn(async () => []),
}));
vi.mock("@/lib/api", async importOriginal => ({ ...(await importOriginal<typeof import("@/lib/api")>()), ...api }));
vi.mock("@/lib/record", () => ({
  WAITING_CHANGED_EVENT: "pramanyx:waiting-changed",
  getSetAside: vi.fn(async () => ({ active: [] })),
  listDecisions: vi.fn(async () => []),
  listInquiries: vi.fn(async () => []),
}));
vi.mock("@/lib/events", () => ({ subscribeKernelEvents: vi.fn(() => () => {}) }));

import { useNavCounts } from "./useNavCounts";

const alert = (over: Partial<MonitorAlert>): MonitorAlert => ({
  id: "a", monitor_id: "m1", monitor_name: "Units", conn_id: "c1", metric_name: null, triggered_at: "2026-10-25T09:00:00Z",
  alert_on: "threshold_cross", severity: "warning", current_value: 5, previous_value: null, threshold: 10, message: "x",
  caveat: null, acknowledged: false, acknowledged_at: null, ...over,
});

// The counts are kept for every tab in localStorage (`lib/acrossTabs.ts`): each test starts as a browser that has read none.
afterEach(() => { vi.clearAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

describe("useNavCounts", () => {
  it("counts the open alerts — never a recovery, nor an alert one closed", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => [] })));
    api.getAllAlerts.mockResolvedValue([
      alert({ id: "open" }),
      alert({ id: "closed", closed_by: "r1", closed_at: "2026-10-25T10:00:00Z" }),
      alert({ id: "r1", alert_on: "recovered", severity: "info", closes: "closed" }),
      alert({ id: "seen", acknowledged: true }),
    ]);
    const { result } = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(api.getAllAlerts).toHaveBeenCalled());
    await waitFor(() => expect(result.current.unackedAlerts).toBe(1));
  });

  it("reads nothing until the workspace is known, then reads each count once, for it", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => [] })));
    api.getAllAlerts.mockResolvedValue([]);
    const { rerender } = renderHook(({ ws, ready }) => useNavCounts(ws, ready), {
      initialProps: { ws: undefined as string | undefined, ready: false } });
    await new Promise(r => setTimeout(r, 0));
    expect(api.getAllAlerts).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
    rerender({ ws: "w1", ready: true });
    await waitFor(() => expect(api.getAllAlerts).toHaveBeenCalledTimes(1));
    expect(api.getAllAlerts).toHaveBeenCalledWith(undefined, 100, "w1");
  });

  it("a second tab opened within the minute takes the first tab's reading rather than reading the seven again (R8)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => [] })));
    api.getAllAlerts.mockResolvedValue([alert({ id: "open" })]);
    const first = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(first.result.current.unackedAlerts).toBe(1));
    expect(api.getAllAlerts).toHaveBeenCalledTimes(1);
    const second = renderHook(() => useNavCounts("w1"));
    await waitFor(() => expect(second.result.current.unackedAlerts).toBe(1));
    expect(api.getAllAlerts).toHaveBeenCalledTimes(1);
  });
});

// @vitest-environment jsdom
/**
 * The trace list says a read that failed — it drew "Recording is on — the next question asked will appear here as a
 * trace" over a list it never read (2026-10-13). Every API call is stubbed: nothing reaches the live API.
 */
import { describe, expect, it, vi } from "vitest";

import { fireEvent, render, screen } from "@/lib/testing";

const api = vi.hoisted(() => ({
  getTraces: vi.fn(),
  getVerdicts: vi.fn(async () => []),
  getTrace: vi.fn(),
  getTraceLogs: vi.fn(),
  getTraceFeedback: vi.fn(),
}));
vi.mock("@/lib/api", async importOriginal => ({ ...(await importOriginal<Record<string, unknown>>()), ...api }));

const { TraceExplorerPanel, TraceView } = await import("@/components/TraceExplorerPanel");
const { ReasonRequired } = await import("@/lib/api");

describe("the trace list", () => {
  it("says a list it could not read, with a retry — never 'Recording is on'", async () => {
    api.getTraces.mockReset()
      .mockRejectedValueOnce(new Error("Reading the traces failed (503)"))
      .mockResolvedValue({ traces: [], total: 0, scanned_events: 0 });
    render(<TraceExplorerPanel />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Reading the traces failed (503)");
    expect(screen.queryByText(/Recording is on/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText(/Recording is on/)).toBeInTheDocument();
  });
});

describe("a run's details, when the organisation asks a reason to read them (R7b)", () => {
  it("asks 'Why are you reading this?' in place of the trace, and reads it with the reason given", async () => {
    api.getTrace.mockReset()
      .mockImplementation(async (_id: string, reason?: string) => {
        if (!reason) throw new ReasonRequired("Reading a run's payload needs a reason");
        return { measured: false };
      });
    render(<TraceView traceId="tr-1" />);
    const form = await screen.findByRole("form", { name: "Why are you reading this?" });
    expect(form).toHaveTextContent("recorded with your name on the governance feed");
    expect(screen.queryByText(/Failed to fetch trace/)).toBeNull();
    expect(screen.getByRole("button", { name: "Read it" })).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox", { name: "Your reason" }), { target: { value: "checking a wrong figure" } });
    fireEvent.click(screen.getByRole("button", { name: "Read it" }));
    expect(await screen.findByText(/Not recorded/)).toBeInTheDocument();      // the trace read, with the reason
    expect(api.getTrace).toHaveBeenLastCalledWith("tr-1", "checking a wrong figure");
  });
});

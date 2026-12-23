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

const { TraceExplorerPanel, TraceView, TraceChecks } = await import("@/components/TraceExplorerPanel");
const { ReasonRequired } = await import("@/lib/api");

describe("trace checks", () => {
  it("matches tools by span and distinguishes unknown usage from zero", () => {
    const events = [
      { seq: 1, kind: "tool_call", span_id: "a" },
      { seq: 2, kind: "tool_call", span_id: "b", name: "lookup" },
      { seq: 3, kind: "tool_call_result", span_id: "a", ok: false, error_class: "Timeout" },
      { seq: 4, kind: "llm_call", total_tokens: 0 },
      { seq: 5, kind: "llm_call", retries: 2, name: "retry" },
    ];
    render(<TraceChecks events={events} />);
    expect(screen.getAllByText("1 of 2")).toHaveLength(2);
    expect(screen.getAllByText("1 of 5")).toHaveLength(2);
    expect(screen.getByText(/#2 · lookup/)).toBeTruthy();
    expect(screen.queryByText(/#1 ·/)).toBeNull();
  });

  it("keeps missing evidence distinct from a clean run", () => {
    render(<TraceChecks events={[]} />);
    expect(screen.getAllByText("No records")).toHaveLength(4);
  });
});

describe("the trace list", () => {
  it("searches an earlier UTC window without dropping the query and clears both", async () => {
    api.getTraces.mockReset().mockResolvedValue({ traces: [], total: 0, scanned_events: 4000 });
    render(<TraceExplorerPanel />);
    const input = screen.getByRole("textbox", { name: "Search traces" });
    fireEvent.change(input, { target: { value: "returns" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByText(/No matches in this window/)).toBeInTheDocument();
    fireEvent.click(screen.getByText("More filters"));
    fireEvent.change(screen.getByLabelText("Before (UTC)"), { target: { value: "2026-12-19" } });
    await screen.findByText(/No matches in this window/);
    expect(api.getTraces).toHaveBeenLastCalledWith(expect.objectContaining({
      q: "returns", until: "2026-12-19T00:00:00+00:00", offset: 0,
    }));
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await screen.findByText(/No traces yet/);
    expect(input).toHaveValue("");
    expect(api.getTraces).toHaveBeenLastCalledWith({ limit: 25, offset: 0 });
  });

  it("says a list it could not read, with a retry — never 'Recording is on'", async () => {
    api.getTraces.mockReset()
      .mockRejectedValueOnce(new Error("Reading the traces failed (503)"))
      .mockResolvedValue({ traces: [], total: 0, scanned_events: 0 });
    render(<TraceExplorerPanel />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Reading the traces failed (503)");
    expect(screen.queryByText(/No traces yet/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText(/No traces yet/)).toBeInTheDocument();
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

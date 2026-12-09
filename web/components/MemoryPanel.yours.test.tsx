// @vitest-environment jsdom
/**
 * Memory ▸ Yours (2026-12-09) — a person sees what they told the platform and takes each back, and nothing is taken
 * back or erased by one click: Withdraw, Revoke and Forget everything each ask in the app's own dialog first.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { MyFeedback, RememberedReading } from "@/lib/api";

const getMyFeedback = vi.fn();
const withdrawMyVerdict = vi.fn();
const withdrawMyMemory = vi.fn();
const askForgetEverything = vi.fn();
const forgetEverything = vi.fn();
const listRememberedReadings = vi.fn();
const revokeRememberedReading = vi.fn();

vi.mock("@/lib/api", async importOriginal => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    getMyFeedback: (...a: unknown[]) => getMyFeedback(...a),
    withdrawMyVerdict: (...a: unknown[]) => withdrawMyVerdict(...a),
    withdrawMyMemory: (...a: unknown[]) => withdrawMyMemory(...a),
    askForgetEverything: (...a: unknown[]) => askForgetEverything(...a),
    forgetEverything: (...a: unknown[]) => forgetEverything(...a),
    listRememberedReadings: (...a: unknown[]) => listRememberedReadings(...a),
    revokeRememberedReading: (...a: unknown[]) => revokeRememberedReading(...a),
    listTrustedQueries: vi.fn().mockResolvedValue([]),
    getLearningSummary: vi.fn().mockResolvedValue(null),
    getConnections: vi.fn().mockResolvedValue([{ id: "c1", name: "theLook" }]),
  };
});

const { MemoryPanel } = await import("@/components/MemoryPanel");

// the fields the page reads; the answer's own id rides the wire and is not drawn
const verdict = (over: Partial<MyFeedback["corrections"][number]>) => ({
  id: 22, verdict: "reject" as const, note: "exclude Cancelled items from the denominator",
  headline: "The item return rate is 9.84%.", connection_id: "c1", corrected_sql: "",
  at: "2026-12-09T09:40:00+00:00", withdrawn_at: "", withdrawn_why: "", ...over,
}) as MyFeedback["corrections"][number];
const mine = (over: Partial<MyFeedback> = {}): MyFeedback => ({
  person: "amit", corrections: [verdict({})],
  accepted: [verdict({ id: 23, verdict: "accept", note: "helpful (chat)", headline: "Revenue was $1.2M." })],
  memories: [{ id: "m1", kind: "memory", subject: "I prefer figures in EUR", text: "I prefer figures in EUR", connection_id: "",
               at: "2026-12-01T00:00:00+00:00", use_count: 0, withdrawn_at: "", withdrawn_why: "", read_in: true }],
  readings: [], read_into_each_question: 20, ...over,
});
const reading: RememberedReading = {
  id: "r1", connection_id: "c1", subject: "total runs", resolved_reading: "per-match totals", resolution_source: "user",
  created_at: "2026-11-01T00:00:00+00:00", use_count: 3,
};

beforeEach(() => {
  vi.clearAllMocks();
  getMyFeedback.mockResolvedValue(mine());
  listRememberedReadings.mockResolvedValue([reading]);
  withdrawMyVerdict.mockResolvedValue(undefined);
  withdrawMyMemory.mockResolvedValue(undefined);
  revokeRememberedReading.mockResolvedValue(undefined);
});

describe("Memory ▸ Yours", () => {
  it("lists the person's corrections, 👍s and memories, each with Withdraw", async () => {
    render(<MemoryPanel />);
    const yours = await screen.findByTestId("memory-yours");
    expect(await within(yours).findByText("exclude Cancelled items from the denominator")).toBeTruthy();
    expect(within(yours).getByText("Revenue was $1.2M.")).toBeTruthy();
    expect(within(yours).getByText("I prefer figures in EUR")).toBeTruthy();
    expect(within(yours).getByText(/1 correction · 1 said right · 1 memory/)).toBeTruthy();
    expect(within(yours).getAllByRole("button", { name: "Withdraw" })).toHaveLength(3);
  });

  it("withdraws a correction only after the in-app confirm, by its id", async () => {
    render(<MemoryPanel />);
    fireEvent.click(await screen.findByTestId("yours-withdraw-v22"));
    expect(withdrawMyVerdict).not.toHaveBeenCalled();            // the click asks; it does not act
    const dialog = await screen.findByTestId("memory-confirm");
    expect(within(dialog).getByText("Withdraw this correction?")).toBeTruthy();
    expect(within(dialog).getByText(/kept in your history/)).toBeTruthy();
    getMyFeedback.mockResolvedValue(mine({ corrections: [verdict({ withdrawn_at: "2026-12-09T10:00:00+00:00" })] }));
    fireEvent.click(within(dialog).getByTestId("memory-confirm-go"));
    await waitFor(() => expect(withdrawMyVerdict).toHaveBeenCalledWith(22));
    // read again: the row has left the list, and the history says one is withdrawn
    await waitFor(() => expect(screen.queryByTestId("yours-withdraw-v22")).toBeNull());
    expect(await screen.findByText(/1 withdrawn — kept, and read by nothing/)).toBeTruthy();
  });

  it("cancelling the confirm withdraws nothing", async () => {
    render(<MemoryPanel />);
    fireEvent.click(await screen.findByTestId("yours-withdraw-rm1"));
    const dialog = await screen.findByTestId("memory-confirm");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByTestId("memory-confirm")).toBeNull());
    expect(withdrawMyMemory).not.toHaveBeenCalled();
  });

  it("revoking a shared reading asks first and says it is kept, not deleted", async () => {
    render(<MemoryPanel />);
    fireEvent.click(await screen.findByTestId("reading-revoke-r1"));
    expect(revokeRememberedReading).not.toHaveBeenCalled();
    const dialog = await screen.findByTestId("memory-confirm");
    expect(within(dialog).getByText(/kept in the history with today’s date — not deleted/)).toBeTruthy();
    fireEvent.click(within(dialog).getByTestId("memory-confirm-go"));
    await waitFor(() => expect(revokeRememberedReading).toHaveBeenCalledWith("r1"));
  });

  it("forget everything shows what would go and erases only with the confirmation the door gave", async () => {
    askForgetEverything.mockResolvedValue({ confirm: "123.abc", expires_in_s: 300,
      will_forget: { memories: 2, meanings: 1, other: 0 }, not_touched: "what the connection shares" });
    forgetEverything.mockResolvedValue({ forgot: {}, left: 0 });
    render(<MemoryPanel />);
    fireEvent.click(await screen.findByTestId("memory-forget-all"));
    const dialog = await screen.findByTestId("memory-confirm");
    expect(forgetEverything).not.toHaveBeenCalled();
    expect(within(dialog).getByText(/ERASES 2 memories and 1 meaning/)).toBeTruthy();
    fireEvent.click(within(dialog).getByTestId("memory-confirm-go"));
    await waitFor(() => expect(forgetEverything).toHaveBeenCalledWith("123.abc"));
  });

  it("while Hindsight keeps memories (audit R10b) it says so, and a withdraw says it erases", async () => {
    getMyFeedback.mockResolvedValue(mine({ memories_kept_by: "hindsight",
      memories: [{ ...mine().memories[0], id: "mem-0123456789abcdef" }] }));
    render(<MemoryPanel />);
    expect((await screen.findByTestId("yours-memories-kept-by")).textContent).toMatch(/Kept by Hindsight/);
    expect(screen.getByText(/kept by Hindsight$/)).toBeTruthy();
    fireEvent.click(screen.getByTestId("yours-withdraw-rmem-0123456789abcdef"));
    const dialog = await screen.findByTestId("memory-confirm");
    expect(within(dialog).getByText(/will be erased from Hindsight/)).toBeTruthy();
    expect(within(dialog).queryByText(/kept in your history/)).toBeNull();
    fireEvent.click(within(dialog).getByTestId("memory-confirm-go"));
    await waitFor(() => expect(withdrawMyMemory).toHaveBeenCalledWith("mem-0123456789abcdef"));
  });

  it("with the platform keeping memories nothing names Hindsight", async () => {
    render(<MemoryPanel />);
    await screen.findByText("I prefer figures in EUR");
    expect(screen.queryByTestId("yours-memories-kept-by")).toBeNull();
    expect(screen.queryByText(/Hindsight/)).toBeNull();
  });
});

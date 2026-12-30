// @vitest-environment jsdom
/**
 * One feedback control per answer, whatever is open. 2026-10-22: a finished quick answer drew
 * two thumbs pairs — the panel's under the answer and a second inside "Methodology & details"
 * — and both posted the same verdict for the same receipt. The panel is rendered whole over a
 * finished turn here, the details opened, and the pairs counted: the duplicate lived ACROSS
 * two components, so a test of either alone could not have seen it.
 */
import { act, fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { render } from "./renderChatForTest";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const MESSAGES = [
  { id: "u1", role: "user", metadata: { mode: "ask" },
    parts: [{ type: "text", text: "Do Event and Platform really join on these keys?" }] },
  { id: "a1", role: "assistant", parts: [
    { type: "text", text: "Yes. Event and Platform join cleanly on these keys.",
      providerMetadata: { pramanyx: { channel: "headline" } } },
    { type: "data-sql", data: { sql: "SELECT COUNT(*) AS att_rows FROM event_attendance" } },
    { type: "data-columns", data: { columns: ["att_rows"] } },
    { type: "data-rows", data: { rows: [[1642]] } },
    { type: "data-done", data: { has_receipt: true, inv_id: "inv-1" } },
  ] },
];

vi.mock("@/lib/usePramanyxChat", () => ({
  usePramanyxChat: () => ({
    messages: MESSAGES, sendMessage: vi.fn(async () => undefined), setMessages: vi.fn(),
    regenerate: vi.fn(), stop: vi.fn(), status: "ready", error: undefined, clearError: vi.fn(),
  }),
}));

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getReceiptSources: vi.fn(async () => ({
    connection_id: "c1", objects: [], definitions: ["Conversion"], metrics: [],
    documents: [{ id: "doc1", name: "Campaign brief" }],
  })),
  getConnections: vi.fn(async () => []),
  getSystemFlags: vi.fn(async () => ({})),
  listUserAgents: vi.fn(async () => []),
  recordOverviewDrill: vi.fn(),
  cancelActiveDeepRun: vi.fn(),
}));

import { ChatPanel } from "./ChatPanel";

beforeEach(() => {
  // never the live API: the panel's prewarm and starters read through fetch
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ suggestions: [], starters: [] }), { status: 200 })));
  // the result table's grid reads the viewport; jsdom has no matchMedia
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: false, media: q, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  }));
});
afterEach(() => vi.unstubAllGlobals());

const pairs = () => screen.queryAllByLabelText("Helpful").length;
const glyphs = (c: HTMLElement) => c.querySelectorAll('button[aria-label="Helpful"]').length;

describe("a finished quick answer", () => {
  it("opens the latest source with Tab and Enter from the composer and retains the draft", async () => {
    const user = userEvent.setup();
    render(<ChatPanel connectionId="c1" />);
    const box = await screen.findByLabelText("Your question");
    await user.type(box, "Unsent draft");
    await user.tab();
    const shortcut = screen.getByRole("button", { name: "Show source for latest answer" });
    expect(shortcut).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("region", { name: "Answer source" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(shortcut).toHaveFocus();
    expect(box).toHaveValue("Unsent draft");
  });

  it("asks for feedback once — and still once with its details open", async () => {
    const { container } = render(<ChatPanel connectionId="c1" />);
    await act(async () => {});
    expect(pairs()).toBe(1);
    expect(glyphs(container)).toBe(1);

    // the details are under the answer's source: its foot opens it, and "How it was answered" holds them (2026-11-20,
    // every layout since the one answer view, 2026-11-27)
    fireEvent.click(screen.getByTestId("answer-foot-source"));
    fireEvent.click(screen.getByTestId("source-how"));
    expect(screen.getAllByText("Validate").length).toBeGreaterThan(0);   // the query tools stay in the details
    expect(pairs()).toBe(1);
    expect(glyphs(container)).toBe(1);
  });
});

it("keeps a query, document and definition beside the same Coworker conversation", async () => {
  const parts: unknown[] = MESSAGES[1].parts;
  const before = parts.slice();
  try {
    parts.splice(-1, 0, { type: "data-receipt_id", data: { receipt_id: "proof" } });
    render(<ChatPanel connectionId="c1" coworkerSubmit beside />);
    const box = await screen.findByLabelText("Your question");
    fireEvent.change(box, {target: {value:"Keep this draft"}});
    fireEvent.click(screen.getByTestId("answer-foot-source"));
    const result = screen.getByRole("tab").textContent!;
    fireEvent.click(await screen.findByText("Campaign brief"));
    expect(screen.getByTitle("Campaign brief")).toHaveAttribute("src", "/documents/doc1?name=Campaign%20brief");
    fireEvent.click(screen.getByRole("tab", { name: result }));
    fireEvent.click(await screen.findByText("Conversion"));
    expect(screen.getByRole("tab", { name: "Conversion" })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("button", { name: "Hide the side panel" }));
    fireEvent.click(screen.getByRole("button", { name: /Show the side panel.*3 open/ }));
    expect(screen.getByRole("tab", { name: "Conversion" })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByTestId("answer-foot-source"));
    expect(screen.getAllByRole("tab")).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "Close Campaign brief" }));
    expect(screen.getAllByRole("tab")).toHaveLength(2);
    expect(box).toHaveValue("Keep this draft");
    fireEvent.click(screen.getByRole("button", { name: "Close every tab" }));
    expect(screen.queryByRole("tablist")).toBeNull();
  } finally {
    parts.splice(0, parts.length, ...before);
  }
});

// @vitest-environment jsdom
/**
 * Choosing a recent run in ⌘K OPENS it (the 2026-12-08 audit). It used to ask the run's question again — and choosing
 * one that was still running started a second deep run nobody asked for.
 */
import { screen, waitFor } from "@testing-library/react";
import { render } from "@/lib/testingProfile";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

vi.mock("@/lib/usePramanyxChat", () => ({
  usePramanyxChat: () => ({ messages: [], sendMessage: vi.fn(), status: "ready", error: null }),
}));
vi.mock("@/lib/schema-context", () => ({ useRichSchema: () => ({ schema: null }) }));

const { CommandPalette } = await import("@/components/CommandPalette");

const RUNS = [
  // a deep analysis still running — any kind but "chat"
  { id: "run-running", question: "Why did the return rate change last quarter?", started_at: "2026-12-09T03:00:00Z",
    status: "running", kind: "deep", connection_id: "8233e4fd", canvas_id: null },
  { id: "sess-1", question: "orders by status last month", started_at: "2026-12-09T02:00:00Z",
    status: "complete", kind: "chat", connection_id: "8233e4fd", canvas_id: "cv_1" },
];

function mount() {
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL) =>
    // the palette's one read of recent runs is the only address ending this way
    new Response(JSON.stringify(/\/invest[a-z]+$/.test(String(url)) ? RUNS : {}), { status: 200 })));
  const onGoToChat = vi.fn();
  const onOpenRun = vi.fn();
  render(<CommandPalette open onClose={vi.fn()} selectedConn="8233e4fd" onNavigate={vi.fn()}
    onGoToChat={onGoToChat} onOpenRun={onOpenRun} />);
  return { onGoToChat, onOpenRun };
}

it("a run still running opens; its question is not asked again", async () => {
  const { onGoToChat, onOpenRun } = mount();
  const user = userEvent.setup();
  const row = await waitFor(() => screen.getByText("Why did the return rate change last quarter?"));
  await user.click(row);
  expect(onOpenRun).toHaveBeenCalledWith("run-running", false, "8233e4fd", null);
  expect(onGoToChat).not.toHaveBeenCalled();
});

it("a past conversation opens as itself, with the connection and canvas it was asked in", async () => {
  const { onGoToChat, onOpenRun } = mount();
  const user = userEvent.setup();
  const row = await waitFor(() => screen.getByText("orders by status last month"));
  await user.click(row);
  expect(onOpenRun).toHaveBeenCalledWith("sess-1", true, "8233e4fd", "cv_1");
  expect(onGoToChat).not.toHaveBeenCalled();
});

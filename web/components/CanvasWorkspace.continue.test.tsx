// @vitest-environment jsdom

/**
 * A past run, in an open Data Canvas, opens in the canvas's own conversation (2026-11-30, `lib/pastRun`): as the
 * conversation it was asked in, or — asked outside one — as its own messages, which a follow-up continues. It used to
 * open in a panel of its own, with its own header, tabs and an old composer with a depth picker (the user: "everything
 * so flaky").
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CanvasWorkspace } from "@/components/CanvasWorkspace";
import type { Canvas, Connection } from "@/lib/api";
import { render, screen, waitFor } from "@/lib/testing";

const past = vi.hoisted(() => ({ read: vi.fn() }));
vi.mock("@/lib/pastRun", () => ({ readPastRun: past.read }));

const api = vi.hoisted(() => ({
  getCanvasHistory: vi.fn(),
  getCanvasArtifacts: vi.fn(),
  getCanvasDocuments: vi.fn(),
}));

vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  getCanvasHistory: api.getCanvasHistory,
  getCanvasArtifacts: api.getCanvasArtifacts,
  getCanvasDocuments: api.getCanvasDocuments,
  listDocuments: vi.fn().mockResolvedValue([]),
  deleteCanvasArtifact: vi.fn().mockResolvedValue(undefined),
  updateCanvas: vi.fn(),
}));
// The chat shows what it was seeded with; the past run is only its composer's hand-off.
const mounts = vi.hoisted(() => ({ n: 0 }));
vi.mock("@/components/ChatPanel", async () => {
  const { useState } = await import("react");
  return {
    ChatPanel: ({ initialQuestion, initialMode, restoreSessionId, initialMessages }: { initialQuestion?: string;
      initialMode?: string; restoreSessionId?: string | null; initialMessages?: { id: string }[] | null }) => {
      // counted once per instance: a remount is a new instance, a re-render is not
      useState(() => { mounts.n += 1; return 0; });
      return <div data-testid="chat" data-question={initialQuestion ?? ""} data-mode={initialMode ?? ""}
        data-session={restoreSessionId ?? ""} data-messages={(initialMessages ?? []).map(m => m.id).join(",")} />;
    },
  };
});
vi.mock("@/components/ConfigurePanel", () => ({ ConfigurePanel: () => null }));
vi.mock("@/components/LifecyclePanel", () => ({ LifecyclePanel: () => null }));

const CANVAS: Canvas = {
  id: "cv1", name: "Returns", description: "", is_legacy: false, created_at: "", updated_at: "",
  scopes: [{ connection_id: "thelook", schema_name: "thelook", tables: ["thelook.order_items"] }],
};
const CONNECTIONS = [{ id: "thelook", name: "theLook", conn_type: "bigquery" }] as unknown as Connection[];

beforeEach(() => {
  past.read.mockReset();
  api.getCanvasHistory.mockReset().mockResolvedValue([]);
  api.getCanvasArtifacts.mockReset().mockResolvedValue([]);
  api.getCanvasDocuments.mockReset().mockResolvedValue([]);
});

describe("a past run opens in the canvas's conversation", () => {
  it("asked in a conversation, it opens as that conversation", async () => {
    past.read.mockResolvedValue({ session: "s1", messages: [] });
    render(<CanvasWorkspace canvas={CANVAS} connections={CONNECTIONS} onClose={vi.fn()} onCanvasUpdate={vi.fn()}
      initialOpenInvId="inv1" />);
    await waitFor(() => expect(screen.getByTestId("chat")).toHaveAttribute("data-session", "s1"));
    expect(past.read).toHaveBeenCalledWith("inv1");
    expect(screen.queryByTestId("past-run")).toBeNull();            // no panel of its own
  });

  it("asked outside any, it opens as its own messages, which a follow-up continues", async () => {
    past.read.mockResolvedValue({ session: "", messages: [{ id: "u1" }, { id: "a1" }] });
    render(<CanvasWorkspace canvas={CANVAS} connections={CONNECTIONS} onClose={vi.fn()} onCanvasUpdate={vi.fn()}
      initialOpenInvId="inv2" />);
    await waitFor(() => expect(screen.getByTestId("chat")).toHaveAttribute("data-messages", "u1,a1"));
    expect(screen.getByTestId("chat")).toHaveAttribute("data-session", "");
  });
});

describe("opening a canvas", () => {
  it("keeps the chat it mounted with, so a reloaded conversation is not dropped; another canvas starts a fresh one", () => {
    mounts.n = 0;
    const { rerender } = render(<CanvasWorkspace canvas={CANVAS} connections={CONNECTIONS} onClose={vi.fn()} onCanvasUpdate={vi.fn()} />);
    expect(mounts.n).toBe(1);
    rerender(<CanvasWorkspace canvas={{ ...CANVAS, id: "cv2" }} connections={CONNECTIONS} onClose={vi.fn()} onCanvasUpdate={vi.fn()} />);
    expect(mounts.n).toBe(2);
  });
});

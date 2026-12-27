// @vitest-environment jsdom
/**
 * One record for both places (2026-11-20, the user: "One record for all"): the platform files each coworker turn in its
 * conversation store under `coworker:<session>`, so a conversation held in the coworker app is listed here beside the
 * app's own, and says where it was held.
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ThreadsRail } from "@/components/ThreadsRail";
import { inTheCoworker } from "@/lib/askPanel";

afterEach(() => vi.unstubAllGlobals());

describe("conversations held in the coworker", () => {
  it("are known by their id", () => {
    expect(inTheCoworker("coworker:session-77aa11bb")).toBe(true);
    expect(inTheCoworker("siao31vmhenb1eca3amgc")).toBe(false);
  });

  it("are listed beside the app's own, saying they were held in the coworker", async () => {
    const rows = [
      { session_id: "coworker:session-77aa11bb", title: "How many orders were delivered?", turns: 1, last_at: new Date().toISOString() },
      { session_id: "siao31vmhenb1eca3amgc", title: "Give the line a neon glow", turns: 2, last_at: new Date().toISOString() },
    ];
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(rows), { status: 200 })));
    render(<ThreadsRail connectionId="sheets" activeSessionId={null} onSelect={vi.fn()} onNew={vi.fn()} />);
    await act(async () => {});
    expect(screen.getByText("How many orders were delivered?")).toBeInTheDocument();
    expect(screen.getAllByTestId("thread-coworker")).toHaveLength(1);
  });
});

it("groups Coworker titles by local day and keeps filtering and sharing controls", async () => {
  const now = new Date();
  const when = (offset: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate() - offset, 12).toISOString();
  const rows = ["Orders", "Refunds", "Returns"].map((title, i) => ({
    title, session_id: "session-" + i, turns: 2, last_at: when(i), shared: i === 1,
  }));
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(rows)));
  const select = vi.fn();
  render(<ThreadsRail connectionId="sales" activeSessionId={null} onSelect={select} onNew={vi.fn()} coworker />);
  expect(await screen.findByText("Today")).toBeVisible();
  expect(screen.getByText("Yesterday")).toBeVisible();
  expect(screen.getByText("Older")).toBeVisible();
  const shared = screen.getByRole("button", { name: "With others" });
  fireEvent.click(shared);
  expect(screen.queryByText("Orders")).toBeNull();
  expect(screen.getByText("Refunds")).toBeVisible();
  fireEvent.click(shared);
  const toggle = screen.getByRole("button", { name: "Search conversations" });
  fireEvent.click(toggle);
  const search = screen.getByRole("textbox", { name: "Filter conversations" });
  fireEvent.change(search, { target: { value: "returns" } });
  expect(screen.queryByText("Yesterday")).toBeNull();
  fireEvent.keyDown(search, { key: "Escape" });
  expect(toggle).toHaveFocus();
  fireEvent.click(screen.getByText("Orders"));
  expect(select).toHaveBeenCalledWith("session-0");
});

// @vitest-environment jsdom
/** Recent work on Home (audit R9): conversations, apps, Data Canvases, saved queries and spreadsheets, newest first. */
import { describe, expect, it, vi } from "vitest";
import { StrictMode } from "react";

import { RecentWork } from "@/components/home/RecentWork";
import { fireEvent, screen } from "@/lib/testing";
import { render } from "@/lib/testingProfile";

const item = (kind: string, name: string, updated_at: string) => ({
  kind, id: kind === "dashboard" ? "c1:me:returns" : "q1", name, line: "", connection_id: "c1", connection_name: "theLook", area: "", area_how: "", owner: "",
  updated_at, state: "", certification: null, href: kind === "dashboard" ? "/?tab=intelligence&layer=dashboards&conn=c1&dashboard=returns" : "/?tab=builder&conn=c1&query=q1", detail: {},
});

describe("Recent work", () => {
  it("starts one live request per kind and cancels them when the reader leaves", async () => {
    const signals: AbortSignal[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
      signals.push(options.signal!);
      return new Response(JSON.stringify({ items: [], total: 0 }));
    }));
    const { unmount } = render(<StrictMode><RecentWork workspaceId="w1" runs={[]} onOpenRun={vi.fn()} /></StrictMode>);
    await vi.waitFor(() => expect(signals).toHaveLength(4));
    expect(signals.every(s => !s.aborted)).toBe(true);
    unmount();
    expect(signals.every(s => s.aborted)).toBe(true);
  });

  it("omits a confirmed Home pin but keeps other visible work", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const kind = new URL(String(url), "http://x").searchParams.get("kind");
      const items = kind === "saved_query" ? [item("saved_query", "Weekly sales", "2026-12-09")]
        : kind === "dashboard" ? [item("dashboard", "Pinned returns", "2026-12-08")] : [];
      return new Response(JSON.stringify({ items, total: items.length }));
    }));
    render(<RecentWork workspaceId="w1" runs={[]} onOpenRun={vi.fn()} isPinned={row => row.id === "c1:me:returns"} />);
    expect(await screen.findByText("Weekly sales")).toBeVisible();
    expect(screen.queryByText("Pinned returns")).toBeNull();
  });

  it("folds only complete repeats on the same connection and canvas and keeps each run link", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ items: [], total: 0 }))));
    const same = { question: "Net sales", status: "complete", kind: "chat", connection_id: "c1" };
    render(<RecentWork workspaceId="w1" onOpenRun={vi.fn()} runs={[
      { ...same, id: "today" }, { ...same, id: "prior" },
      { ...same, id: "other", connection_id: "c2" }, { ...same, id: "in-canvas", canvas_id: "canvas" },
    ]} />);
    const earlier = await screen.findByText("Earlier runs (1)");
    expect(earlier.closest("details")?.querySelector("a")).toHaveAttribute("href", "/?tab=chat&chat=prior");
    const group = earlier.closest("details")!;
    expect(group.open).toBe(false);
    // jsdom includes the links inside closed details in role queries.
    expect(screen.getAllByRole("link").filter(link => !link.closest("details"))).toHaveLength(3);
    fireEvent.click(earlier);
    expect(group.open).toBe(true);
    expect(screen.getAllByRole("link")).toHaveLength(4);
  });

  it("puts what was made and asked lately in one list, newest first, and says a kind it could not read", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const kind = new URL(String(url), "http://x").searchParams.get("kind");
      if (kind === "sheet") return new Response("{}", { status: 500 });
      const items = kind === "saved_query" ? [item("saved_query", "Monthly revenue", "2026-12-09T10:00:00Z")]
        : kind === "dashboard" ? [item("dashboard", "Returns app", "2026-12-08T10:00:00Z")] : [];
      return new Response(JSON.stringify({ items, total: items.length }));
    }));
    const onOpenRun = vi.fn();
    render(<RecentWork workspaceId="w1" onOpenRun={onOpenRun}
      runs={[{ id: "r1", question: "How many orders last month?", started_at: "2026-12-09T11:00:00Z", kind: "chat" }]} />);
    await screen.findByText("Monthly revenue");
    const names = [...document.querySelectorAll(".aug-discover-row .n")].map(n => n.textContent);
    expect(names).toEqual(["How many orders last month?", "Monthly revenue", "Returns app"]);
    expect(screen.getByText(/Not read: sheet\./)).toBeInTheDocument();
  });
});

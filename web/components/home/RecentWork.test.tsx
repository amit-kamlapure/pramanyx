// @vitest-environment jsdom
/** Recent work on Home (audit R9): conversations, apps, Data Canvases, saved queries and spreadsheets, newest first. */
import { describe, expect, it, vi } from "vitest";

import { RecentWork } from "@/components/home/RecentWork";
import { render, screen } from "@/lib/testing";

const item = (kind: string, name: string, updated_at: string) => ({
  kind, id: `${kind}:${name}`, name, line: "", connection_id: "c1", connection_name: "theLook", area: "", area_how: "", owner: "",
  updated_at, state: "", certification: null, href: `/?tab=${kind}`, detail: {},
});

describe("Recent work", () => {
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

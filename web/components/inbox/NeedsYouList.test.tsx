// @vitest-environment jsdom
/** The one "Needs you" list, short, as Home and Now show it (audit R9): its count in the Inbox's words, the first rows not
 *  opened first, how many more wait in the Inbox — and the count handed to the rail's badge, so the two never disagree. */
import { describe, expect, it, vi } from "vitest";

import { NeedsYouList } from "@/components/inbox/NeedsYouList";
import { InspectorProvider } from "@/components/shell/Inspector";
import { NEEDS_COUNT_EVENT } from "@/lib/needsYou";
import { render, screen } from "@/lib/testing";

const r = (lane: string, id: string, read: boolean, waiting_ms: number) => ({
  source: lane === "look_after" ? "evidence_claims" : "decision_due", id, title: `Row ${id}`, connection_id: "c1",
  connection_name: "theLook", since: null, waiting_ms, resolve: { surface: "page", href: "?tab=evidence" }, lane, key: `${lane}:${id}`, read,
});
const lane = (id: string, rows: ReturnType<typeof r>[]) => ({ id, title: id, rows, count: rows.length, unread: rows.filter(x => !x.read).length, not_read: [] });
const VIEW = {
  person: "user:ana", said: [], badge: 3, waiting: 4,
  lanes: [lane("for_you", []), lane("decide", [r("decide", "d1", true, 9e9), r("decide", "d2", false, 1)]), lane("alerts", []),
    { ...lane("look_after", [r("look_after", "l1", false, 5), r("look_after", "l2", false, 7)]), not_read: ["health"] },
    { id: "review", title: "Knowledge review", count: 9, unread: 9, mine: 0, mine_unread: 0, unplaced: 0, read_at: null, not_read: [], areas: [] }],
};

describe("the one Needs you list, short", () => {
  it("does not start inbox work for a mount immediately left behind", async () => {
    const read = vi.fn(async () => new Response(JSON.stringify(VIEW)));
    vi.stubGlobal("fetch", read);
    vi.useFakeTimers();
    try {
      const { unmount } = render(<InspectorProvider pageKey="t"><NeedsYouList workspaceId="w1" /></InspectorProvider>);
      unmount();
      await vi.advanceTimersByTimeAsync(500);
      expect(read).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("says the one count, shows the unopened first, says how many more, and hands the count to the badge", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(VIEW))));
    const heard: number[] = [];
    window.addEventListener(NEEDS_COUNT_EVENT, e => heard.push((e as CustomEvent).detail.badge));
    render(<InspectorProvider pageKey="t"><NeedsYouList workspaceId="w1" limit={2} /></InspectorProvider>);
    expect(await screen.findByTestId("needs-you-list-count")).toHaveTextContent("3 not opened · 4 waiting");
    expect(screen.getAllByTestId("needs-row").map(x => x.textContent?.slice(0, 6))).toEqual(["Row l2", "Row l1"]);
    expect(screen.getByText("2 more in the Inbox")).toBeInTheDocument();
    expect(screen.getByText(/Not read: health\./)).toBeInTheDocument();
    expect(heard).toEqual([3]);
  });
});

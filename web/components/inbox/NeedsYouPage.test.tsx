// @vitest-environment jsdom
import { render } from "@/lib/testingProfile";
/**
 * The Inbox — Needs you (the Atlas plan's §7.8, decision 2; 2026-11-26): the lanes with what the person has not opened,
 * each lane's rows as Discover's rows, a row opened in a tab of the side panel and marked read, a review row settled
 * there by the door it names — Confirm, Mark it wrong, Write its Definition, Not now.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/RecommendationInbox", () => ({ RecommendationInbox: () => <div data-testid="recommendations-stub" /> }));
vi.mock("@/components/definitions/DefinitionView", () => ({
  DefinitionView: ({ term, newTerm }: { term: string; newTerm?: string }) => <div data-testid="definition-stub">{term || `new:${newTerm}`}</div>,
}));
vi.mock("@/components/ProposalCard", () => ({ ProposalCardById: ({ proposalId }: { proposalId: string }) => <div data-testid="proposal-stub">{proposalId}</div> }));

import { NeedsYouPage } from "@/components/inbox/NeedsYouPage";
import { InspectorHost, InspectorProvider } from "@/components/shell/Inspector";
import { PageChromeProvider } from "@/components/shell/PageChrome";
import { STAGED_CHANGE, type NeedsYou } from "@/lib/needsYou";
import { fireEvent, screen, waitFor, within } from "@/lib/testing";

const VIEW: NeedsYou = {
  person: "user:ana", badge: 4, waiting: 6, said: [],
  lanes: [
    { id: "for_you", title: "For you", count: 0, unread: 0, not_read: [], rows: [] },
    { id: "decide", title: "To decide", count: 2, unread: 1, not_read: [], rows: [
      { source: STAGED_CHANGE, id: "p1", title: "send_report: the weekly report", connection_id: "c1", connection_name: "theLook",
        since: "2026-11-25T10:00:00Z", waiting_ms: 3_600_000 * 5, resolve: {}, lane: "decide", key: `${STAGED_CHANGE}:p1`, read: false },
      { source: "paused_run", id: "inv1", title: "Why did revenue fall?", connection_id: "c1", connection_name: "theLook",
        since: null, waiting_ms: null, resolve: {}, lane: "decide", key: "paused_run:inv1", read: true },
    ] },
    { id: "alerts", title: "Alerts", count: 1, unread: 1, not_read: [], rows: [
      { source: "monitor_alert", id: "a1", title: "Revenue watch: dropped 12%", connection_id: "c1", connection_name: "theLook",
        since: null, waiting_ms: 60_000, severity: "critical", resolve: { monitor_id: "m1" }, lane: "alerts", key: "monitor_alert:a1", read: false },
    ] },
    { id: "look_after", title: "To look after", count: 1, unread: 1, not_read: ["health"], rows: [
      { source: "evidence_claims", id: "c1:abc", title: "80 claims no one has reviewed", connection_id: "c1", connection_name: "theLook",
        since: null, waiting_ms: null, count: 80, page: "evidence", kind_words: "Claims to review", line: "Evidence keeps them",
        resolve: { surface: "page", tab: "evidence", href: "?tab=evidence&conn=c1" }, lane: "look_after",
        key: "evidence_claims:c1:abc", read: false },
    ] },
    { id: "review", title: "Knowledge review", count: 3, unread: 3, mine: 2, mine_unread: 1, unplaced: 1, read_at: null, not_read: [],
      areas: [
        { id: "marketing", name: "Marketing", icon: "", count: 1, unread: 1, mine: false },
        { id: "orders_sales", name: "Orders & sales", icon: "cart", count: 2, unread: 1, mine: true },
      ] },
  ],
};

const REVIEW = {
  area: "orders_sales", within: [], total: 2, set_aside: 1, read_at: null, said: [], by_source: {},
  items: [
    { id: "finding:clm1", source: "finding", kind: "candidate", title: "Repeat buyers spend more", detail: "Measured by a run.",
      area: "orders_sales", count: null, complaints: 0, at: "", connection_id: "c1", connection_name: "theLook",
      resolve: { href: "/?tab=record", action: "Confirm it, or mark it wrong" },
      actions: [{ do: "accept", label: "Confirm it", call: { method: "POST", path: "/record/claims/clm1/right", body: {} } },
                { do: "reject", label: "Mark it wrong", call: { method: "POST", path: "/record/claims/clm1/wrong", body: { why: "x" } } }] },
    { id: "new_definition:r1", source: "new_definition", kind: "candidate", title: "“Repeat buyer” — learned 3 times", detail: "",
      area: "orders_sales", count: 3, complaints: 0, at: "", connection_id: "c1", connection_name: "theLook",
      resolve: { href: "/?tab=semantic", action: "Write its Definition" },
      actions: [{ do: "edit", label: "Write its Definition", open: { new_definition: { connection: "c1", term: "Repeat buyer", area: "orders_sales" } } }] },
  ],
};

const ASK = { id: "ar1", thing: "canvas" as const, thing_id: "cv1", name: "Margins", asker: "dan", reason: "for the Q3 review",
  to: ["ana"], to_admins: false, status: "pending", why: "", asked_at: "2026-11-26T10:00:00Z", answered_at: null, answered_by: "" };
const FOR_YOU: NeedsYou["lanes"][0] = { id: "for_you", title: "For you", count: 2, unread: 2, not_read: [], rows: [
  { source: "access_request", id: "ar1", title: "dan asks to open the Data Canvas “Margins” — for the Q3 review", connection_id: "",
    connection_name: "", since: "2026-11-26T10:00:00Z", waiting_ms: null, resolve: {}, lane: "for_you", key: "access_request:ar1",
    read: false, ask: ASK },
  { source: "mention", id: "s1", title: "bo mentioned you on “Repeat buyer”", line: "@ana is this two orders?", connection_id: "c1",
    connection_name: "theLook", since: "2026-11-26T09:00:00Z", waiting_ms: null, resolve: {}, lane: "for_you", key: "mention:s1",
    read: false, open: { kind: "definition", connection_id: "c1", term: "Repeat buyer", area: "customers" } },
] };

function serve(view: NeedsYou = VIEW, review = REVIEW) {
  const calls: { url: string; method: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.includes("/needs-you/read")) return new Response(JSON.stringify({ marked: 1, read: 1 }));
    if (url.includes("/needs-you")) return new Response(JSON.stringify(view));
    if (url.includes("/access-requests/")) return new Response(JSON.stringify({ ...ASK, status: "executed" }));
    if (url.includes("/discover/atlas/review")) return new Response(JSON.stringify(review));
    if (url.includes("/record/set-aside")) return new Response(JSON.stringify({ item_kind: "review" }), { status: 201 });
    if (url.includes("/record/claims/")) return new Response(JSON.stringify({}), { status: 201 });
    return new Response(JSON.stringify({}));
  }));
  return calls;
}

function shell() {
  return render(
    <PageChromeProvider pageKey="p">
      <InspectorProvider pageKey="p"><NeedsYouPage workspaceId="default" /><InspectorHost /></InspectorProvider>
    </PageChromeProvider>,
  );
}

afterEach(() => { vi.unstubAllGlobals(); });

describe("the Inbox: what is addressed to you alone (Discover's C5 and P1)", () => {
  it("opens on For you when something is in it: an ask is shared from its own page, a mention opens its Definition", async () => {
    const calls = serve({ ...VIEW, lanes: [FOR_YOU, ...VIEW.lanes.slice(1)] as NeedsYou["lanes"] });
    shell();
    const rows = await screen.findAllByTestId("needs-row");
    expect(rows.map((r) => r.querySelector(".n")?.textContent)).toEqual([
      "dan asks to open the Data Canvas “Margins” — for the Q3 review", "bo mentioned you on “Repeat buyer”"]);
    expect(rows[1]).toHaveTextContent("@ana is this two orders? · Mention · theLook");
    fireEvent.click(rows[0].querySelector("a")!);
    const page = screen.getByTestId("needs-for-you-open");
    expect(page).toHaveTextContent("Why" + "for the Q3 review");
    fireEvent.click(within(page).getByTestId("access-share"));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/access-requests/ar1/answer")
      && JSON.stringify(c.body) === JSON.stringify({ accept: true, why: "" }))).toBe(true));
    fireEvent.click(screen.getAllByTestId("needs-row")[1].querySelector("a")!);
    expect(await screen.findByTestId("definition-stub")).toHaveTextContent("Repeat buyer");
    await waitFor(() => expect(calls.some((c) => c.url.includes("/needs-you/read") && JSON.stringify(c.body).includes("mention:s1"))).toBe(true));
  });
});

describe("the answer to your own ask", () => {
  it("opens the canvas that was shared, in its own workspace", async () => {
    const opened = vi.fn();
    vi.stubGlobal("history", { ...window.history, pushState: (_s: unknown, _t: string, url: string) => opened(url) });
    serve({ ...VIEW, lanes: [{ ...FOR_YOU, rows: [{ ...FOR_YOU.rows[0], source: "access_answer", key: "access_answer:ar1",
      title: "ana shared it with you to read — “Margins”", ask: { ...ASK, status: "executed" },
      open: { kind: "canvas", id: "cv1" } }] }, ...VIEW.lanes.slice(1)] as NeedsYou["lanes"] });
    shell();
    fireEvent.click((await screen.findAllByTestId("needs-row"))[0].querySelector("a")!);
    fireEvent.click(screen.getByTestId("access-open"));
    expect(opened).toHaveBeenCalledWith("/?tab=canvas-workspace&canvas=cv1");
  });
});

describe("the Inbox: what the platform's pages hold (R9 — the boxes moved here)", () => {
  it("lists a page's row with its kind and count, says a source not read, and opens the page that settles it", async () => {
    serve();
    shell();
    fireEvent.click(await screen.findByTestId("needs-lane-look_after"));
    const card = screen.getByTestId("needs-card-look_after");
    expect(card).toHaveTextContent("Not read: health.");
    const row = within(card).getByTestId("needs-row");
    expect(row).toHaveTextContent("80 claims no one has reviewed");
    expect(row).toHaveTextContent("Evidence keeps them · Claims to review · theLook");
    fireEvent.click(within(row).getByRole("link"));
    const opened = await screen.findByTestId("needs-open");
    expect(opened).toHaveTextContent("How many80");
    expect(within(opened).getByTestId("needs-open-page")).toHaveTextContent("Open where it is settled");
  });
});

describe("the Inbox: what waits on you", () => {
  it("lists its lanes with what you have not opened, and a lane's rows as Discover's rows, unread in bold", async () => {
    serve();
    shell();
    const lanes = await screen.findByRole("tablist", { name: "Lanes" });
    expect(within(lanes).getAllByRole("tab").map((t) => t.textContent)).toEqual(["For you", "To decide1", "Alerts1", "To look after1",
      "Recommendations", "Knowledge review1"]);
    // the one count, in the words Home and Now say it — its first number is the rail's badge (R9)
    expect(screen.getByTestId("needs-count")).toHaveTextContent("Needs you · 4 not opened · 6 waiting");
    expect(screen.getAllByTestId("needs-row").map((r) => r.textContent)).toEqual([
      "send_report: the weekly reportStaged change · theLook · waiting 5 h",
      "Why did revenue fall?Paused deep analysis · theLook",
    ]);
    expect(screen.getByTestId("needs-card-decide")).toHaveTextContent("2 waiting · 1 unread");
    fireEvent.click(screen.getByTestId("needs-lane-recommendations"));
    expect(screen.getByTestId("recommendations-stub")).toBeTruthy();       // the recommendations keep their own page, whole
  });

  it("opens a row in a tab of the side panel and marks it read for you", async () => {
    const calls = serve();
    shell();
    const [first] = await screen.findAllByTestId("needs-row");
    fireEvent.click(first.querySelector("a")!);
    expect(screen.getByRole("complementary", { name: "Inspector: send_report: the weekly report" })).toBeTruthy();
    expect(screen.getByTestId("proposal-stub")).toHaveTextContent("p1");    // the approval card, Accept and Reject on it
    await waitFor(() => expect(calls.some((c) => c.url.includes("/needs-you/read") && JSON.stringify(c.body) === JSON.stringify({ keys: [`${STAGED_CHANGE}:p1`], read: true }))).toBe(true));
    expect(within(screen.getByRole("tablist", { name: "Lanes" })).getByRole("tab", { name: /To decide/ })).toHaveTextContent("To decide2");
  });

  it("an alert opens with Acknowledge; a lane is marked read at once", async () => {
    const calls = serve();
    shell();
    fireEvent.click(await screen.findByTestId("needs-lane-alerts"));
    expect(screen.getByTestId("needs-row")).toHaveTextContent("critical");
    fireEvent.click(screen.getByRole("button", { name: "Mark all read" }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("/needs-you/read") && JSON.stringify(c.body).includes("monitor_alert:a1"))).toBe(true));
    fireEvent.click(screen.getByTestId("needs-row").querySelector("a")!);
    expect(screen.getByRole("button", { name: "Acknowledge" })).toBeTruthy();
  });

  it("opens all areas once per connection and record, and filters definitions without a second list", async () => {
    const [finding, definition] = REVIEW.items;
    const calls = serve(VIEW, { ...REVIEW, items: [finding, definition, definition,
      { ...definition, connection_id: "c2", connection_name: "Wholesale" }] });
    shell();
    fireEvent.click(await screen.findByTestId("needs-lane-review"));
    expect(await screen.findAllByTestId("needs-review-row")).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "Definitions" }));
    expect(screen.getAllByTestId("needs-review-row")).toHaveLength(2);
    expect(screen.queryByText(finding.title)).toBeNull();
    const reads = calls.filter(c => c.url.includes("/discover/atlas/review"));
    expect(reads).toHaveLength(1);
    expect(reads[0].url).not.toContain("area=");
  });

  it("opens approvals from a review link with the same card and read mark as To decide", async () => {
    const calls = serve();
    window.history.replaceState(null, "", "/?tab=inbox&lane=review&review=approvals");
    shell();
    const row = await screen.findByTestId("needs-row");
    fireEvent.click(within(row).getByRole("link"));
    expect(screen.getByTestId("proposal-stub")).toHaveTextContent("p1");
    await waitFor(() => expect(calls.find(c => c.url.includes("/needs-you/read"))?.body)
      .toEqual({ keys: [VIEW.lanes[1].rows[0].key], read: true }));
    window.history.replaceState(null, "", "/");
  });

  it("reviews an Area's rows: each opens 'For review' with the doors that settle it, and Not now", async () => {
    const calls = serve();
    shell();
    fireEvent.click(await screen.findByTestId("needs-lane-review"));
    expect(screen.getByTestId("needs-review-summary")).toHaveTextContent("2 in your areas (1 unread)");
    const areas = screen.getAllByTestId(/^needs-area-/).map((a) => a.textContent);
    expect(areas).toEqual(["Orders & sales2", "Marketing1"]);                 // yours first
    fireEvent.click(screen.getByTestId("needs-area-orders_sales"));
    const rows = await screen.findAllByTestId("needs-review-row");
    expect(screen.getByTestId("needs-review-rows")).toHaveTextContent("2 waiting · 1 set aside");
    fireEvent.click(rows[0].querySelector("a")!);
    const banner = screen.getByRole("region", { name: "For review" });
    expect(banner).toHaveTextContent("For review: To confirm");
    expect(within(banner).getAllByRole("button").map((b) => b.textContent)).toEqual(["Confirm it", "Mark it wrong", "Not now"]);
    fireEvent.click(within(banner).getByRole("button", { name: "Confirm it" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/record/claims/clm1/right"))).toBe(true));
    // the next: write its Definition — the Definition's own page opens as a tab of its own, its word filled in
    fireEvent.click(screen.getAllByTestId("needs-review-row")[1].querySelector("a")!);
    fireEvent.click(within(screen.getByRole("region", { name: "For review" })).getByRole("button", { name: "Write its Definition" }));
    expect(await screen.findByTestId("definition-stub")).toHaveTextContent("new:Repeat buyer");
    fireEvent.click(within(screen.getByRole("tablist", { name: "Open in the side panel" })).getByRole("tab", { name: /learned 3 times/ }));
    fireEvent.click(within(screen.getByRole("region", { name: "For review" })).getByRole("button", { name: "Not now" }));
    await waitFor(() => {
      const aside = calls.find((c) => c.url.includes("/record/set-aside"));
      expect(aside?.body).toMatchObject({ kind: "review", ref: "c1:new_definition:r1" });
    });
  });
});

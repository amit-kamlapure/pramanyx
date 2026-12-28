// @vitest-environment jsdom
/**
 * Review (Phase 3, 2026-11-17): the list leads; each row says what it is, how busy, its area and who it is for, and
 * opens the page it is decided on; an area narrows the list; a source not read is said; an empty list says nothing
 * waits.
 */
import { change, fireEvent, render, screen, waitFor } from "@/lib/testing";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Review } from "@/lib/review";

const readReview = vi.fn();
vi.mock("@/lib/review", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/review")>()),
  readReview: (...a: unknown[]) => readReview(...a),
}));

const { ReviewQueue } = await import("./ReviewQueue");

const REVIEW: Review = {
  connection_id: "c1", total: 3, unplaced: 1,
  by_kind: { gap: 1, candidate: 1, conflict: 1 },
  sources: { framing_miss: 1, definitions: 1, rival_meanings: 1 }, unread: ["import"],
  areas: [{ id: "finance", name: "Finance", owners: ["user:ana"], waiting: 2 },
          { id: "marketing", name: "Marketing", owners: [], waiting: 1 }],
  items: [
    { id: "framing_miss:a", source: "framing_miss", kind: "gap", title: "net sales by store", detail: "Framed on no definition.",
      area: "", count: 4, complaints: 0, at: "2026-11-16", owners: [],
      resolve: { href: "/?tab=semantic&semtab=definitions&conn=c1", action: "Add the words it used" } },
    { id: "definition_draft:b", source: "definition_draft", kind: "candidate", title: "“Big city”, a draft",
      detail: "Drafted by the coworker.", area: "finance", count: null, complaints: 0, at: "2026-11-17",
      owners: ["user:ana"], resolve: { href: "/definitions/Big%20city?conn=c1", action: "Publish it, or change it" } },
    { id: "divergence:c", source: "divergence", kind: "conflict", title: "Answered 2 ways: revenue last month",
      detail: "", area: "finance,marketing", count: 3, complaints: 0, at: "", owners: ["user:ana"],
      resolve: { href: null, action: "Settle it" } },
  ],
};

beforeEach(() => {
  readReview.mockReset();
  readReview.mockResolvedValue(REVIEW);
});

describe("Review", () => {
  it("leads with the list: what each row is, how busy, its area, who it is for, and where it is decided", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    render(<ReviewQueue connId="c1" />);
    expect(await screen.findByTestId("review-summary")).toHaveTextContent(/All \(3\).*1 gap.*1 to decide.*1 conflict/);
    expect(screen.getByText("1 without an area")).toBeVisible();
    const gap = screen.getByTestId("review-row-framing_miss");
    expect(gap).toHaveTextContent("Gap");
    expect(gap).toHaveTextContent("asked 4 times · No area · Connection curators");
    const draft = screen.getByTestId("review-row-definition_draft");
    expect(draft).toHaveTextContent("Finance · For user:ana");
    fireEvent.click(screen.getByRole("button", { name: "Publish it, or change it" }));
    expect(assign).toHaveBeenCalledWith("/definitions/Big%20city?conn=c1");
    expect(screen.getByTestId("review-row-divergence")).toHaveTextContent("Finance · Marketing");
    expect(screen.getByTestId("review-row-divergence")).toHaveTextContent("Settle it");
    expect(screen.getByTestId("review-unread")).toHaveTextContent("Not read: imports.");
    vi.unstubAllGlobals();
  });

  it("says when a list served from a kept reading was read, and says nothing when it was read just now (R8)", async () => {
    readReview.mockResolvedValue({ ...REVIEW, kept_said: "Read at 10:42:11 UTC, 40 s ago — kept for up to 120 s; a change made here reads it afresh." });
    const { unmount } = render(<ReviewQueue connId="c1" />);
    expect(await screen.findByTestId("review-kept")).toHaveTextContent("Read at 10:42:11 UTC, 40 s ago");
    unmount();
    readReview.mockResolvedValue({ ...REVIEW, kept_said: null });
    render(<ReviewQueue connId="c1" />);
    await screen.findByTestId("review-summary");
    expect(screen.queryByTestId("review-kept")).toBeNull();
  });

  it("combines kind and text filters, clears them and preserves the route to a decision", async () => {
    render(<ReviewQueue connId="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "1 conflict" }));
    expect(screen.queryByTestId("review-row-framing_miss")).toBeNull();
    const search = screen.getByLabelText("Search review");
    fireEvent.change(search, { target: { value: "MARKETING" } });
    expect(screen.getByRole("button", { name: "Settle it" })).toBeVisible();
    fireEvent.change(search, { target: { value: "city" } });
    fireEvent.click(screen.getByRole("button", { name: "Clear search and type" }));
    expect(search).toHaveValue("");
    expect(screen.getAllByTestId(/^review-row-/)).toHaveLength(3);
  });

  it("narrows to one area", async () => {
    render(<ReviewQueue connId="c1" />);
    const pick = await screen.findByLabelText("Area");
    change(pick, { target: { value: "finance" } });
    await waitFor(() => expect(readReview).toHaveBeenLastCalledWith("c1", "finance"));
  });

  it("says nothing waits", async () => {
    readReview.mockResolvedValue({ ...REVIEW, items: [], total: 0, unplaced: 0, unread: [],
                                    by_kind: { gap: 0, candidate: 0, conflict: 0 } });
    render(<ReviewQueue connId="c1" />);
    expect(await screen.findByText("Nothing waits on anyone for this connection's knowledge.")).toBeTruthy();
    expect(screen.getByTestId("review-summary")).toHaveTextContent("All (0)");
  });
});

describe("settling a question answered more than one way", () => {
  it("opens the form from the row, and the person's choice is kept as theirs", async () => {
    readReview.mockResolvedValue(REVIEW);
    const calls: { url: string; body?: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), body: init?.body as string | undefined });
      if (String(url).includes("/consistency/divergences")) {
        return new Response(JSON.stringify({ divergences: [{ question: "revenue last month", question_key: "c", run_count: 3,
          variants: [{ sql: "SELECT SUM(x) FROM o", key: "a", tables: ["o"], run_count: 2, first_seen: "2026-11-01", last_seen: "2026-11-10" },
                     { sql: "SELECT SUM(x) FROM o WHERE s <> 'c'", key: "b", tables: ["o"], run_count: 1, first_seen: "2026-11-12", last_seen: "2026-11-12" }] }] }));
      }
      return new Response(JSON.stringify({ pinned: {} }));
    }));
    render(<ReviewQueue connId="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Settle it" }));
    expect(await screen.findAllByTestId("settle-variant")).toHaveLength(2);
    fireEvent.click(screen.getAllByRole("button", { name: "This one is right" })[1]);
    await waitFor(() => expect(calls.some((c) => c.url.includes("/consistency/pin"))).toBe(true));
    const pin = JSON.parse(calls.find((c) => c.url.includes("/consistency/pin"))!.body!);
    expect(pin).toEqual({ connection_id: "c1", question: "revenue last month", sql: "SELECT SUM(x) FROM o WHERE s <> 'c'", tables: ["o"] });
    vi.unstubAllGlobals();
  });
});

describe("comparing the answers", () => {
  it("names each answer's columns, totals only a one-figure answer, and says when the columns differ", async () => {
    readReview.mockResolvedValue(REVIEW);
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (String(url).includes("/consistency/divergences")) {
        return new Response(JSON.stringify({ divergences: [{ question: "How many orders are in this dataset?", question_key: "c", run_count: 3,
          variants: [{ sql: "SELECT COUNT(*) AS total_orders FROM orders", key: "a", tables: ["orders"], run_count: 2, first_seen: "2026-08-26", last_seen: "2026-08-26" },
                     { sql: "SELECT COUNT(DISTINCT order_id) AS distinct_orders, COUNT(*) AS total_rows FROM orders", key: "b", tables: ["orders"], run_count: 1, first_seen: "2026-08-26", last_seen: "2026-08-26" }] }] }));
      }
      // theLook, 2026-11-17: both count 124,916 orders; the second's two columns summed to 249,832.
      return new Response(JSON.stringify({ impact: { results_differ: true, results: [
        { key: "a", row_count: 1, columns: ["total_orders"], numeric_total: 124916, error: null },
        { key: "b", row_count: 1, columns: ["distinct_orders", "total_rows"], numeric_total: 249832, error: null }] } }));
    }));
    render(<ReviewQueue connId="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Settle it" }));
    fireEvent.click(await screen.findByRole("button", { name: "Run each to compare" }));
    await waitFor(() => expect(screen.getByTestId("settle-differ")).toHaveTextContent("They return different columns"));
    const said = screen.getAllByTestId("settle-result").map((e) => e.textContent);
    expect(said).toEqual(["1 row, total_orders totalling 124,916", "1 row of distinct_orders, total_rows"]);
    vi.unstubAllGlobals();
  });
});

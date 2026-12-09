// @vitest-environment jsdom
/**
 * The Inbox, laid out to CLARITY: the recommendations a report keeps — in either shape it may keep them — read
 * into four figures, the reviews that came due with their answer on the row, where they stand as a funnel, and
 * the list. A read that failed says so. The deep analyses that recommended something are found by the store over every
 * deep analysis, in one read (R7b) — never the newest page of runs of any kind, filtered here.
 *
 * Every read goes through `fetch`, answered here — nothing reaches the live API from jsdom.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Theme } from "@radix-ui/themes";
import { beforeEach, describe, expect, it } from "vitest";

import { readRecs, RecommendationInbox } from "./RecommendationInbox";
import { RECOMMENDING_RUNS_PATH } from "@/lib/api";
import { InspectorHost, InspectorProvider } from "@/components/shell/Inspector";

/** The wire's own path for a deep analysis (its frozen internal name). */
const RUNS = "/investigations";
const SCHEDULED = "[Scheduled-run context — written by code, not inferred]\nThis is a scheduled daily run.\n\nWhat changed in theLook?";

let list: unknown;
let details: Record<string, unknown>;
let outcomes: Record<string, unknown[]>;
/** How many finished deep analyses the store read, beyond the ones listed. */
let readBeyond = 0;
const posted: { url: string; body: unknown }[] = [];
const reads: string[] = [];

globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  const p = new URL(url, "http://x").pathname;
  const json = (v: unknown, status = 200) => new Response(JSON.stringify(v), { status, headers: { "Content-Type": "application/json" } });
  if (init?.method === "POST") {
    const body = JSON.parse(String(init.body));
    posted.push({ url: p, body });
    const [, , id, , index] = p.split("/");
    return json({ id: `${id}_rec_${index}`, inv_id: id, rec_index: Number(index), rec_text: body.rec_text, status: body.status,
      metric_name: null, metric_before: null, metric_after: null, created_at: "", updated_at: "" });
  }
  reads.push(url);
  if (p === RECOMMENDING_RUNS_PATH) {
    if (list instanceof Error) return json({ detail: "down" }, 503);
    // the recommending runs' route: the finished deep analyses whose report recommends something, newest first
    const limit = Number(new URL(url, "http://x").searchParams.get("limit") || 100);
    const deep = (list as ReturnType<typeof run>[]).filter(r => r.kind !== "chat" && r.status === "complete");
    const found = deep.map(r => {
      const rep = ((details[r.id] as { report?: Record<string, unknown> } | undefined)?.report ?? {});
      return { ...r, recommendations: rep.recommendations ?? [], recommended_actions: rep.recommended_actions ?? [],
        outcomes: outcomes[r.id] ?? [] };
    }).filter(r => (r.recommendations as unknown[]).length || (r.recommended_actions as unknown[]).length);
    return json({ runs: found.slice(0, limit), with_recommendations: found.length, deep_analyses: deep.length + readBeyond, limit });
  }
  return json({ detail: "not served here" }, 404);
}) as typeof fetch;

const run = (id: string, over: Record<string, unknown> = {}) => ({
  id, question: "Why did revenue move?", headline: `Headline of ${id}`, status: "complete", kind: "investigation",
  started_at: "2026-10-10T09:00:00Z", completed_at: "2026-10-10T09:03:00Z", ...over,
});

/** The Inbox inside the app's inspector, as the shell mounts it. */
const mount = () => render(<Theme><InspectorProvider pageKey="inbox">
  <RecommendationInbox onOpenInvestigation={() => {}} workspaceId="default" /><InspectorHost />
</InspectorProvider></Theme>);

beforeEach(() => {
  posted.length = 0; reads.length = 0; readBeyond = 0;
  list = [run("a", { question: SCHEDULED, headline: "Revenue rose 11.9% on October 3", completed_at: "2026-10-11T09:03:00Z" }),
    run("b"), run("c"), run("chat1", { kind: "chat" })];
  details = {
    // the shape every stored report holds: objects under `recommendations`
    a: { report: { recommendations: [
      { action: "Monitor daily revenue for the next 7 days.", expected_impact: "N/A", owner: "Operations Team", timeline: "2026-10-18" },
      { action: "Audit the Search campaign logs.", expected_impact: "Isolate the lever.", owner: "Marketing Analytics", timeline: "Next 7 days" },
    ] } },
    // an older or hand-built report: plain strings under `recommended_actions`
    b: { report: { recommended_actions: ["Re-check the delivery promise."] } },
  };
  outcomes = { b: [{ id: "b_rec_0", inv_id: "b", rec_index: 0, rec_text: "Re-check the delivery promise.", status: "accepted",
    metric_name: null, metric_before: null, metric_after: null, created_at: "", updated_at: "",
    review_question: "Did the late deliveries fall below 8%?", review_asked_to: "ops@thelook" }] };
});

describe("the Inbox", () => {
  it("reads the recommendations a report keeps in either shape, into four figures", async () => {
    mount();
    const figures = await screen.findByTestId("inbox-figures");
    expect(within(figures).getByTestId("inbox-fig-open-value")).toHaveTextContent("3");
    expect(within(figures).getByTestId("inbox-fig-open")).toHaveTextContent("from 2 deep analyses");
    expect(within(figures).getByTestId("inbox-fig-open")).toHaveTextContent("all 2 that recommend");
    // one read, of the store — no read per analysis
    expect(reads.map(u => u.replace(/^https?:\/\/[^/]+/, ""))).toEqual([`${RECOMMENDING_RUNS_PATH}?limit=100&workspace_id=default`]);
    expect(within(figures).getByTestId("inbox-fig-progress-value")).toHaveTextContent("1");
    expect(within(figures).getByTestId("inbox-fig-verified-value")).toHaveTextContent("0");
    const rows = screen.getAllByTestId("inbox-rec");
    expect(rows.map(r => r.textContent)).toEqual([
      expect.stringContaining("Monitor daily revenue for the next 7 days."),
      expect.stringContaining("Audit the Search campaign logs."),
      expect.stringContaining("Re-check the delivery promise."),
    ]);
    // the analysis it came from is named by its headline — the scheduled run's plumbing never reaches the page
    expect(rows[0]).toHaveTextContent("Operations Team");
    expect(rows[0]).toHaveTextContent("Revenue rose 11.9% on October 3");     // its Evidence cell
    expect(screen.queryByText(/Scheduled-run context/)).toBeNull();
  });

  it("is the study's decision queue: its columns, a search and an owner filter (2026-11-10)", async () => {
    mount();
    await screen.findAllByTestId("inbox-rec");
    const heads = screen.getAllByRole("columnheader").map(h => h.textContent);
    expect(heads).toEqual(["Recommendation", "Expected impact", "Owner", "Status", "Due", "Evidence", "Read", ""]);
    fireEvent.change(screen.getByRole("textbox", { name: "Search recommendations" }), { target: { value: "search campaign" } });
    expect(screen.getAllByTestId("inbox-rec").map(r => r.textContent)).toEqual([expect.stringContaining("Audit the Search campaign logs.")]);
    expect(screen.getByTestId("inbox-list")).toHaveTextContent("1 shown");
    fireEvent.change(screen.getByRole("textbox", { name: "Search recommendations" }), { target: { value: "nothing like this" } });
    expect(screen.getByTestId("inbox-list")).toHaveTextContent("No recommendation matches.");
  });

  it("opens a recommendation in the inspector — what it says, the analysis behind it, its actions", async () => {
    mount();
    const first = (await screen.findAllByTestId("inbox-rec"))[0];
    fireEvent.click(within(first).getByTestId("inbox-rec-open"));
    const panel = await screen.findByRole("complementary");
    expect(panel).toHaveTextContent("Recommendation");
    expect(panel).toHaveTextContent("Monitor daily revenue for the next 7 days.");
    expect(panel).toHaveTextContent("Operations Team");
    expect(first).toHaveAttribute("data-picked", "true");
  });

  it("finds every deep analysis that recommended something, however many runs came after it (R7b)", async () => {
    // the newest 20 runs are conversations; the deep analyses that recommend are older — the store still finds them
    list = [...Array.from({ length: 20 }, (_, i) => run(`chat${i}`, { kind: "chat", started_at: `2026-10-2${i % 10}T09:00:00Z` })),
      ...Array.from({ length: 130 }, (_, i) => run(`d${i}`, { headline: `Analysis ${i}` }))];
    details = Object.fromEntries(Array.from({ length: 130 }, (_, i) => [`d${i}`, { report: { recommended_actions: [`Do thing ${i}.`] } }]));
    outcomes = {};
    readBeyond = 400;
    mount();
    const figures = await screen.findByTestId("inbox-figures");
    expect(within(figures).getByTestId("inbox-fig-open-value")).toHaveTextContent("100");
    expect(within(figures).getByTestId("inbox-read")).toHaveTextContent("newest 100 of 130 that recommend");
    expect(within(figures).getByTestId("inbox-read")).toHaveAttribute("title", "530 finished deep analyses were read; 130 recommended something");
  });

  it("says no deep analysis recommended anything, and how many it read — never a window", async () => {
    details = {};
    mount();
    expect(await screen.findByText("No deep analysis has recommended anything yet — 3 finished deep analyses read.")).toBeInTheDocument();
    expect(screen.queryByText(/newest 20/)).toBeNull();
  });

  it("says a failed read with a Retry, never the empty line", async () => {
    list = new Error("down");
    mount();
    expect(await screen.findByText(/Could not read the recommendations/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.queryByText(/No deep analysis has recommended/)).toBeNull();
  });

  it("puts a review that came due under \"Reviews that came due\", answered on its row", async () => {
    mount();
    const needs = await screen.findByTestId("inbox-needs");
    await within(needs).findByText(/Did the late deliveries fall below 8%\?/);
    expect(needs).toHaveAccessibleName("Reviews that came due");
    expect(screen.queryByLabelText("Needs you")).toBeNull();
    fireEvent.click(within(needs).getByRole("button", { name: "Verified" }));
    // answered, the section has nothing left and draws nothing
    await waitFor(() => expect(screen.queryByTestId("inbox-needs")).toBeNull());
    expect(posted).toEqual([{ url: `${RUNS}/b/recommendations/0/outcome`,
      body: { rec_text: "Re-check the delivery promise.", status: "verified" } }]);
    expect(screen.getByTestId("inbox-fig-verified-value")).toHaveTextContent("1");
    expect(screen.getByTestId("inbox-fig-open-value")).toHaveTextContent("2");
  });

  it("draws where they stand as a funnel: how many reached at least each stage", async () => {
    mount();
    const funnel = await screen.findByTestId("inbox-funnel");
    expect(funnel).toHaveTextContent(/Proposed\s*3/);
    expect(funnel).toHaveTextContent(/Accepted\s*1/);
    expect(funnel).toHaveTextContent(/Verified\s*0/);
  });
});

describe("readRecs", () => {
  it("reads objects and strings in the report's order, drops an empty one and an N/A impact", () => {
    expect(readRecs({ recommendations: [{ action: "Do A", expected_impact: "N/A", owner: "Ops", timeline: "2026-10-18" }, { action: "" }] }))
      .toEqual([{ action: "Do A", impact: "", owner: "Ops", timeline: "2026-10-18" }]);
    expect(readRecs({ recommended_actions: ["Do B"] })).toEqual([{ action: "Do B", impact: "", owner: "", timeline: "" }]);
    expect(readRecs(null)).toEqual([]);
  });
});

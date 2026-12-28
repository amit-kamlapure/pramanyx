// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { AUTH_EXPIRED_EVENT } from "@/lib/auth";
import type { DecisionDetail } from "@/lib/record";
import { act, fireEvent, render, screen, waitFor, within } from "@/lib/testing";
import { setActiveWorkspace } from "@/lib/workspace";
import { DecisionReview } from "./DecisionReview";

const decision = {
  id: "fixture48", connection_id: "shop", options: [], dissent: [], relied_on: [],
  version: 4, question: "Keep the offer?", recorded_at: "2026-05-10T12:00:00Z",
  outcome: "second", reopened_by: "reading", extra: { reopened: [{ outcome: "second" }] },
} as unknown as DecisionDetail;
const comparison = {
  owner: "user:fixture-owner", review_on: "2026-05-01", window: "2026-04-01 → 2026-04-30",
  baseline: 100, unit: "USD", metric: "Net receipts", review: "pending",
  versions: [
    { id: "first", version: 1, actual: 120, against: "inside", measured_on: "2026-05-10", receipt: null },
    { id: "second", version: 2, actual: 85, against: "below", measured_on: "2026-05-11", receipt: "test/48" },
  ],
};

const original = {
  ...decision, outcome: "first", reopened_by: "", extra: {},
  expectation: { statement: { unit: "USD" } },
  outcome_record: { id: "first", actual: 120, why: "Recorded reason", baseline: 100, extra: { measurement_scope: "scoped" } },
} as DecisionDetail;

function review(d: DecisionDetail) {
  render(<DecisionReview decision={d} source="Shop" band="110 to 130 USD" />);
  fireEvent.click(screen.getByRole("button", { name: "Review evidence" }));
}

afterEach(() => { vi.unstubAllGlobals(); setActiveWorkspace(""); });

async function show() {
  render(<DecisionReview decision={decision} source="Shop" band="110 to 130 USD" />);
  await screen.findByText("New outcome review for you");
  expect(document.body).not.toHaveTextContent("120 USD");
  fireEvent.click(screen.getByRole("button", { name: "Review evidence" }));
  return screen.findByRole("button", { name: "Open outcome review" });
}

it("compares immutable readings and records a private opening only on request", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ review: "pending" }))
    .mockResolvedValueOnce(Response.json(comparison))
    .mockResolvedValueOnce(Response.json({ ...comparison, review: "opened" }));
  vi.stubGlobal("fetch", fetch);
  const button = await show();
  const evidence = screen.getByRole("region", { name: "Decision evidence" });
  expect(evidence).toHaveTextContent("110 to 130 USD");
  expect(evidence).toHaveTextContent("Original baseline · 100 USD");
  expect(evidence).toHaveTextContent("2026-04-01 → 2026-04-30");
  expect(evidence).toHaveTextContent("Review due 2026-05-01");
  const rows = within(evidence).getAllByRole("listitem");
  expect(rows[0]).toHaveTextContent("120 USD · inside target");
  expect(rows[1]).toHaveTextContent("85 USD · below target");
  expect(within(rows[1]).getByRole("link")).toHaveAttribute("href", "/receipt/test%2F48");
  expect(fetch.mock.calls.map(([, opts]) => opts.method)).toEqual(["GET", "GET"]);
  expect(fetch.mock.calls[0][0]).toMatch(/outcome\?status_only=true$/);
  fireEvent.click(button);
  await screen.findByText(/Review opened/);
  expect(fetch).toHaveBeenLastCalledWith(expect.stringMatching(/fixture48\/outcome\/open$/),
    expect.objectContaining({ method: "POST", cache: "no-store" }));
  expect(button).not.toBeInTheDocument();
  fireEvent(window, new Event(AUTH_EXPIRED_EVENT));
  expect(document.body).not.toHaveTextContent(/120 USD|85 USD|fixture-owner/);
});

it("drops private values on a refused opening and recovers a lost response by reading again", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ review: "pending" }))
    .mockResolvedValueOnce(Response.json(comparison))
    .mockResolvedValueOnce(Response.json({ detail: "private text" }, { status: 403 }))
    .mockResolvedValueOnce(Response.json({ ...comparison, review: "opened" }))
    .mockResolvedValueOnce(Response.json({}, { status: 404 }));
  vi.stubGlobal("fetch", fetch);
  fireEvent.click(await show());
  await screen.findByRole("alert");
  expect(document.body).not.toHaveTextContent(/private text|85 USD|fixture-owner/);
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  await screen.findByText(/Review opened/);
  expect(fetch.mock.calls.filter(([, opts]) => opts.method === "POST")).toHaveLength(1);
  setActiveWorkspace("other48");
  await screen.findByRole("alert");
  expect(document.body).not.toHaveTextContent(/120 USD|85 USD|fixture-owner/);
});

it("shows only the original measurement authorized by a fresh decision read when comparison is private", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({}, { status: 404 }))
    .mockResolvedValueOnce(Response.json(original));
  vi.stubGlobal("fetch", fetch);
  review({ ...original, outcome_record: { ...original.outcome_record!, actual: 999, why: "Stale reason" } });
  await screen.findByText("Actual · 120 USD");
  expect(screen.getByText("Recorded reason")).toBeInTheDocument();
  expect(fetch).toHaveBeenLastCalledWith(expect.stringMatching(/record\/decisions\/fixture48$/),
    expect.objectContaining({ cache: "no-store", method: "GET" }));
  expect(document.body).not.toHaveTextContent(/999|Stale reason|Recheck outcome|Original baseline|Open outcome review/);
  fireEvent(window, new Event(AUTH_EXPIRED_EVENT));
  expect(document.body).not.toHaveTextContent(/120 USD|Recorded reason/);
});

it.each([
  ["denied", 403, {}],
  ["different decision", 200, { ...original, id: "other" }],
  ["different outcome", 200, { ...original, outcome: "other" }],
  ["corrected", 200, { ...original, extra: { reopened: [{ outcome: "first" }] } }],
] as const)("withholds stale original values when the fresh decision is %s", async (_, status, body) => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({}, { status: 404 }))
    .mockResolvedValueOnce(Response.json(body, { status }));
  vi.stubGlobal("fetch", fetch);
  review(original);
  await screen.findByRole("alert");
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(document.body).not.toHaveTextContent(/120 USD|Recorded reason/);
});

it("discards an authorized detail read that arrives after a workspace switch", async () => {
  let finish!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { finish = resolve; });
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({}, { status: 404 }))
    .mockReturnValueOnce(pending).mockResolvedValueOnce(Response.json({}, { status: 403 }));
  vi.stubGlobal("fetch", fetch);
  review(original);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  act(() => setActiveWorkspace("other48"));
  await screen.findByRole("alert");
  expect(fetch.mock.calls[1][1].signal.aborted).toBe(true);
  await act(async () => { finish(Response.json(original)); });
  expect(document.body).not.toHaveTextContent(/120 USD|Recorded reason/);
});

it.each([
  { ...original, extra: { reopened: [{ outcome: "first" }] } },
  { ...original, outcome_record: { ...original.outcome_record!, extra: { measurement_scope: "scoped", previous_outcome: "prior" } } },
])("never falls back to decision details for a refused correction %#", async d => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({}, { status: 404 }));
  vi.stubGlobal("fetch", fetch);
  review(d);
  await screen.findByRole("alert");
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(document.body).not.toHaveTextContent(/120 USD|Recorded reason/);
});

it("checks an original measurement only on request and links to the new revision", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({
    ...comparison, versions: comparison.versions.slice(0, 1), review: "history", can_recheck: true,
  })).mockResolvedValueOnce(Response.json({ changed: false, decision_id: original.id }))
    .mockResolvedValueOnce(Response.json({ changed: true, decision_id: "next/48" }));
  vi.stubGlobal("fetch", fetch);
  review(original);
  const button = await screen.findByRole("button", { name: "Recheck outcome" });
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(button);
  await screen.findByText("The source confirms the recorded total.");
  fireEvent.click(button);
  const link = await screen.findByRole("link", { name: "Review the updated decision" });
  expect(link.getAttribute("href")).toContain("id=next%2F48");
  expect(fetch.mock.calls[1][0]).toMatch(/fixture48\/outcome\/recheck$/);
  expect(fetch.mock.calls[1][1]).toEqual({ method: "POST", cache: "no-store" });
  expect(screen.queryByText("Recheck outcome")).toBeNull();
});

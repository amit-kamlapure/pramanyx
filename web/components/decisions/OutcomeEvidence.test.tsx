// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { AUTH_EXPIRED_EVENT } from "@/lib/auth";
import type { DecisionDetail } from "@/lib/record";
import { fireEvent, render, screen, within } from "@/lib/testing";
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

it("checks an original measurement only on request and links to the new revision", async () => {
  const first = { ...decision, outcome: "first", reopened_by: "", extra: {},
    outcome_record: { baseline: 100, extra: { measurement_scope: "scoped" } } } as DecisionDetail;
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({
    ...comparison, versions: comparison.versions.slice(0, 1), review: "history", can_recheck: true,
  })).mockResolvedValueOnce(Response.json({ changed: false, decision_id: first.id }))
    .mockResolvedValueOnce(Response.json({ changed: true, decision_id: "next/48" }));
  vi.stubGlobal("fetch", fetch);
  render(<DecisionReview decision={first} source="Shop" band="110 to 130 USD" />);
  fireEvent.click(screen.getByRole("button", { name: "Review evidence" }));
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

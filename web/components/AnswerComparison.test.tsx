import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AnswerComparison } from "./AnswerComparison";

// The comparison fixtures below model the receipt endpoints only.
vi.mock("@/lib/api",async importOriginal=>({...await importOriginal<typeof import("@/lib/api")>(),getConnections:async()=>[]}));

const a = { id: "abc", surface: "Ask", question: "Net sales", value: "90", time: "2026-11-01", unit: "USD" };
const b = { ...a, id: "xyz", surface: "Coworker", question: "Gross sales", value: "120" };
const reply = (data: unknown, status = 200) => ({ ok: status === 200, status, json: async () => data });
function result(reverse = false) {
  const [left, right] = reverse ? [b, a] : [a, b];
  return reply({ left, right, note: "Recorded results", changes: [{ field: "Formula", left: "SUM(net)", right: "SUM(gross)" }],
    rows: [{ group: [], left: left.value, right: right.value, delta: reverse ? "-30" : "30" }] });
}

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
});
afterEach(() => vi.unstubAllGlobals());

it("shows exact contributions and exposes the eight source combinations on demand", async () => {
  const inputs = ["net", "gross"].map(name => ({
    definition: "SUM(" + name + ")", filters: "paid", source: "sales", version: name + "-version",
  }));
  const runs = ["AAA", "AAB", "ABA", "ABB", "BAA", "BAB", "BBA", "BBB"].map(scenario => ({
    scenario, value: scenario.startsWith("A") ? "90" : "120",
  }));
  const fetch = vi.fn().mockResolvedValueOnce(reply({ items: [a, b] })).mockResolvedValueOnce(reply({ items: [b] }))
    .mockResolvedValueOnce(reply({ left: a, right: b, rows: [], changes: [], note: "Both saved answers reproduced.",
      attribution: { method: "Shapley", inputs, runs, effects: { definition: "30", filters: "0", data: "0" }, total: "30" },
      impact: { items: [{ id: "1", kind: "automation", name: "Sales briefing", edit: "?automation=1",
        links: ["Choose a dataset"], state_words: "On", next_run: "2026-12-01T09:00:00Z" }], not_read: ["monitors"] } }));
  vi.stubGlobal("fetch", fetch);
  render(<AnswerComparison />);
  fireEvent.click(screen.getByText("Compare"));
  fireEvent.click(await screen.findByText("Net sales"));
  fireEvent.click(await screen.findByText("Gross sales"));
  expect(await screen.findByText("Reconciled change")).toBeInTheDocument();
  expect(screen.getAllByText("+30")).toHaveLength(2);
  expect(screen.getByTitle("gross-version")).toBeInTheDocument();
  fireEvent.click(screen.getByText(/8 replays/));
  expect(screen.getByRole("table", { name: "Counterfactual replays" }).querySelectorAll("tbody tr")).toHaveLength(8);
  fireEvent.click(screen.getByText(/Related schedules and alerts.*Incomplete/));
  expect(screen.getByRole("link", { name: /Sales briefing/ })).toHaveAttribute("href", "/?automation=1");
  expect(screen.getByText(/Choose a dataset/)).toBeInTheDocument();
  expect(screen.getByText(/Unavailable · monitors/)).toBeInTheDocument();
});

it("starts from a receipt, swaps direction, and replaces A without losing B", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply({ items: [a] })).mockResolvedValueOnce(reply({ items: [a, b] }))
    .mockResolvedValueOnce(result()).mockResolvedValueOnce(result(true)).mockResolvedValueOnce(reply({ items: [a, b] }))
    .mockResolvedValueOnce(result(true));
  vi.stubGlobal("fetch", fetch);
  render(<AnswerComparison initialId="abc" />);
  fireEvent.click(screen.getByText("Explain the difference"));
  fireEvent.click(await screen.findByText("Gross sales"));
  expect(await screen.findByText("+30")).toBeInTheDocument();
  expect(screen.getByText("SUM(net)")).toBeInTheDocument();
  fireEvent.click(screen.getByText("Swap A and B"));
  expect(await screen.findByText("-30")).toBeInTheDocument();
  fireEvent.click(screen.getByText("Change A"));
  fireEvent.click((await screen.findByText("Gross sales")));
  expect(await screen.findByText("-30")).toBeInTheDocument();
  expect(fetch.mock.lastCall?.[0]).toContain("left=xyz&right=abc");
  fireEvent.click(screen.getByText("Close"));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("supports pagination, text search and recovery from an unavailable answer", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply({ items: [a], next: 40 })).mockResolvedValueOnce(reply({ items: [b] }))
    .mockResolvedValueOnce(reply({ items: [b] })).mockResolvedValueOnce(reply({}, 404)).mockResolvedValueOnce(result());
  vi.stubGlobal("fetch", fetch);
  render(<AnswerComparison />);
  fireEvent.click(screen.getByText("Compare"));
  fireEvent.click(await screen.findByText("Load more"));
  await screen.findByText("Gross sales");
  fireEvent.click(screen.getByText("Net sales"));
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Gross" } });
  fireEvent.click(await screen.findByText("Gross sales"));
  expect(await screen.findByRole("alert")).toHaveTextContent("unavailable");
  fireEvent.click(screen.getByText("Retry"));
  expect(await screen.findByText("+30")).toBeInTheDocument();
  expect(fetch.mock.calls[2][0]).toContain("q=Gross");
});

it("opens a schedule comparison with the older receipt first and handles access changes", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply({}, 404)).mockResolvedValueOnce(result());
  vi.stubGlobal("fetch", fetch);
  render(<AnswerComparison initialId={b.id} previousId={a.id} />);
  fireEvent.click(screen.getByRole("button", { name: "Compare previous" }));
  expect((await screen.findByRole("alert")).textContent).toContain("unavailable");
  expect(screen.queryByText("Gross sales")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("+30")).toBeTruthy();
  expect(fetch.mock.calls[0][0]).toContain("difference?left=abc&right=xyz");
});

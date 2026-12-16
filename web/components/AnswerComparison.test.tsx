import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AnswerComparison } from "./AnswerComparison";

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

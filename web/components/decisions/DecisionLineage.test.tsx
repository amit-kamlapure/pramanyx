// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act } from "@testing-library/react";
import { AUTH_EXPIRED_EVENT } from "@/lib/auth";
import { setActiveWorkspace } from "@/lib/workspace";
import { fireEvent, render, screen } from "@/lib/testing";
import type { DecisionDetail } from "@/lib/record";
import { DecisionReview } from "./DecisionReview";

const decision = {
  id: "test-21", version: 1, recorded_at: "2026-01-01T00:00:00Z", connection_id: "shop",
  options: [], dissent: [], extra: {}, relied_on: [], question: "Change prices?",
} as unknown as DecisionDetail;

const column = "column:shop.orders.total";
const edge = { source: column, target: "answer:42", relation: "reads", status: "inferred" };
const evidence = { root: "decision:test-21", edges: [edge,
  { source: "missing:input_version", target: "answer:42", relation: "input_version", status: "missing" },
  { source: "answer:42", target: "claim:1", status: "verified", relation: "warrant:run" },
] };
const audience = { edges: [edge, { source: "answer:42", target: "recipient:member@example.org",
  relation: "shared_answer", status: "verified" }], withheld: true, truncated: true };

afterEach(() => { vi.unstubAllGlobals(); setActiveWorkspace(""); });

function open() {
  render(<DecisionReview decision={decision} source="Shop" band="" />);
  fireEvent.click(screen.getByRole("button", { name: "Review evidence" }));
}

it("reads lineage on demand, saves it and checks recipients for the exact column", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(evidence))
    .mockResolvedValueOnce(Response.json({ ...evidence, saved: true }))
    .mockResolvedValueOnce(Response.json(audience));
  vi.stubGlobal("fetch", fetch);
  open();
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole("button", { name: "Trace source columns" }));
  expect(await screen.findByText("Inferred")).toBeInTheDocument();
  expect(screen.getByText("Missing")).toBeInTheDocument();
  expect(screen.getByText("Verified")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Save lineage" }));
  expect(await screen.findByText("Lineage saved without recipients")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "shop.orders.total" }));
  expect(await screen.findByText("member@example.org")).toBeInTheDocument();
  expect(screen.getByText(/Some recipients/)).toBeInTheDocument();
  expect(screen.getByText(/Partial trace/)).toBeInTheDocument();
  expect(fetch.mock.calls.map(([url, init]) => [new URL(url).pathname, init.method, init.cache])).toEqual([
    ["/record/decisions/test-21/lineage", "GET", "no-store"],
    ["/record/decisions/test-21/lineage", "POST", "no-store"],
    ["/record/decisions/test-21/lineage/recipients", "GET", "no-store"],
  ]);
  expect(new URL(fetch.mock.calls[2][0]).searchParams.get("column")).toBe(column);
});

it("clears previous names and does not render a refused response body", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(evidence))
    .mockResolvedValueOnce(Response.json(audience))
    .mockResolvedValueOnce(Response.json({ detail: "private text" }, { status: 403 })));
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Trace source columns" }));
  fireEvent.click(await screen.findByRole("button", { name: "shop.orders.total" }));
  await screen.findByText("member@example.org");
  fireEvent.click(screen.getByRole("button", { name: "Refresh lineage" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Lineage unavailable");
  expect(document.body).not.toHaveTextContent("member@example.org");
  expect(document.body).not.toHaveTextContent("private text");
});

it("distinguishes an exact mission reply from a confirmed transport and an inferred recipient", async () => {
  const edges = [
    { source: "answer:42", target: "recipient:reviewer", relation: "mission_answer", status: "verified" },
    { source: "answer:42", target: "delivery:team", relation: "team_answer", status: "verified" },
    { source: "investigation:42", target: "delivery:notify", relation: "confirmed_delivery", status: "verified" },
    { source: "answer:42", target: "recipient:reviewer", relation: "slack_direct", status: "inferred" },
  ];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(evidence))
    .mockResolvedValueOnce(Response.json({ edges, withheld: true, truncated: false })));
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Trace source columns" }));
  fireEvent.click(await screen.findByRole("button", { name: "shop.orders.total" }));
  expect(await screen.findByText("reviewer")).toBeInTheDocument();
  const links = screen.getByRole("list", { name: "Lineage links" });
  expect(links).toHaveTextContent("Shared in a mission");
  expect(links).toHaveTextContent("Team conversation");
  expect(links).toHaveTextContent("Notification trigger · Transport confirmed");
  expect(links).toHaveTextContent("Inferred · Answer · 42 → reviewer · Linked Slack direct message");
});

it("shows corrections and finding shares without presenting a trigger as a person", async () => {
  const edges = [
    { source: "answer:42", target: "finding:42", relation: "finding_reference", status: "inferred" },
    { source: "finding:42", target: "delivery:finding_share", relation: "confirmed_delivery", status: "verified" },
    { source: "investigation:43", target: "delivery:answer_correction", relation: "confirmed_delivery", status: "verified" },
    { source: "answer:43", target: "recipient:reviewer", relation: "correction_direct", status: "inferred" },
  ];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(evidence))
    .mockResolvedValueOnce(Response.json({ edges, withheld: true, truncated: false })));
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Trace source columns" }));
  fireEvent.click(await screen.findByRole("button", { name: "shop.orders.total" }));
  await screen.findByText("reviewer");
  const links = screen.getByRole("list", { name: "Lineage links" });
  expect(links).toHaveTextContent("Finding for answer · 42 → Shared finding · Transport confirmed");
  expect(links).toHaveTextContent("Slack answer correction · Transport confirmed");
  expect(links).toHaveTextContent("Linked Slack correction");
  expect(screen.getByText("reviewer").parentElement).toHaveTextContent("Inferred");
});

it("drops an in-flight recipient response on workspace change", async () => {
  let finish!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { finish = resolve; });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(evidence)).mockReturnValueOnce(pending));
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Trace source columns" }));
  fireEvent.click(await screen.findByRole("button", { name: "shop.orders.total" }));
  await act(async () => {
    setActiveWorkspace("new-workspace");
    finish(Response.json(audience));
  });
  expect(document.body).not.toHaveTextContent(/member@example.org|shop.orders.total/);
  expect(screen.getByRole("button", { name: "Trace source columns" })).toBeEnabled();
});

it("clears the audience when this tab loses its signed session", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(evidence))
    .mockResolvedValueOnce(Response.json(audience)));
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Trace source columns" }));
  fireEvent.click(await screen.findByRole("button", { name: "shop.orders.total" }));
  await screen.findByText("member@example.org");
  fireEvent(window, new Event(AUTH_EXPIRED_EVENT));
  expect(document.body).not.toHaveTextContent(/member@example.org|shop.orders.total/);
});

it("reports the strongest complete path and drops revoked names on the next lookup", async () => {
  const edges = [
    { ...edge, target: "transformation:42", status: "verified" },
    { source: "transformation:42", target: "answer:42", relation: "executed_sql", status: "verified" },
    { ...edge, target: "answer:43" },
    { source: "answer:42", target: "recipient:reader", relation: "investigation_delivery", status: "inferred" },
    { source: "answer:42", target: "recipient:reader", relation: "shared_answer", status: "verified" },
    { source: "answer:43", target: "recipient:peer", relation: "shared_answer", status: "verified" },
  ];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(evidence))
    .mockResolvedValueOnce(Response.json({ edges, withheld: false, truncated: false }))
    .mockResolvedValueOnce(Response.json({ edges: [edge], withheld: true, truncated: false })));
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Trace source columns" }));
  const total = await screen.findByRole("button", { name: "shop.orders.total" });
  fireEvent.click(total);
  expect((await screen.findByText("reader")).parentElement).toHaveTextContent("Verified path");
  expect(screen.getByText("peer").parentElement).toHaveTextContent("Inferred path");
  fireEvent.click(total);
  expect(await screen.findByText(/No eligible recipients/)).toBeInTheDocument();
  expect(screen.queryByText("reader")).toBeNull();
  expect(screen.queryByText("peer")).toBeNull();
});

// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { getTableColumns } from "@/lib/api";
import { SchemaImpact } from "./SchemaImpact";

vi.mock("@/lib/config", () => ({ getApiBase: () => "/private" }));
vi.mock("@/lib/api", () => ({
  getTableColumns: vi.fn(async () => [{ name: "buyer_id" }]),
  getRelatedJoins: vi.fn(async (_conn: string, table: string, column: string) => ({ table, column, joins: [] })),
}));

const query = { id: "Saved query/a", name: "Sales", kind: "Saved query", level: "verified", owner: "you",
  reason: "SQL names the field on this table.", can_acknowledge: true, acknowledged_at: null };
const report = {
  revision: "first", present: true, collision: false, warnings: [], acknowledged: false,
  consumers: [
    query,
    { ...query, id: "Chart/b", kind: "Chart", name: "Sales", level: "inferred",
      owner: "other", can_acknowledge: false, reason: "Schema omitted." },
    { ...query, id: "Scheduled briefing/c", name: "Monday briefing", kind: "Scheduled briefing",
      level: "unknown", owner: "unknown", can_acknowledge: false, reason: "No field binding." },
  ],
};
const reply = (body: unknown) => ({ ok: true, json: async () => body });
afterEach(() => vi.unstubAllGlobals());

function open(rename = true) {
  const view = render(<SchemaImpact conn="private" table="main.orders" />);
  fireEvent.click(screen.getByText("Review schema changes"));
  fireEvent.change(screen.getByLabelText("Previous field"), { target: { value: "amount" } });
  if (rename) fireEvent.change(screen.getByLabelText("New field (optional)"), { target: { value: "net" } });
  fireEvent.click(screen.getByRole("button", { name: rename ? "Preview rename" : "Check impact" }));
  return view;
}

it("separates evidence levels, acknowledges only the owner's item and regenerates", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply(report))
    .mockResolvedValueOnce(reply({ ...report, consumers: [
      { ...query, acknowledged_at: "2026-12-01" }, ...report.consumers.slice(1),
    ] }))
    .mockResolvedValueOnce(reply({ ...report, revision: "second" }));
  vi.stubGlobal("fetch", fetch);
  open();
  expect(await screen.findByText("Verified (1)")).toBeVisible();
  expect(screen.getByText("Inferred (1)")).toBeVisible();
  expect(screen.getByText("Unknown (1)")).toBeVisible();
  expect(screen.getByText("Monday briefing")).toBeVisible();
  expect(screen.getAllByText("Sales")).toHaveLength(2);
  expect(screen.getAllByRole("button", { name: /Acknowledge/ })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Acknowledge Sales" }));
  expect(await screen.findByText(/Owner acknowledged/)).toBeVisible();
  expect(screen.getByText(/Owner acknowledgements are optional/)).toBeVisible();
  expect(fetch.mock.calls[1][0]).toBe("/private/pipelines/private/schema-impact/acknowledge");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
    table: "main.orders", field: "amount", replacement: "net", revision: "first", consumer: query.id,
  });
  fireEvent.click(screen.getByRole("button", { name: "Regenerate after rollback" }));
  expect(await screen.findByText(/Impact regenerated/)).toBeVisible();
  expect(fetch.mock.calls[2][0]).toMatch(/\/regenerate$/);
  expect(screen.queryByText(/Owner acknowledged/)).toBeNull();
  fireEvent.change(screen.getByLabelText("New field (optional)"), { target: { value: "AMOUNT" } });
  expect(screen.getByText("Preview rename")).toBeDisabled();
  expect(screen.queryByRole("region")).toBeNull();
});

it("keeps the previous-field lookup and ID join check", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply({ ...report, present: false,
    consumers: [{ ...query, can_acknowledge: false }] })));
  open(false);
  expect(await screen.findByText("amount missing from main.orders")).toBeVisible();
  expect(within(screen.getAllByRole("list")[0]).getByRole("listitem")).toHaveTextContent("Sales");
  expect(screen.getByText("buyer_id · None")).toBeVisible();
  expect(screen.queryByText("Regenerate after rollback")).toBeNull();
});

it("checks a bare id for joins without treating unrelated suffixes as ID fields", async () => {
  vi.mocked(getTableColumns).mockResolvedValueOnce([{ name: "id", type: "INTEGER" }, { name: "paid", type: "BOOLEAN" }]);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(report)));
  open();
  expect(await screen.findByText("id · None")).toBeVisible();
  expect(screen.queryByText("paid · None")).toBeNull();
});

it("withholds owner actions on a collision and shows incomplete coverage", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply({
    ...report, collision: true, warnings: ["Earlier saved answers were not checked."],
  })));
  open();
  expect(await screen.findByText(/The new field already exists/)).toBeVisible();
  expect(screen.getByRole("alert")).toHaveTextContent("Earlier saved answers");
  expect(screen.queryByRole("button", { name: /Acknowledge|Regenerate/ })).toBeNull();
});

it("discards a stale report on conflict and isolates connection changes", async () => {
  vi.mocked(getTableColumns).mockResolvedValueOnce([]);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(reply(report))
    .mockResolvedValueOnce({ ok: false, status: 409 }).mockResolvedValueOnce(reply(report)));
  const view = open();
  expect(await screen.findByText(/Catalog joins could not be checked/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Acknowledge Sales" }));
  expect(await screen.findByText(/The review changed/)).toBeVisible();
  expect(screen.queryByText("Monday briefing")).toBeNull();
  fireEvent.click(screen.getByText("Preview rename"));
  expect(await screen.findByText("Monday briefing")).toBeVisible();
  view.rerender(<SchemaImpact conn="different" table="main.orders" />);
  expect(screen.queryByText("Monday briefing")).toBeNull();
});

it("keeps unresolved evidence visible after an administrator records an exception", async () => {
  const advisory = { ...report, unresolved: true, can_record_exception: true };
  const fetch = vi.fn().mockResolvedValueOnce(reply(advisory))
    .mockResolvedValueOnce(reply({ ...advisory, can_record_exception: false, exception_at: "2026-12-28T00:01:00Z" }));
  vi.stubGlobal("fetch", fetch);
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Record exception" }));
  expect(await screen.findByText(/Exception recorded for this review/)).toBeVisible();
  expect(screen.getByText(/change can still proceed/)).toBeVisible();
  expect(screen.queryByText(/Owner acknowledged/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Record exception" })).toBeNull();
  expect(fetch.mock.calls[1][0]).toMatch(/schema-impact\/exception$/);
  expect(JSON.parse(fetch.mock.calls[1][1].body).revision).toBe("first");
});

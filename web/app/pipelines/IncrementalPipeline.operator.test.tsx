// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { Theme } from "@radix-ui/themes";
import { afterEach, expect, it, vi } from "vitest";
import { IncrementalPipeline } from "./IncrementalPipeline";

vi.mock("@/lib/config", () => ({ getApiBase: () => "/private" }));
vi.mock("@/lib/api", () => ({}));

const saved = {
  revision: 1, cursor: "7", attempt: 2, automatic: true, generation: 1, updated: "2026-12-01T08:00:00Z",
};
const checked = "2026-12-02T09:00:00Z";
const receipt = { ...saved, count: 1, first: "7", size: 10, error: "", ceiling: null };
const pipeline = {
  id: "orders", name: "Orders", table: "main.orders", key: "id", measure: "amount", mode: "snapshot",
  processed: 1, target: 1, live: 1, inserted: 1, updated_rows: 0, deleted: 0, batches: 1,
  status: "Caught up", total: "25", revision: 1, cursor: "7", size: 10, history: [receipt], error: "",
};
const clock = { generation: 4, enabled: false, available: true, checked, minutes: 5, retries: 2 };
const reply = (value: unknown) => ({ ok: true, json: async () => value });

async function open(last: Partial<typeof saved> | null, fields: object = {}) {
  const detail = { ...pipeline, automation: { ...clock, last_output: last }, ...fields };
  const fetch = vi.fn().mockResolvedValueOnce(reply([pipeline])).mockResolvedValueOnce(reply(detail));
  vi.stubGlobal("fetch", fetch);
  render(<Theme><IncrementalPipeline conn="workspace" engine="local_upload" busy={false} setBusy={vi.fn()} /></Theme>);
  const group = await screen.findByRole("group", { name: "Last output" });
  return { group, fetch };
}

afterEach(() => vi.unstubAllGlobals());

it("retains the winning attempt and output timestamp across a later idle check", async () => {
  const { group, fetch } = await open(saved);
  for (const text of ["Generation 1", "Revision 1", "Attempt 2", "Last key 7"]) {
    expect(within(group).getByText(text)).toBeVisible();
  }
  expect(group.querySelector("time")).toHaveAttribute("datetime", saved.updated);
  expect(screen.getByText(/Last check/)).toHaveAttribute("datetime", checked);
  expect(screen.getByText(/Idle checks update/)).toBeVisible();
  expect(group).toHaveTextContent(/unverified/);
  expect(screen.getByRole("cell", { name: "1 · Generation 1 · Attempt 2" })).toBeVisible();
  fetch.mockResolvedValueOnce(reply([["7", "25", "25", "7", "Insert"]]));
  fireEvent.click(screen.getByRole("button", { name: "View rows" }));
  expect(await screen.findByRole("heading", { name: "Saved output · Revision 1" })).toBeVisible();
  expect(screen.getByRole("row", { name: "7 Insert 25 25" })).toBeVisible();
});

it("keeps the old output distinct from a held revision and its read-back", async () => {
  const { group, fetch } = await open(saved, { revision: 2, status: "Blocked", error: "Amount exceeds limit",
    history: [{ ...receipt, revision: 2, generation: 3, updated: checked, count: 0, error: "Amount exceeds limit" }, receipt] });
  expect(group).toHaveTextContent("Refresh blocked");
  expect(group).toHaveTextContent("Revision 1");
  fetch.mockResolvedValueOnce(reply([["7", "25"]]));
  fireEvent.click(screen.getByRole("button", { name: "View materialized values" }));
  expect(await screen.findByText(/Materialized values at revision 2/)).toHaveTextContent("Last changed at revision 1");
  expect(fetch.mock.calls[2][0]).toBe("/private/pipelines/workspace/orders/values?revision=2&after=");
  expect(screen.getByRole("row", { name: "7 25" })).toBeVisible();
});

it("does not infer a legacy generation from the latest schedule", async () => {
  const { group } = await open({ ...saved, generation: undefined }, { mode: "append", status: "In progress",
    history: [{ ...receipt, generation: null }] });
  expect(group).toHaveTextContent("Generation unknown");
  expect(screen.getByRole("cell", { name: "1 · Generation unknown · Attempt 2" })).toBeVisible();
  expect(group).toHaveTextContent("Partial output");
  expect(group).toHaveTextContent("Cursor 7");
});

it("labels manual output separately and preserves a zero cursor", async () => {
  const { group } = await open({ ...saved, generation: undefined, automatic: false, attempt: 1, cursor: "0" }, { mode: "log" });
  expect(group).toHaveTextContent("Manual");
  expect(group).not.toHaveTextContent("Generation");
  expect(group).toHaveTextContent("Cursor 0");
});

it("does not show an output time before the first batch", async () => {
  const { group } = await open(null, { batches: 0, revision: 0, history: [], status: "Ready" });
  expect(group).toHaveTextContent("No rows saved yet");
  expect(group.querySelector("time")).toBeNull();
});

it("does not turn a missing summary into a fresh receipt", async () => {
  const { group } = await open(null);
  expect(group).toHaveTextContent("Receipt unavailable");
  expect(group).not.toHaveTextContent("No rows saved yet");
});

it("requires explicit acknowledgement on the held revision before reconciling lost changes", async () => {
  const { fetch } = await open(saved, { mode: "sqlserver", status: "Blocked", reconciliation_required: true,
    handover: "gap", error: "Missing range", snapshot_owner: "analyst" });
  expect(screen.queryByText("Retry batch")).toBeNull();
  expect(screen.queryByText("Resume automation")).toBeNull();
  const button = screen.getByRole("button", { name: "Reconcile from snapshot" });
  expect(button).toBeDisabled();
  fireEvent.click(screen.getByLabelText("I accept the gap in history"));
  fetch.mockResolvedValueOnce(reply({ ...pipeline, mode: "sqlserver", status: "In progress", handover: "waiting",
    revision: 2, receipt: { ...receipt, revision: 2, count: 0, handover: "waiting" }, automation: clock }));
  fireEvent.click(button);
  expect(await screen.findByText(/Snapshot saved privately/)).toBeVisible();
  expect(fetch.mock.calls[2][0]).toMatch(/orders\/reconcile$/);
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toMatchObject({ revision: 1, acknowledge_gap: true });
  expect(screen.getByText("Last saved total")).toBeVisible();
  expect(screen.queryByLabelText("I accept the gap in history")).toBeNull();
});

it("does not show a staged native snapshot as a zero business result", async () => {
  await open(null, { mode: "sqlserver", handover: "replaying", status: "In progress", cursor: null,
    total: "0", batches: 0, processed: 0, target: null });
  expect(screen.getByText("Last saved total").nextElementSibling).toHaveTextContent("—");
  expect(screen.getByText(/Replaying changes made/)).toBeVisible();
});

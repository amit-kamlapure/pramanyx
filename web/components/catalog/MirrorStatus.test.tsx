// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { formatTimestampWithOffset } from "@/lib/format";
import { ConnectorActions } from "./CatalogTools";
import { MirrorStatus } from "./MirrorStatus";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const start = "2026-06-01T09:00:00Z";
const end = "2026-06-01T09:01:00Z";
const complete = "2026-06-01T09:02:00Z";
const next = "2026-06-02T10:00:00Z";
const snapshot = {
  rows: 2, last_sync: start, last_complete: complete, age_seconds: 90000,
  deletions_reconciled: true,
  source_window: { mode: "full" as const, started_at: start, finished_at: end, since: null, pages: 2 },
};
const delta = {
  ...snapshot, rows: 3, last_sync: next, deletions_reconciled: false,
  last_full_window: snapshot.source_window,
  source_window: { mode: "incremental" as const, since: start, started_at: next, finished_at: next, pages: 1 },
};
const replacement = {
  ...snapshot, last_sync: next, last_complete: next, age_seconds: 8,
  source_window: { ...snapshot.source_window, started_at: next, finished_at: next },
};

it("keeps the previous dates beside a failed collection and refreshes to a valid empty result", async () => {
  const network = vi.fn()
    .mockResolvedValueOnce(Response.json({
      failed_objects: ["invoices"], last_sync_per_object: {
        invoices: { ...snapshot, deletions_reconciled: false, failure: "schema", failed_at: next },
        customers: { deletions_reconciled: false, pending_since: next },
      },
    }))
    .mockResolvedValueOnce(Response.json({ last_sync_per_object: {
      invoices: { ...replacement, rows: 0 },
    } }));
  vi.stubGlobal("fetch", network);
  render(<Theme><ConnectorActions connId="billing" connType="stripe" /></Theme>);
  const region = await screen.findByRole("region", { name: "Mirror freshness" });
  expect(region).toHaveTextContent("Previous snapshot · 2 rows");
  expect(region).toHaveTextContent("Deletions unverified");
  expect(region).toHaveTextContent("Review the source columns and mapping");
  expect(region).toHaveTextContent("Source window · Full collection · 2 pages");
  expect(region).toHaveTextContent(`Read from ${formatTimestampWithOffset(start)} to ${formatTimestampWithOffset(end)}`);
  expect(region).toHaveTextContent(`Last verified full sync · ${formatTimestampWithOffset(complete)} · 25 h old`);
  expect(region).toHaveTextContent("Completion unconfirmed");
  expect(region).toHaveTextContent("No completed refresh recorded");
  fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
  await screen.findByText(/Saved snapshot · 0 rows/);
  expect(screen.getByText("Deletions reconciled")).toBeVisible();
  expect(screen.queryByText(/Sync failed/)).toBeNull();
  expect(screen.queryByRole("button", { name: /Full sync/ })).toBeNull();
});

it("keeps the prior full date after a delta until a manual status check confirms replacement", async () => {
  const network = vi.fn()
    .mockResolvedValueOnce(Response.json({ last_sync_per_object: {
      deals: { ...delta, schema_change: { added: 1, removed: 0, changed: 0 } },
    } }))
    .mockResolvedValueOnce(Response.json({ incremental: false }))
    .mockResolvedValueOnce(Response.json({ last_sync_per_object: { deals: replacement } }))
    .mockResolvedValueOnce(new Response(null, { status: 403 }));
  vi.stubGlobal("fetch", network);
  render(<Theme><ConnectorActions connId="crm" connType="hubspot" /></Theme>);
  const region = await screen.findByRole("region", { name: "Mirror freshness" });
  const statusUrl = expect.stringMatching(/\/connections\/crm\/sync-status$/);
  expect(network.mock.calls).toEqual([[statusUrl]]);
  expect(region).toHaveTextContent("Incremental sync · Deletions not reconciled");
  expect(region).toHaveTextContent("Rows deleted at the source may still appear");
  expect(region).toHaveTextContent(`Changes since ${formatTimestampWithOffset(start)}`);
  expect(region).toHaveTextContent(`Last verified full sync · ${formatTimestampWithOffset(complete)} · 25 h old`);
  expect(region).toHaveTextContent("rereads and replaces each selected collection");
  expect(screen.getByText(/Columns · 1 added/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Full sync of all selected collections" }));
  await screen.findByText(/Full sync started. Use Refresh status/);
  expect(network).toHaveBeenCalledTimes(2);
  expect(network).toHaveBeenLastCalledWith(expect.stringMatching(/\/connections\/crm\/sync\?incremental=false$/),
    { method: "POST" });
  expect(region).toHaveTextContent("Deletions not reconciled");
  fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
  await screen.findByText("Deletions reconciled");
  expect(screen.getByRole("region", { name: "Mirror freshness" })).toHaveTextContent(
    `Last verified full sync · ${formatTimestampWithOffset(next)} · Under a minute old`);
  expect(screen.queryByText(/Incremental sync/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
  await screen.findByText("Sync status unavailable");
  expect(network.mock.calls.slice(2)).toEqual([[statusUrl], [statusUrl]]);
  expect(screen.queryByText("deals")).toBeNull();
});

it("leaves ordinary Sync now incremental and reports a refused full sync without changing coverage", async () => {
  const network = vi.fn()
    .mockResolvedValueOnce(Response.json({ last_sync_per_object: { deals: delta } }))
    .mockResolvedValueOnce(Response.json({ incremental: true }))
    .mockResolvedValueOnce(new Response(null, { status: 403 }));
  vi.stubGlobal("fetch", network);
  render(<Theme><ConnectorActions connId="crm" connType="hubspot" /></Theme>);
  await screen.findByText(/Incremental sync/);
  fireEvent.click(screen.getByRole("button", { name: "Sync now" }));
  await screen.findByText("Sync started in the background.");
  expect(network).toHaveBeenLastCalledWith(expect.stringMatching(/\/connections\/crm\/sync$/), { method: "POST" });
  fireEvent.click(screen.getByRole("button", { name: /Full sync/ }));
  await screen.findByText(/Could not start sync .*403/);
  expect(network).toHaveBeenCalledTimes(3);
  expect(screen.getByText(/Deletions not reconciled/)).toBeVisible();
});

it("reports mixed coverage per collection and ignores a legacy delta completion and age", () => {
  render(<MirrorStatus collections={{
    contacts: snapshot,
    deals: { last_sync: next, last_complete: next, age_seconds: 5, rows: 3, source_window: delta.source_window },
  }} />);
  expect(screen.getAllByText("Deletions reconciled")).toHaveLength(1);
  expect(screen.getByText(/Deletions not reconciled/)).toBeVisible();
  expect(screen.getByText(/Last verified full sync · Time unavailable · Age unknown/)).toBeVisible();
  expect(screen.queryByText(/Under a minute old/)).toBeNull();
});

it("does not manufacture a completion time for a legacy watermark", () => {
  render(<MirrorStatus collections={{ tickets: { last_sync: start, rows: 3 } }} />);
  expect(screen.getByText(/Source window unavailable/)).toBeVisible();
  expect(screen.getByText("Deletions unverified")).toBeVisible();
  expect(screen.getByText(/Last verified full sync · Time unavailable/)).toBeVisible();
  expect(screen.getByText(/Age unknown/)).toBeVisible();
});

it("never describes a delta missing its lower bound as a full collection", () => {
  render(<MirrorStatus collections={{ deals: {
    ...delta, source_window: { ...delta.source_window, since: null },
  } }} />);
  expect(screen.getByText(/Deletions not reconciled/)).toBeVisible();
  expect(screen.getByText(/Start of changes unknown/)).toBeVisible();
  expect(screen.queryByText(/Full collection/)).toBeNull();
  expect(screen.getByText(/Last verified full sync · Time unavailable/)).toBeVisible();
});

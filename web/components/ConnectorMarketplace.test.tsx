// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { choose } from "@/lib/testing";
import { ConnectorMarketplace } from "./ConnectorMarketplace";

vi.mock("@/lib/config", () => ({ getApiBase: () => "" }));
vi.mock("@/lib/profiles", () => ({ useExperience: () => ({ canWrite: true }) }));
vi.mock("@/lib/api", () => ({ getConnections: async () => [{ id: "source", name: "Retail", conn_type: "sqlite" }] }));
vi.mock("@/components/catalog/Fabric", () => ({ ReviewDialog: () => null }));

const manifest = {
  package: "customers", engine: "sqlite", version: 1, table: "main.customers",
  key: "id", column: "country", field: "Country", object_type: "Customer",
};
const catalog = { releases: [manifest], installed: [], withheld: [] };
const response = (data: unknown) => ({ ok: true, json: async () => data });

afterEach(() => vi.unstubAllGlobals());

it("inspects the selected template before offering installation", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response(catalog))
    .mockResolvedValueOnce(response({ manifest, fingerprint: "preview" }));
  vi.stubGlobal("fetch", fetch);
  render(<Theme><ConnectorMarketplace /></Theme>);
  await choose(await screen.findByLabelText("Connector template"), manifest.package);
  expect(await screen.findByText("Edit manifest")).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch.mock.calls[1][0]).toBe("/marketplace/inspect");
  expect(JSON.parse(JSON.parse(fetch.mock.calls[1][1].body).document)).toEqual(manifest);
});

it("invalidates the preview on edit and only submits the inspected release", async () => {
  const upgraded = { ...manifest, version: 2, column: "city", field: "City" };
  const item = { name: "Review", id: "ext-id", revision: 7, conn_id: "source", external_id: "123",
    grants: [{ manifest, revision: 1, received: "2026-12-01T00:00:00Z" }] };
  const fetch = vi.fn().mockResolvedValueOnce(response({ ...catalog, installed: [item], releases: [manifest, upgraded] }))
    .mockResolvedValueOnce(response({ manifest: upgraded, fingerprint: "first" }))
    .mockResolvedValueOnce(response({ manifest: upgraded, fingerprint: "second" }))
    .mockResolvedValueOnce(response(item)).mockResolvedValue(response(catalog));
  vi.stubGlobal("fetch", fetch);
  render(<Theme><ConnectorMarketplace /></Theme>);
  fireEvent.click(await screen.findByText("Review v2 upgrade"));
  expect(await screen.findByText(/Keep previous grants for Country/)).toBeTruthy();
  fireEvent.click(screen.getByText("Edit manifest"));
  expect(screen.queryByText("Grant read and upgrade")).toBeNull();
  const document = JSON.stringify(upgraded);
  fireEvent.change(screen.getByLabelText("Connector manifest"), { target: { value: document } });
  fireEvent.click(screen.getByText("Inspect manifest"));
  fireEvent.click(await screen.findByText("Grant read and upgrade"));
  expect(await screen.findByText("Upgraded and verified · Review")).toBeTruthy();
  expect(fetch.mock.calls[3][0]).toBe("/marketplace/installations/ext-id");
  expect(JSON.parse(fetch.mock.calls[3][1].body)).toEqual({
    document, fingerprint: "second", revision: 7, conn_id: "source", external_id: "123", name: "Review",
  });
});

it("allows explicit revocation of a withheld grant without showing its source", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response({ ...catalog, withheld: [{ id: "ext-id", revision: 3 }] }))
    .mockResolvedValueOnce(response({ revoked: true })).mockResolvedValue(response(catalog));
  vi.stubGlobal("fetch", fetch);
  render(<Theme><ConnectorMarketplace /></Theme>);
  fireEvent.click(await screen.findByText("Revoke access"));
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Confirm revocation"));
  await waitFor(() => expect(screen.getByText(/Access revoked/)).toBeTruthy());
  expect(fetch.mock.calls[1][0]).toBe("/marketplace/installations/ext-id/revoke");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ revision: 3 });
  expect(screen.queryByText(/Source access withheld/)).toBeNull();
});

it("manages the installed field's channels and drops the one-time key on close", async () => {
  const invoice = { ...manifest, engine: "stripe", package: "stripe-invoices", column: "status" };
  const item = { name: "Billing", id: "ext-billing", revision: 1, conn_id: "billing", external_id: "in_1",
    grants: [{ manifest: invoice, revision: 1, received: "2026-12-01T00:00:00Z" }] };
  const options = { hook_path: "/hooks/integrations/fixture", mcp: false, webhook: false, tool: "read_stripe_invoices_status" };
  const fetch = vi.fn().mockResolvedValueOnce(response({ ...catalog, installed: [item], admin: true }))
    .mockResolvedValueOnce(response(options))
    .mockResolvedValueOnce(response({ ...options, mcp: true, key_once: "test-only" }))
    .mockResolvedValueOnce(response({ ...options, mcp: true, webhook: true, origin: "https://example.test" }));
  vi.stubGlobal("fetch", fetch);
  render(<Theme><ConnectorMarketplace /></Theme>);
  fireEvent.click(await screen.findByText("MCP and signed webhooks"));
  fireEvent.click(await screen.findByText("Enable read-only MCP"));
  expect(await screen.findByDisplayValue("test-only")).toBeTruthy();
  expect(fetch.mock.calls[2][0]).toBe("/integrations/mirrors/ext-billing");
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ action: "enable_mcp" });
  fireEvent.change(screen.getByLabelText("Public HTTPS origin"), { target: { value: "https://example.test" } });
  fireEvent.change(screen.getByLabelText("Endpoint signing secret"), { target: { value: "fixture" } });
  fireEvent.click(screen.getByText("Enable signed webhook"));
  expect(await screen.findByText("Disable webhook")).toBeTruthy();
  expect(JSON.parse(fetch.mock.calls[3][1].body)).toEqual({
    action: "enable_webhook", origin: "https://example.test", account: "test", secret: "fixture",
  });
  expect(screen.queryByDisplayValue("test-only")).toBeNull();
  fireEvent.click(screen.getByText("Close channels"));
  expect(screen.queryByText("Disable webhook")).toBeNull();
});

// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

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

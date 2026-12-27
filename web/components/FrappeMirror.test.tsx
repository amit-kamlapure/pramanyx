// @vitest-environment jsdom
import type { ComponentProps } from "react";
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ConnectorMarketplace } from "./ConnectorMarketplace";

vi.mock("@/lib/config", () => ({ getApiBase: () => "" }));
vi.mock("@/lib/profiles", () => ({ useExperience: () => ({ canWrite: true, canConnect: true }) }));
vi.mock("@/lib/api", () => ({ getConnections: async () => [{ id: "erp", name: "ERP", conn_type: "frappe" }] }));
vi.mock("@/components/shell/PageChrome", () => ({ useInShell: () => false, usePageChrome: vi.fn() }));
vi.mock("@/components/ui/select", () => ({
  SelectField: (props: ComponentProps<"select">) => <select {...props} />,
}));

const invoice = {
  package: "frappe-invoices", engine: "frappe", version: 1, table: "main.invoices",
  key: "name", column: "status", field: "Invoice status", object_type: "Sales Invoice",
};
const balance = { ...invoice, version: 5, column: "outstanding_amount", field: "Outstanding amount" };
const received = "2026-12-01T00:00:00Z";
const item = { id: "ext-erp", name: "Balances", revision: 1, conn_id: "erp", external_id: "SINV-1",
  grants: [{ manifest: balance, received, revision: 1 }] };
const catalog = { admin: true, installed: [item], releases: [invoice, balance], withheld: [] };
const response = (data: unknown) => ({ ok: true, json: async () => data });

afterEach(() => vi.unstubAllGlobals());

it("grants a directly selected balance using its own inspected fingerprint", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response(catalog))
    .mockResolvedValueOnce(response({ manifest: invoice, fingerprint: "initial" }))
    .mockResolvedValueOnce(response({ manifest: balance, fingerprint: "chosen" }))
    .mockResolvedValueOnce(response(item)).mockResolvedValue(response(catalog));
  vi.stubGlobal("fetch", fetch);
  render(<Theme><ConnectorMarketplace /></Theme>);
  fireEvent.change(await screen.findByLabelText("Connector template"), { target: { value: invoice.package } });
  fireEvent.change(await screen.findByLabelText("Frappe field"), { target: { value: balance.column } });
  await screen.findByText(/Map outstanding_amount/);
  fireEvent.change(screen.getByLabelText("Connection"), { target: { value: "erp" } });
  fireEvent.change(screen.getByLabelText("Record ID"), { target: { value: "SINV-1" } });
  fireEvent.change(screen.getByLabelText("Review name"), { target: { value: "Balances" } });
  fireEvent.click(screen.getByText("Grant read and install"));
  await screen.findByText(/Installed and verified/);
  const grant = JSON.parse(fetch.mock.calls[3][1].body);
  expect(grant).toMatchObject({ conn_id: "erp", external_id: "SINV-1", fingerprint: "chosen" });
  expect(JSON.parse(grant.document)).toEqual(balance);
});

it("starts provider verification inside Marketplace without enabling other review edits", async () => {
  const source = { provider: "frappe", conn_id: "erp", table: invoice.table, record: "doc",
    external_id: "SINV-1", measure: balance.column, key: "name" };
  const fact = { source, revision: 1, token: "field", kind: "Observed", received, field: balance.field, value: "42" };
  const view = { ...item, object_type: invoice.object_type, scheduler_available: true, records: { doc: { source, relation: "Review" } },
    facts: [fact], timeline: [fact], held: [], fields: {}, status: "No rule", rule: {} };
  const fetch = vi.fn().mockResolvedValueOnce(response(catalog))
    .mockResolvedValueOnce(response({ items: [view] })).mockResolvedValueOnce(response(view))
    .mockResolvedValueOnce(response({ ...view, revision: 2,
      background: { field: { enabled: true, mirror_minutes: 5, succeeded: received } } }));
  vi.stubGlobal("fetch", fetch);
  render(<Theme><ConnectorMarketplace /></Theme>);
  fireEvent.click(await screen.findByText("Review evidence"));
  fireEvent.change(await screen.findByLabelText("Provider sync interval"), { target: { value: "5" } });
  expect(screen.queryByText("Listen")).toBeNull();
  expect(screen.queryByText("Withdraw access")).toBeNull();
  fireEvent.click(screen.getByText("Start Frappe sync"));
  await screen.findByText("Stop background refresh");
  expect(screen.getByText(/Last verified/)).toBeTruthy();
  expect(fetch.mock.calls[3][0]).toBe("/catalog/fabric/reviews/ext-erp");
  expect(JSON.parse(fetch.mock.calls[3][1].body)).toEqual({
    op: "start_refresh", revision: 1, record: "field", mirror_minutes: 5,
  });
});

it("shows the signed Frappe template and keeps the webhook secret out of status", async () => {
  const settings = { hook_path: "/hooks/integrations/abc", channel: "abc", doctype: "Sales Invoice",
    mcp: false, webhook: false, origin: "", account: "" };
  const origin = "https://hooks.example.test";
  const secret = "unique-fixture-webhook-secret";
  const fetch = vi.fn().mockResolvedValueOnce(response(catalog)).mockResolvedValueOnce(response(settings))
    .mockResolvedValueOnce(response({ ...settings, webhook: true, origin }));
  vi.stubGlobal("fetch", fetch);
  render(<Theme><ConnectorMarketplace /></Theme>);
  fireEvent.click(await screen.findByText("MCP and signed webhooks"));
  const template = await screen.findByText(/doc.modified/);
  expect(template.textContent).toContain('"channel": "abc"');
  expect(screen.getByText(/Sales Invoice on_update/)).toBeTruthy();
  expect(screen.queryByLabelText("HubSpot portal ID")).toBeNull();
  fireEvent.change(screen.getByLabelText("Public HTTPS origin"), { target: { value: origin } });
  fireEvent.change(screen.getByLabelText("Frappe Webhook Secret"), { target: { value: secret } });
  fireEvent.click(screen.getByText("Enable signed webhook"));
  await screen.findByText("Disable webhook");
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ action: "enable_webhook", origin, secret, account: "" });
  expect(screen.queryByDisplayValue(secret)).toBeNull();
});

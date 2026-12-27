// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { CONNECTORS } from "@/lib/connectors.gen";
import { AddDataPanel } from "./AddDataPanel";
import { ConnectorActions, hasConnectorActions } from "./catalog/CatalogTools";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("adds Frappe from Applications with both token parts masked and a scoped selection", async () => {
  const created = vi.fn(async () => true);
  const post = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/connectors/types")) return Response.json({ types: [CONNECTORS.frappe] });
    if (url.endsWith("/connections?include_checks=true")) return Response.json([]);
    if (url.endsWith("/connections") && init?.method === "POST") {
      post(JSON.parse(String(init.body)));
      return Response.json({ id: "mycrm" });
    }
    return Response.json({});
  }));
  render(<Theme><AddDataPanel onClose={() => {}} workspaceId="w1" onAdded={created} /></Theme>);
  fireEvent.click(await screen.findByText("Frappe CRM & ERPNext"));
  const meta = { base_url: "http://127.0.0.1:18085", api_key: "example", api_secret: "fixture", objects: "leads,deals" };
  for (const field of CONNECTORS.frappe.fields) {
    const input = screen.getByLabelText(field.label) as HTMLInputElement;
    expect(input.type).toBe(["api_key", "api_secret"].includes(field.key) ? "password" : "text");
    expect(input.required).toBe(!field.optional);
    fireEvent.change(input, { target: { value: meta[field.key as keyof typeof meta] } });
  }
  fireEvent.click(screen.getByRole("button", { name: "Create connection" }));
  await waitFor(() => expect(created).toHaveBeenCalledWith("mycrm"));
  expect(post).toHaveBeenCalledWith({
    name: "Frappe CRM & ERPNext", conn_type: "frappe", dsn: "", schema_name: null, workspace_id: "w1", meta,
  });
});

it("offers Sync now, checks the response and surfaces failed collections", async () => {
  expect(hasConnectorActions("frappe")).toBe(true);
  const network = vi.fn()
    .mockResolvedValueOnce(Response.json({ last_sync: null }))
    .mockResolvedValueOnce(new Response(null, { status: 403 }))
    .mockResolvedValueOnce(Response.json({}))
    .mockResolvedValueOnce(Response.json({ failed_objects: ["issues"] }));
  vi.stubGlobal("fetch", network);
  render(<Theme><ConnectorActions connId="mycrm" connType="frappe" /></Theme>);
  await screen.findByText("Never synced");
  const sync = screen.getByRole("button", { name: "Sync now" });
  fireEvent.click(sync);
  await screen.findByText(/Could not start sync .*403/);
  fireEvent.click(sync);
  await screen.findByText("Sync started in the background.");
  expect(network).toHaveBeenCalledWith(expect.stringMatching(/\/connections\/mycrm\/sync$/), { method: "POST" });
  fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
  await screen.findByText(/Sync failed for issues/);
  expect(network).toHaveBeenLastCalledWith(expect.stringMatching(/\/connections\/mycrm\/sync-status$/));
});

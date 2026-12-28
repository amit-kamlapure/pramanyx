// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import PipelinesPage from "./page";

const access = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({
  getMyAccess: access,
  getConnections: async () => [
    { id: "other", name: "Postgres", conn_type: "postgres" },
    { id: "local/test", name: "Local", conn_type: "duckdb" },
  ],
}));
vi.mock("@/lib/config", () => ({ getApiBase: () => "/private" }));
vi.mock("@/lib/auth", () => ({ installAuthFetch: vi.fn(), AUTH_EXPIRED_EVENT: "auth-expired" }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

const base = "/private/pipelines/local%2Ftest/owned/iceberg/orders";
const admin = { signed_in: true, permissions: ["admin.manage_org"] };
const empty = { state: "empty", table: "orders", format: "iceberg", reason: "", identity: "", version: "", rows: [], history: [] };
const first = "9007199254740993";
const initial = [{ id: 1, amount: 10 }, { id: 2, amount: 20 }];
const extra = { id: 3, amount: 25 };
const pending = "a6118050-6302-4516-aeb4-8347881cdcea";
const reply = (data: unknown) => new Response(JSON.stringify(data));
const button = (name: string) => screen.getByRole("button", { name });
const fill = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } });

function page(me = admin, conn = "local/test") {
  const api = vi.fn();
  vi.stubGlobal("fetch", api);
  access.mockResolvedValue(me);
  window.history.replaceState(null, "", "/pipelines?view=tables&workspace_id=default&conn=" + encodeURIComponent(conn));
  render(<Theme><PipelinesPage /></Theme>);
  return api;
}

async function open(data: unknown) {
  const api = page().mockResolvedValueOnce(reply(data));
  await screen.findByLabelText("Table name");
  fill("Table name", "orders");
  fireEvent.click(button("Open table"));
  return api;
}

it("creates, appends, removes and restores the exact historical version using the latest expected version", async () => {
  const api = await open(empty);
  await screen.findByLabelText("Rows");
  expect(api.mock.calls[0][0]).toBe(base);
  const history: { operation: string; version: string; action: string; actor: string; at: string; total: number }[] = [];
  function commit(version: string, rows: typeof initial) {
    api.mockImplementationOnce(async (_url: string, init: RequestInit) => {
      const { action, operation } = JSON.parse(String(init.body));
      history.push({ action, operation, version, total: rows.reduce((n, r) => n + r.amount, 0),
        actor: "owner@example.com", at: "2026-01-01T00:00:00Z" });
      return reply({ ...empty, state: "ready", version, rows, history, identity: "local-id" });
    });
  }
  commit(first, initial);
  fill("Rows", "1,10\n2,20");
  fireEvent.click(button("Create table"));
  await screen.findByText("Total 30");
  expect(screen.getByText("Operation ID " + history[0].operation)).toBeVisible();
  commit("12", [...initial, extra]);
  fill("Rows", "3,25");
  fireEvent.click(button("Append rows"));
  await screen.findByText("Total 55");
  commit("13", [initial[1], extra]);
  fill("Remove IDs", "1");
  expect(button("Append rows")).toBeDisabled();
  fireEvent.click(button("Correct rows"));
  await screen.findByText("Total 45");
  const audit = within(screen.getByRole("table", { name: "Operation history" }));
  expect(audit.getAllByRole("row")[1]).toHaveTextContent(history[0].operation);
  expect(audit.getAllByText("owner@example.com")).toHaveLength(3);

  api.mockResolvedValueOnce(reply({ ...empty, state: "ready", version: first, rows: initial, history, identity: "local-id" }));
  fireEvent.click(button("Read version " + first));
  await screen.findByText("Total 30");
  expect(api.mock.calls[4][0]).toBe(base + "?version=" + first);
  expect(screen.queryByLabelText("Rows")).toBeNull();
  expect(screen.getByRole("table", { name: "Table rows" })).toHaveTextContent("20");
  commit("14", initial);
  fireEvent.click(button("Restore version"));
  await screen.findByText("Current · 14");
  expect(screen.getByText("Total 30")).toBeVisible();
  const writes = api.mock.calls.filter(([, init]) => init.method === "POST").map(([, init]) => JSON.parse(init.body));
  expect(writes).toEqual([
    { operation: expect.any(String), action: "create", expected: "", rows: initial, remove: [], restore: "" },
    { operation: expect.any(String), action: "append", expected: first, rows: [extra], remove: [], restore: "" },
    { operation: expect.any(String), action: "correct", expected: "12", rows: [], remove: [1], restore: "" },
    { operation: expect.any(String), action: "restore", expected: "13", rows: [], remove: [], restore: first },
  ]);
  expect(new Set(writes.map(write => write.operation)).size).toBe(4);
});

it("reads Delta version zero but blocks restore when the current version has changed", async () => {
  const api = page();
  const format = await screen.findByRole("combobox", { name: "Format" });
  fireEvent.keyDown(format, { key: "ArrowDown" });
  fireEvent.keyDown(await screen.findByRole("option", { name: "Delta" }), { key: "Enter" });
  const history = ["0", "1", "2"].map(version => ({
    version, operation: crypto.randomUUID(), action: version === "0" ? "create" : "correct",
    total: 30, actor: "Owner", at: "2026-01-01T00:00:00Z",
  }));
  const delta = { ...empty, format: "delta", identity: "delta-id", state: "ready", rows: initial };
  api.mockResolvedValueOnce(reply({ ...delta, version: "1", history: history.slice(0, 2) }))
    .mockResolvedValueOnce(reply({ ...delta, version: "0", history }))
    .mockResolvedValueOnce(reply({ ...delta, version: "2", history }));
  fill("Table name", "orders");
  fireEvent.click(button("Open table"));
  fireEvent.click(await screen.findByRole("button", { name: "Read version 0" }));
  expect(await screen.findByRole("button", { name: "Restore version" })).toBeDisabled();
  expect(api.mock.calls[1][0]).toBe("/private/pipelines/local%2Ftest/owned/delta/orders?version=0");
  fireEvent.click(button("Back to current"));
  await screen.findByText("Current · 2");
  expect(api.mock.calls.every(([, init]) => !init.method)).toBe(true);
});

it("retries the identical operation after losing the response and clears stale rows on refusal", async () => {
  const api = await open({ ...empty, state: "ready", version: first, rows: initial });
  await screen.findByText("Total 30");
  api.mockRejectedValueOnce(new TypeError("Offline"));
  fill("Rows", "1,-5\n3,25");
  expect(button("Append rows")).toBeDisabled();
  fill("Remove IDs", "2");
  fireEvent.click(button("Correct rows"));
  const retry = await screen.findByRole("button", { name: "Retry operation" });
  const body = JSON.parse(api.mock.calls[1][1].body);
  expect(body).toEqual({ operation: expect.any(String), action: "correct", expected: first,
    rows: [{ id: 1, amount: -5 }, extra], remove: [2], restore: "" });
  expect(screen.getByText("Operation ID " + body.operation)).toBeVisible();
  expect(screen.queryByLabelText("Rows")).toBeNull();
  api.mockResolvedValueOnce(reply({ ...empty, state: "ready", version: "2", rows: [{ id: 1, amount: -5 }, extra] }));
  fireEvent.click(retry);
  await screen.findByText("Total 20");
  expect(api.mock.calls[2]).toEqual(api.mock.calls[1]);
  api.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Access removed" }), { status: 403 }));
  fireEvent.click(button("Open table"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Access removed");
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByText("Retry operation")).toBeNull();
});

it.each([["pending", ""], ["held", "0"]])("recovers a %s write with the saved UUID and safe version", async (state, version) => {
  const api = await open({ ...empty, state, version, pending, reason: "Confirmation missing." });
  await screen.findByText("Pending operation ID " + pending);
  expect(screen.queryByLabelText("Rows")).toBeNull();
  expect(screen.queryByText("Total 0")).toBeNull();
  api.mockResolvedValueOnce(reply({ ...empty, state: "ready", version: "1", rows: initial }));
  fireEvent.click(button("Recover operation"));
  await screen.findByText("Total 30");
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({
    operation: pending, action: "recover", expected: version, rows: [], remove: [], restore: "",
  });
});

it("validates the table name, integer bounds, distinct keys, removals and final size before writing", async () => {
  const api = page();
  await screen.findByLabelText("Table name");
  for (const name of ["Orders", "a/b", "1a", "a".repeat(41)]) {
    fill("Table name", name);
    expect(button("Open table")).toBeDisabled();
  }
  api.mockResolvedValueOnce(reply({ ...empty, state: "ready", rows: initial, version: first }));
  fill("Table name", "orders");
  fireEvent.click(button("Open table"));
  await screen.findByLabelText("Rows");
  for (const rows of ["0,10", "1,3.5", "1000000001,0", "3,-1000000001", "2,1\n2,3",
    Array.from({ length: 499 }, (_, i) => (i + 3) + ",1").join("\n")]) {
    fill("Rows", rows);
    expect(button("Append rows")).toBeDisabled();
    expect(button("Correct rows")).toBeDisabled();
  }
  fill("Rows", "");
  for (const ids of ["1,1", "3", "1,2"]) {
    fill("Remove IDs", ids);
    expect(button("Correct rows")).toBeDisabled();
  }
  fill("Remove IDs", "1");
  fill("Rows", "1,99");
  expect(button("Correct rows")).toBeDisabled();
  fill("Rows", "1000000000,-1000000000");
  expect(button("Correct rows")).toBeEnabled();
  expect(api).toHaveBeenCalledTimes(1);
});

it.each([
  { signed_in: false, permissions: ["admin.manage_org"] },
  { signed_in: true, permissions: ["resource.write"] },
])("denies access without both sign-in and admin permission", async me => {
  const api = page(me);
  expect(await screen.findByRole("alert")).toHaveTextContent("Owned tables require a signed-in admin.");
  expect(screen.queryByRole("button", { name: "Owned tables" })).toBeNull();
  expect(screen.queryByLabelText("Table name")).toBeNull();
  expect(api).not.toHaveBeenCalled();
});

it("never substitutes a DuckDB connection for an explicitly requested non-DuckDB source", async () => {
  const api = page(admin, "other");
  expect(await screen.findByRole("alert")).toHaveTextContent("Choose a DuckDB connection");
  expect(screen.queryByLabelText("Table name")).toBeNull();
  expect(api).not.toHaveBeenCalled();
});

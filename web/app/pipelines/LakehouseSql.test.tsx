// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LakehouseSql } from "./LakehouseSql";

vi.mock("@/lib/config", () => ({ getApiBase: () => "/private" }));
vi.mock("@/lib/api", () => ({}));

afterEach(() => vi.unstubAllGlobals());

const reply = (value: unknown) => ({ ok: true, json: async () => value });

it.each([
  ["iceberg", "Snapshot ID", "9007199254740993", "Pin snapshot"],
  ["delta", "Version", "0", "Pin version"],
])("preserves the exact %s version and clears a stale result on refusal", async (catalog, label, version, button) => {
  const table = "retail.orders";
  const api = vi.fn()
    .mockResolvedValueOnce(reply([{ catalog, table, columns: ["amount"] }]))
    .mockResolvedValueOnce(reply({ catalog, table, version, columns: ["amount"], rows: [["27"]], elapsed_ms: 54 }))
    .mockResolvedValueOnce({ ok: false, status: 410, json: async () => ({ detail: "Version unavailable." }) });
  vi.stubGlobal("fetch", api);
  render(<Theme><LakehouseSql conn="retail" busy={false} setBusy={vi.fn()} /></Theme>);
  const field = await screen.findByLabelText(label);
  const run = screen.getByRole("button", { name: "Run on Trino" });
  fireEvent.change(field, {target: {value: "9223372036854775808"}});
  expect(run).toBeDisabled();
  fireEvent.change(field, {target: {value: ""}});
  fireEvent.click(run);
  fireEvent.click(await screen.findByRole("button", { name: button }));
  expect(field).toHaveValue(version);
  expect(screen.getByRole("cell")).toHaveTextContent("27");
  fireEvent.click(run);
  expect(await screen.findByRole("alert")).toHaveTextContent("Version unavailable.");
  expect(screen.queryByRole("table")).toBeNull();
  expect(JSON.parse(api.mock.calls[1][1].body).version).toBeNull();
  expect(JSON.parse(api.mock.calls[2][1].body).version).toBe(version);
});

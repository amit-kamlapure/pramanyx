// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { CONNECTORS } from "@/lib/connectors.gen";
import { formatTimestampWithOffset } from "@/lib/format";
import { AddDataPanel } from "./AddDataPanel";

const api = vi.hoisted(() => ({
  getConnections: vi.fn(), getConnectorTypes: vi.fn(), addConnection: vi.fn(),
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()), ...api,
}));

const stamp = "2026-01-12T09:00:00.123456+00:00";
const row = (name: string, last_check?: string | null, conn_type = "postgres") =>
  ({ id: "id-" + name, name, conn_type, last_check, dsn_preview: "private-preview" });
const panel = (workspaceId: string) =>
  <Theme><AddDataPanel workspaceId={workspaceId} onClose={vi.fn()} onAdded={vi.fn()} /></Theme>;
async function open(label: string) {
  const view = render(panel("one"));
  fireEvent.click(await screen.findByText(label));
  return view;
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  api.getConnections.mockReset().mockResolvedValue([]);
  api.addConnection.mockReset();
  api.getConnectorTypes.mockResolvedValue(["postgres", "bigquery", "gsheets", "mysql"].map(type =>
    ({ type, category: CONNECTORS[type].category, available: true, fields: CONNECTORS[type].fields, dsn_preview: "" })));
});
afterEach(() => vi.unstubAllGlobals());

it("keeps each visible success, null and unavailable timestamp distinct before connecting", async () => {
  api.getConnections.mockResolvedValue([
    row("PostgreSQL", stamp), row("Untested", null), row("Legacy"), row("Malformed", "private-value"),
    row("Elsewhere", stamp, "bigquery"),
  ]);
  await open("PostgreSQL");
  expect(api.getConnections).toHaveBeenCalledWith(expect.any(AbortSignal), true);
  expect(screen.getByText("PostgreSQL · Last successful check " + formatTimestampWithOffset(stamp))).toBeVisible();
  expect(screen.getByText("Untested · No successful check recorded")).toBeVisible();
  expect(screen.getByText("Legacy · Check time unavailable")).toBeVisible();
  expect(screen.getByText("Malformed · Check time unavailable")).toBeVisible();
  expect(document.body).not.toHaveTextContent(/Elsewhere|private-|id-PostgreSQL/);
  expect(fetch).not.toHaveBeenCalled();
});

it("shows only the selected type’s checks as the reader moves between sources", async () => {
  const types = ["postgres", "bigquery", "gsheets"];
  api.getConnections.mockResolvedValue(types.map(type => row("Saved " + type, stamp, type)));
  render(panel("one"));
  for (const type of types) {
    const label = CONNECTORS[type].label;
    const search = await screen.findByPlaceholderText("Search data sources…");
    fireEvent.change(search, { target: { value: label } });
    fireEvent.click(screen.getByText(label));
    expect(screen.getAllByText(/· Last successful check/)).toHaveLength(1);
    expect(screen.getByText("Saved " + type + " · Last successful check " + formatTimestampWithOffset(stamp))).toBeVisible();
    fireEvent.click(screen.getByText("All sources"));
  }
  expect(api.getConnections).toHaveBeenCalledTimes(1);
  expect(fetch).not.toHaveBeenCalled();
});

it.each(["failed", "malformed", "bad row"])("can retry a %s lookup without submitting or reporting an empty workspace", async kind => {
  if (kind === "failed") api.getConnections.mockRejectedValueOnce(new Error("private-error"));
  else if (kind === "bad row") api.getConnections.mockResolvedValueOnce([null]);
  else api.getConnections.mockResolvedValueOnce({ error: "private-error" });
  api.getConnections.mockResolvedValueOnce([row("Recovered", stamp)]);
  await open("PostgreSQL");
  expect(document.body).not.toHaveTextContent(/private-error|No visible/);
  const retry = screen.getByRole("button", { name: "Retry" });
  expect(retry).toHaveAttribute("type", "button");
  fireEvent.click(retry);
  expect(await screen.findByText(/Recovered · Last successful check/)).toBeVisible();
  expect(api.getConnections).toHaveBeenCalledTimes(2);
  expect(api.addConnection).not.toHaveBeenCalled();
});

it.each(["resolve", "reject"])("clears results on workspace change and ignores a late %s", async outcome => {
  let finish!: () => void;
  api.getConnections.mockResolvedValueOnce([row("Previous", stamp)])
    .mockImplementationOnce(() => new Promise((resolve, reject) => {
      finish = () => outcome === "resolve" ? resolve([row("Stale", stamp)]) : reject(new Error("aborted"));
    }))
    .mockResolvedValueOnce([row("Current", null)]);
  const view = await open("PostgreSQL");
  expect(screen.getByText(/Previous ·/)).toBeVisible();
  view.rerender(panel("two"));
  expect(document.body).not.toHaveTextContent("Previous");
  expect(screen.getByText(/Loading connection checks/)).toBeVisible();
  view.rerender(panel("three"));
  expect(await screen.findByText(/Current ·/)).toBeVisible();
  expect(api.getConnections.mock.calls[1][0].aborted).toBe(true);
  await act(async () => finish());
  expect(document.body).not.toHaveTextContent(/Stale|Previous|Retry/);
  expect(screen.getByText(/Current ·/)).toBeVisible();
});

it.each([
  ["PostgreSQL", "Comments supported", "Writes are unsupported", "pg_stat_statements", "psycopg2-binary 2.9.12"],
  ["BigQuery", "Comments unknown", "doesn’t import key constraints", "bigquery.jobs.list", "google-cloud-bigquery 3.41.0"],
  ["Google Sheets", "Comments unsupported", "private sheets are unsupported", "snapshot", "duckdb 1.5.2"],
])("shows %s limits separately from prior tests and current checks", async (label, metadata, limit, detail, driver) => {
  api.getConnections.mockResolvedValue([row("Unrelated", stamp, "mysql")]);
  await open(label);
  const section = screen.getByRole("region", { name: label + " readiness" });
  expect(section).toHaveTextContent(metadata);
  expect(section).toHaveTextContent(/unsupported/);
  expect(section).toHaveTextContent(limit);
  expect(section).toHaveTextContent(detail);
  expect(section).toHaveTextContent("No visible " + label + " connections");
  expect(section).toHaveTextContent("Test connection");
  expect(section).not.toHaveTextContent(/Last successful check|Unrelated/);
  fireEvent.click(screen.getByText("Prior tests · " + driver));
  expect(section.querySelector("details")).toHaveAttribute("open");
  expect(section).toHaveTextContent(/cancel/i);
});

it("does not present untracked connectors as checked or qualified", async () => {
  api.getConnections.mockResolvedValue([row("Untracked", null, "mysql")]);
  await open("MySQL");
  expect(document.body).toHaveTextContent("Column discovery supported");
  expect(document.body).not.toHaveTextContent(/Untracked|successful check|Prior tests/);
});

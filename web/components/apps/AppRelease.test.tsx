// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { type DashboardVersion, restoreDashboard } from "@/lib/api";
import { change, fireEvent, render, screen, waitFor } from "@/lib/testing";
import { AppRelease } from "./AppRelease";

vi.mock("@/lib/config", () => ({ getApiBase: () => "/private" }));
vi.mock("@/lib/api", () => ({ restoreDashboard: vi.fn() }));

const kept = { version: 5, kind: "custom_app", state: "draft", published_version: 4 } as DashboardVersion;
const published = { ...kept, version: 4, state: "published" } as DashboardVersion;
const props = { connectionId: "scope & 1", appId: "sales", kept, history: [kept, published],
  testing: false, unsaved: false, onChanged: vi.fn(), onBusy: vi.fn() };
const info = {
  owner: "private-reviewer", version: 5, published_version: 4,
  sheet: { status: "unavailable", finding: "Linked sheet unavailable.", affected: [
    { title: "Forecast", edition: "draft" }, { withheld: true }, { withheld: true },
  ] },
  comparison: { version: 4, changes: ["Changed sheet"],
    sheet: { name: "Stable", version: 1, owner: "planner", status: "linked", fields: ["Units"], finding: "" } },
};
const fetcher = vi.fn();
beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("fetch", fetcher.mockReset().mockImplementation(async () => Response.json(info)));
  vi.mocked(restoreDashboard).mockResolvedValue({
    kept: true, status: "kept", version: 6, artifact_id: "draft", sentences: [],
  });
});
afterEach(() => vi.unstubAllGlobals());

it("shows the affected apps, rechecks the saved version and restores only the selected publication as a draft", async () => {
  render(<AppRelease {...props} />);
  expect(await screen.findByText("Linked sheet unavailable.")).toBeVisible();
  expect(screen.getByText("Forecast · draft")).toBeVisible();
  expect(screen.getAllByText(/details withheld/)).toHaveLength(2);
  expect(screen.getByText(/Readers see version 4/)).toBeVisible();
  expect(screen.getByText(/Changed sheet/)).toBeVisible();
  expect(screen.getByText(/Linked fields · Units/)).toBeVisible();
  expect(fetcher.mock.calls[0][0]).toBe("/private/apps/custom/sales/release?connection_id=scope+%26+1&version=5&compare_version=4");
  fireEvent.click(screen.getByRole("button", { name: "Restore version 4 as draft" }));
  await waitFor(() => expect(props.onChanged).toHaveBeenCalledOnce());
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(restoreDashboard).toHaveBeenCalledWith("scope & 1", "sales", 4);
});

it("leaves a newer draft alone and explains the stale comparison", async () => {
  render(<AppRelease {...props} />);
  const button = await screen.findByTestId("custom-app-restore");
  fetcher.mockResolvedValueOnce(new Response(null, { status: 409 }));
  fireEvent.click(button);
  expect(await screen.findByText(/The app changed/)).toBeVisible();
  expect(screen.queryByTestId("custom-app-restore")).toBeNull();
  expect(restoreDashboard).not.toHaveBeenCalled();
});

it("checks again on return from Spreadsheets and never publishes automatically", async () => {
  fetcher.mockResolvedValueOnce(Response.json({ ...info, sheet: info.comparison.sheet }));
  render(<AppRelease {...props} />);
  await screen.findByTestId("custom-app-restore");
  expect(screen.queryByText("Linked sheet unavailable.")).toBeNull();
  fireEvent.focus(window);
  expect(await screen.findByText("Linked sheet unavailable.")).toBeVisible();
  expect(restoreDashboard).not.toHaveBeenCalled();
});

it("rechecks the target sheet and stops when the earlier link is no longer available", async () => {
  render(<AppRelease {...props} />);
  const button = await screen.findByTestId("custom-app-restore");
  fetcher.mockResolvedValueOnce(Response.json({ ...info,
    comparison: { ...info.comparison, sheet: { status: "withheld", finding: "Access withheld." } } }));
  fireEvent.click(button);
  expect(await screen.findByText("Access withheld.")).toBeVisible();
  expect(button).toBeDisabled();
  expect(restoreDashboard).not.toHaveBeenCalled();
});

it("can inspect an older publication without discarding unkept edits", async () => {
  render(<AppRelease {...props} history={[kept, published, { ...published, version: 2 }]} unsaved />);
  expect(await screen.findByTestId("custom-app-restore")).toBeDisabled();
  fetcher.mockResolvedValueOnce(Response.json({ ...info, comparison: { ...info.comparison, version: 2 } }));
  change(screen.getByRole("combobox", { name: "Compare with" }), { target: { value: 2 } });
  expect(await screen.findByRole("button", { name: "Restore version 2 as draft" })).toBeDisabled();
  expect(fetcher.mock.calls.at(-1)?.[0]).toContain("compare_version=2");
  expect(restoreDashboard).not.toHaveBeenCalled();
});

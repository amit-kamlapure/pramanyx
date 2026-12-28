// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { Theme } from "@radix-ui/themes";
import { afterEach, expect, it, vi } from "vitest";
import { DailyProduct } from "./DailyProduct";

vi.mock("@/lib/config", () => ({ getApiBase: () => "/private" }));
afterEach(() => vi.unstubAllGlobals());

const captured_at = "2026-01-01T08:00:00Z";
const snapshot = { raw_id: "a".repeat(32), owner: "Analyst", captured_at, fact_count: 1, dimension_count: 1,
  definition: { metric: "Revenue", fact_table: "main.orders", dimension_table: "main.customers" } };
const current = { ...snapshot, revision: 1, release_id: "b", status: "published", metric: "Revenue",
  action: "rebuild", checked_at: captured_at, checks: [],
  partitions: [{ day: "2026-01-01", revenue: "9007199254740993.0001", version: "abc", row_count: 1, captured_at }] };
const held = { ...current, release_id: "c", status: "held", checks: [{ name: "quality_access", status: "unavailable" }] };
const plan = { ...snapshot, metric: "Revenue", expected_revision: 1, inputs: ["orders", "customers"],
  plan_id: "p", delivery_suppressed: true, alerts_suppressed: true, impacted_outputs: [],
  estimated_work: { fact_rows: 1, dimension_rows: 1, partitions_to_rebuild: 1, partitions_to_retain: 0 } };

async function open() {
  const routes: Record<string, unknown> = { "product-sources": [], "data-products": ["sales"], sales: current,
    history: [held, current], snapshots: [snapshot], plan };
  const fetch = vi.fn(async (url: string, _options: RequestInit) => {
    const data = routes[url.split("/").pop()!];
    if (data === undefined) throw new Error("Unexpected " + url);
    return new Response(JSON.stringify(data));
  });
  vi.stubGlobal("fetch", fetch);
  render(<Theme><DailyProduct conn="north" setBusy={vi.fn()} /></Theme>);
  await screen.findByText("Publication held", {exact: false});
  return fetch;
}

it("keeps dated decimal totals visible on a held release, clearing them on denied access", async () => {
  const fetch = await open();
  expect(within(screen.getByRole("status")).getByText(/quality access · unavailable/)).toBeVisible();
  const table = within(screen.getByRole("region", { name: "Published totals" }));
  expect(table.getByText("9007199254740993.0001")).toBeVisible();
  fetch.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Access removed" }), { status: 403 }));
  fireEvent.click(screen.getByText("Refresh products"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Access removed");
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByText(/quality access/)).toBeNull();
});

it("discards edited plans and never retries a conflicting confirmation", async () => {
  const fetch = await open();
  const days = screen.getByLabelText(/Days to repair/);
  fireEvent.change(days, { target: { value: "2026-01-01" } });
  fireEvent.click(screen.getByText("Preview repair"));
  await screen.findByText("Confirm repair");
  fireEvent.change(days, { target: { value: "2026-01-02" } });
  expect(screen.queryByText("Confirm repair")).toBeNull();
  fireEvent.click(screen.getByText("Preview repair"));
  const confirm = await screen.findByText("Confirm repair");
  fetch.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Review again" }), { status: 409 }));
  fireEvent.click(confirm);
  expect(await screen.findByRole("alert")).toHaveTextContent("Review again");
  await screen.findByText("9007199254740993.0001");
  expect(screen.queryByText("Confirm repair")).toBeNull();
  const attempts = fetch.mock.calls.filter(([url]) => url.endsWith("/repair/execute"));
  expect(attempts).toHaveLength(1);
  expect(JSON.parse(String(attempts[0][1].body))).toEqual({
    raw_id: snapshot.raw_id, expected_revision: 1, plan_id: "p", days: ["2026-01-02"],
  });
});

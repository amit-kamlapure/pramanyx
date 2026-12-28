// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { QueryDraft } from "@/components/charts/queryEditorModel";
import { dashboardToOpenKey } from "@/lib/dashboards/start";
import { dashboardDefaults, SavedChartAction } from "./SavedChartAction";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.removeItem(dashboardToOpenKey("sales"));
});

it("sends one request per attempt and opens only the confirmed private draft", async () => {
  const source = { id: "saved", connection_id: "sales", name: "Revenue", sql: "SELECT :region",
    spec: {}, created_at: "", updated_at: "" };
  const draft = { shown: { as: "bar", x: "region" }, viz: {} } as QueryDraft;
  const key = dashboardToOpenKey("sales");
  localStorage.setItem(key, "existing");
  const send = vi.fn()
    .mockResolvedValueOnce(new Response(JSON.stringify({ detail: { sentences: ["Check the label."] } }), { status: 422 }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ kept: true, cockpit_id: "new-board" }), { status: 201 }));
  vi.stubGlobal("fetch", send);
  render(<SavedChartAction source={source} draft={draft} params={{ region: "North" }} filtered={false} truncated={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Create dashboard" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Check the label.");
  expect(screen.queryByRole("link")).toBeNull();
  expect(localStorage.getItem(key)).toBe("existing");
  expect(send).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Create dashboard" }));
  expect(await screen.findByRole("link")).toHaveAttribute("href", expect.stringContaining("dashboard=new-board"));
  expect(localStorage.getItem(key)).toBe("new-board");
  expect(send).toHaveBeenCalledTimes(2);
  for (const [url, init] of send.mock.calls) {
    expect(url).toContain("/dashboards/queries/start?connection_id=sales");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toMatchObject({ query_ref: "saved", sql: source.sql,
      values: { region: { value: "North", from: { by: "reader" } } } });
  }
});

describe("reader defaults from the last SQL run", () => {
  it("preserves types and the date that actually ran", () => {
    const values = dashboardDefaults({
      start_day: "2026-04-01", country: ["India", "Brasil"], region: "O'Neil", count: 0, enabled: false,
    }, { start_day: { widget: "date", label: "Since", default: "today" } });
    expect(values.start_day).toEqual({ kind: "date", label: "Since", value: "2026-04-01", from: { by: "reader" } });
    expect(values.country.kind).toBe("list");
    expect(values.region.value).toBe("O'Neil");
    expect(values.count.kind).toBe("number");
    expect(values.enabled.kind).toBe("yesno");
  });

  it("refuses invalid or missing values before creating a card", () => {
    for (const params of [{ bad: null }, { key: "" }, { Region: "North" }, { key: "X".repeat(121) },
      Object.fromEntries(Array.from({ length: 9 }, (_, i) => ["k" + i, i]))]) {
      expect(() => dashboardDefaults(params, {})).toThrow();
    }
  });
});

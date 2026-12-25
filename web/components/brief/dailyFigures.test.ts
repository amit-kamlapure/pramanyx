import { expect, it } from "vitest";
import type { RangeMeasuresResponse } from "@/lib/api";
import { dailyFigures, headline } from "./dailyFigures";

function read(overrides = {}, period = {}): RangeMeasuresResponse {
  return { from_briefing: false, measured_at: null, scope_key: "shop", period: {
    period: "day", key: "day", preset: "yesterday", label: "Day",
    start: "2026-12-24", end: "2026-12-25", last_day: "2026-12-24",
    previous_start: "2026-12-17", previous_end: "2026-12-18",
    last_year_start: null, last_year_end: null, as_of: "2026-12-25", lag_days: 1,
    lag_source: "default", still_moving: [], covers: "24 Dec", compared_with: "17 Dec",
    last_year_label: null, unmeasured: [], measured: [{
    time_kind: "flow", confirmed: true, last_year: null, rel_last_year: null,
    metric: "sales", name: "Sales", current: 120, previous: 100, rel: 0.2, unit: "EUR",
    status: "final", ...overrides,
  }], ...period } };
}

it("compares an approved daily metric without treating a small movement as zero", () => {
  expect(headline(dailyFigures(read())[0])).toBe("Sales up 20.0% to €120.00");
  expect(headline(dailyFigures(read({current: 100.01, rel: 0.0001}))[0])).toContain("less than 0.1%");
});

it("keeps historical, missing, and other periods out of today's lead", () => {
  expect(dailyFigures(read({anchored: {data_ends: "2021-01-01"}}))).toEqual([]);
  expect(dailyFigures(read({current: null}))).toEqual([]);
  expect(dailyFigures(read({}, {preset: "last_week"}))).toEqual([]);
  expect(dailyFigures(read({}, {no_data: true}))).toEqual([]);
});

it("keeps the current value but drops unsupported comparisons", () => {
  for (const data of [read({status: "provisional"}), read({equal_age: {equal: false}}),
    read({previous_partial: "incomplete"}), read({}, {compare_withheld: "not enough history"})]) {
    const [item] = dailyFigures(data);
    expect(item.previous).toBeNull();
    expect(headline(item)).toBe("Sales · €120.00");
  }
});

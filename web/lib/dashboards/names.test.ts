/**
 * A piece is called by what it shows wherever the canvas lists it (2026-12-03: a canvas of twelve query views listed
 * "Query view" twelve times in its Layout).
 */
import { describe, expect, it } from "vitest";

import { lineOf } from "@/lib/dashboards/names";

describe("a piece's line in the layout", () => {
  it("names a query view and a custom app by their labels", () => {
    const elements = {
      a: { type: "QueryView", props: { query: "funnel", label: "Funnel by step" }, children: [] },
      b: { type: "QueryView", props: { query: "funnel" }, children: [] },
      c: { type: "CustomApp", props: { app: "x", label: "Pricing what-if" }, children: [] },
    };
    expect(lineOf(elements, "a")).toMatch(/· Funnel by step$/);
    expect(lineOf(elements, "b")).not.toMatch(/·/);
    expect(lineOf(elements, "c")).toMatch(/· Pricing what-if$/);
  });
});

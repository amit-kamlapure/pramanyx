import { describe, expect, it } from "vitest";

import { runCanvas } from "./runCanvas";

const canvases = [
  { id: "cv_orders", scopes: [{ connection_id: "8233e4fd" }] },
  { id: "cv_returns", scopes: [{ connection_id: "8233e4fd" }] },
];

describe("the canvas a past run opens in", () => {
  it("is the one it was asked in", () => {
    expect(runCanvas(canvases, "cv_returns")?.id).toBe("cv_returns");
  });
  it("is none for a run asked outside a canvas, though canvases share its connection (2026-12-08 audit)", () => {
    expect(runCanvas(canvases, null)).toBeNull();
    expect(runCanvas(canvases, undefined)).toBeNull();
    expect(runCanvas(canvases, "")).toBeNull();
  });
  it("is none when its canvas is not in this workspace", () => {
    expect(runCanvas(canvases, "cv_elsewhere")).toBeNull();
  });
});

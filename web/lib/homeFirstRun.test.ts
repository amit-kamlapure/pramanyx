import { describe, expect, it } from "vitest";
import { homeFirstRun } from "./homeFirstRun";

describe("homeFirstRun", () => {
  it("is not shown while the recent list has not answered", () => {
    expect(homeFirstRun(null)).toBe(false);
  });
  it("is shown when the list answered and holds nothing", () => {
    expect(homeFirstRun([])).toBe(true);
  });
  it("is not shown on an install that has asked something", () => {
    expect(homeFirstRun([{ id: "a" }])).toBe(false);
  });
});

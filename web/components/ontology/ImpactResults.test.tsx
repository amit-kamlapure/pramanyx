import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { ImpactResults } from "./ImpactResults";

it("distinguishes replay from estimates, reports lost rows and preserves NULL", () => {
  render(<ImpactResults impact={{ notes: [], items: [
    { name: "Returns", metric: "returned", version: 1, basis: "replay", source: "saved123",
      origin: "Schedule", before: "60", after: "180", delta: "120", schedules: ["Daily returns"] },
    { name: "Sales", metric: "sales", version: 3, basis: "live", before: "50", after: null, delta: null },
    { name: "Completed", metric: "completed", version: 1, basis: "live", before: "480", after: "0", delta: "-480" },
  ] }} />);
  const report = screen.getByRole("region", { name: "Metric impact" }).textContent;
  for (const words of ["+120", "saved123", "Daily returns", "50 → NULL", "480 → 0", "-480", "Live estimate"]) {
    expect(report).toContain(words);
  }
});

/**
 * A money axis is written as the app writes money: "$48.3K", "CHF 34.7M". A column the answer declared `currency:USD`
 * drew "$ 48.3K" — a space after every sign — on the coworker's charts, which pass units, beside "$50.0K" in the app's,
 * which read the name (2026-11-30, the same question side by side).
 */
import { describe, expect, it } from "vitest";

import { resolveVegaSpec } from "@/components/charts/vega/resolveSpec";

const rows = [["Outerwear & Coats", 48281.45], ["Jeans", 45657.16], ["Sweaters", 32361.52]];

function axisLabels(units: Record<string, string>): string {
  const r = resolveVegaSpec({ columns: ["category", "revenue_usd"], rows, chartType: "bar", columnUnits: units, showLabels: true });
  return JSON.stringify(r?.spec ?? {});
}

describe("a declared currency prefixes a figure as the app writes it", () => {
  it("writes a sign with no space, and a letter code with one", () => {
    const usd = axisLabels({ revenue_usd: "currency:USD" });
    expect(usd).toContain("'$'");
    expect(usd).not.toContain("'$ '");
    expect(axisLabels({ revenue_usd: "currency:CHF" })).toMatch(/'CHF[\s\u00a0]'/);
  });
});

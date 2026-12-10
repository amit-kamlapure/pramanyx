/**
 * A share column is read at ONE scale (theLook's deep report, 2026-12-10): its contributions to the change, in points,
 * read "Plus 95.7%" for a category that made 0.96% of it, and its changes, in fractions, read "1.2%" for a segment up
 * 119% — each cell's scale guessed on its own.
 */
import { describe, expect, it } from "vitest";

import { PERCENT_POINTS, percentScales } from "./columnUnits";

const SHARE = /pct|percent|share|rate|ratio|proportion|(?:of|to)_total/i;

describe("percentScales", () => {
  it("reads a column of points as points, its cells under 1 included", () => {
    const rows = [["Jeans", 14.9], ["Sweaters", 8.3], ["Pants", 4.0], ["Plus", 0.957], ["Socks", 0.323], ["Jumpsuits", -0.087]];
    expect(percentScales(["category", "pct_contribution_to_total_change"], rows, null, SHARE))
      .toEqual({ pct_contribution_to_total_change: PERCENT_POINTS });
  });

  it("reads a column of fractions as fractions, a cell over 1 included", () => {
    const rows = [["Search", 0.291], ["Organic", 0.528], ["Facebook", 1.194], ["Email", -0.132]];
    expect(percentScales(["segment", "pct_change"], rows, { pct_change: "percent" }, SHARE)).toEqual({ pct_change: "ratio" });
  });

  it("keeps what a column is said to be, and leaves alone a column it cannot read", () => {
    const given = { revenue: "currency:USD", gap: "pp", contribution_share: "number" };
    const rows = [[1, 2.5, 0.4, null]];
    expect(percentScales(["revenue", "gap", "contribution_share", "empty_pct"], rows, given, SHARE)).toEqual(given);
  });

  it("reads parts that add up to a whole as parts of that whole", () => {
    const points = [[8.3], [40.0], [50.8], [0.9]];                  // a long tail of points, adding up to 100
    expect(percentScales(["share_of_total"], points, null, SHARE)).toEqual({ share_of_total: PERCENT_POINTS });
    const fractions = [[0.5], [0.3], [0.12], [0.08]];
    expect(percentScales(["share_of_total"], fractions, null, SHARE)).toEqual({ share_of_total: "ratio" });
  });

  it("reads a part of a whole by its name", () => {
    expect(percentScales(["contribution_to_total_change"], [[0.149], [0.105]], null, SHARE))
      .toEqual({ contribution_to_total_change: "ratio" });
  });
});

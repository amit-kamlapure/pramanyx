/** A day read from a canvas value, moved some days — the review week's end, seven days after its Sunday (2026-12-03). */
import { describe, expect, it } from "vitest";

import { offsetDay, withArgRefs } from "@/lib/dashboards/argRefs";

describe("a day read from a value, moved", () => {
  it("moves a day forward and back across a month, and leaves what is not a day as it is", () => {
    const { args, waiting } = withArgRefs({ metric: "revenue", start: { value_from: "week", offset_days: -49 }, end: { value_from: "week", offset_days: 7 } },
      () => "2026-11-22");
    expect(waiting).toEqual([]);
    expect(args).toEqual({ metric: "revenue", start: "2026-10-04", end: "2026-11-29" });
    expect(offsetDay("brand", 3)).toBe("brand");
    expect(offsetDay("2026-12-28", 7)).toBe("2027-01-04");
  });
});

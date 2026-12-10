/**
 * A metric's figure in its unit (audit 2026-12-08, A9): a currency's symbol stands before the figure, as money reads
 * everywhere else on the platform ("$9.14M"), never after it ("9.14M $"); any other unit stays after it.
 */
import { describe, expect, it } from "vitest";

import { formatFigure } from "@/lib/format";

describe("a metric's figure in its unit", () => {
  it("writes a currency's symbol before the figure, its sign before that", () => {
    expect(formatFigure(9_140_000, null, "$")).toBe("$9.14M");
    expect(formatFigure(28_384.21, null, "$")).toBe("$28,384.21");
    expect(formatFigure(-1_200_000, null, "€")).toBe("-€1.20M");
    expect(formatFigure(12.5, null, "R$")).toBe("R$12.5");
  });

  it("keeps any other unit after the figure, a count bare and a ratio a share", () => {
    expect(formatFigure(42, null, "items")).toBe("42 items");
    expect(formatFigure(42, null, "count")).toBe("42");
    expect(formatFigure(0.1004, null, "ratio")).toBe("10.0%");
  });

  it("a declared plain format with a symbol for its unit reads the same way", () => {
    expect(formatFigure(1234.5, { format: "number", decimals: 2 }, "$")).toBe("$1,234.50");
    expect(formatFigure(1234.5, { format: "number", decimals: 2 }, "kg")).toBe("1,234.50 kg");
  });
});

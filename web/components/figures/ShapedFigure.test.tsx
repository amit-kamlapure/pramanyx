/**
 * A tile's figure says its author's words under its number (2026-12-03, Funnel Studio on a canvas: "Converted ÷ entered"
 * under 80.2%) — its name is the tile's title above it, never said twice.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ShapedFigure } from "@/components/figures/ShapedFigure";

const shaped = { as: "figure" as const, value: 0.802, label: "Converted ÷ entered", format: "percent", said: [] as string[] };

describe("a tile's figure", () => {
  it("says its words under the number, and not its name again", () => {
    render(<ShapedFigure shaped={shaped as never} label="Overall conversion" caption="Converted ÷ entered" big />);
    expect(screen.getByText(/Converted ÷ entered/)).toBeInTheDocument();
    expect(screen.queryByText("Overall conversion")).toBeNull();
  });

  it("says nothing more when its words are its name", () => {
    render(<ShapedFigure shaped={shaped as never} label="Overall conversion" caption="Overall conversion" big />);
    expect(screen.queryByText(/Overall conversion/)).toBeNull();
  });
});

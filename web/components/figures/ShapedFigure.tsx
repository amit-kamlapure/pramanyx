"use client";

/**
 * A figure, drawn one way wherever the platform draws one (2026-12-02, the user: "Two different Figure modules on the same
 * app?"): the platform's own `Figure` (`components/clarity/kit.tsx` — the value, its label, one muted line), its words
 * from `figureWords` — a series over time read at its latest period, with its change on the period before. A canvas's view
 * of a query, a custom app's figure (`Pramanyx.figure`, and a part set up as a figure in Edit) all draw this.
 */
import { Figure } from "@/components/clarity/kit";
import type { QueryShaped } from "@/lib/api";
import { figureWords } from "@/lib/dashboards/figureText";

export function ShapedFigure({ shaped, label, caption, testId = "shaped-figure", big = false }: {
  shaped: Extract<QueryShaped, { as: "figure" }>; label?: string; testId?: string;
  /** A tile's figure: its name is the tile's title above it, and the number stands large (`Figure`'s `big`). */
  big?: boolean;
  /** A tile's words under its number, as its author wrote them ("Converted ÷ entered") — its name is the title above. */
  caption?: string;
}) {
  const { value, sub } = figureWords(shaped);
  const said = shaped.said.length ? shaped.said.join(" ") : "";
  const under = big && caption && caption !== label ? caption : "";
  return <Figure label={big ? "" : label || shaped.label} value={value} sub={[under, [sub, said].filter(Boolean).join(" ")].filter(Boolean).join(" · ") || undefined} testId={testId} big={big} />;
}

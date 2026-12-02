/**
 * app-charts-entry.ts — the platform's own chart drawing, given to a custom app's frame (Arc CA, 2026-12-02; the user:
 * "reuse the existing components that I used in visualisation edit").
 *
 * A part of an app set up in the one chart editor is drawn as an answer's chart and a dashboard card are: its rows typed
 * (`typedColumns`), shaped (`shapeAnswer`) and drawn by `queryChartSpec` with the editor's own settings. Bundled by
 * `npm run build:app-charts` into `pramanyx/apps/charts.bundle.js`, which the frame is given after the SDK, so a page
 * kept with such a part draws it the same way in the app, in its test, and in the editor's preview.
 */
import { chartOptionsOf } from "@/components/charts/vizConfig";
import { shapeAnswer, typedColumns } from "@/lib/dashboards/answerShape";
import { queryChartSpec, queryLookOf, type QueryChart } from "@/lib/dashboards/queryChart";
import type { QueryShown } from "@/lib/api";
import type { VizConfig } from "@/components/charts/vizConfig";

/** What the frame draws for a part: a Vega-Lite spec, a figure, a table — or why it cannot. */
export function drawPart(columns: string[], rows: unknown[][], shown: QueryShown, viz: VizConfig,
  colours: { palette: string[]; other: string }, emphasis: unknown[] | null, units: Record<string, string> | null = null) {
  const typed = typedColumns(columns, rows);
  const shaped = shapeAnswer(typed, rows, shown, { transform: viz.transform as never, units });
  if (shaped.as === "figure") {
    // drawn by the platform's own figure (the web bundle's `PramanyxWeb.figure`): handed back shaped, never as text
    return { as: "figure" as const, shaped, said: [] as string[] };
  }
  if (shaped.as === "table") {
    return { as: "table" as const, columns: shaped.columns.map(c => c.name), rows: shaped.rows, said: shaped.said };
  }
  const spec = queryChartSpec(shaped as QueryChart, shown, colours, emphasis, undefined, chartOptionsOf(viz), queryLookOf(viz));
  return { as: "chart" as const, spec, said: shaped.said };
}

(globalThis as unknown as { PramanyxCharts: unknown }).PramanyxCharts = { drawPart };

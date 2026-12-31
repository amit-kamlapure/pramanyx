import { expect, it } from "vitest";
import { compile, type TopLevelSpec } from "vega-lite";
import { View, parse } from "vega";
import { resolveVegaSpec } from "./resolveSpec";
import { buildVegaConfig, printVegaTokens } from "./config";

type Item = {
  items?: Item[];
  mark?: { marktype: string };
  datum?: { __valueLabel?: string; delta?: number };
  align?: string;
  dx?: number;
  dy?: number;
};

it.each(["horizontal", "vertical"] as const)("places signed labels outside %s bars", async (orient) => {
  const result = resolveVegaSpec({
    columns: ["team", "delta"], rows: [["Blue", -43], ["Gold", 36], ["Silver", 0]],
    chartType: "bar", orient, showLabels: true,
  });
  const { spec } = compile({ ...result!.spec, width: 480, height: 300 } as TopLevelSpec,
    { config: buildVegaConfig(printVegaTokens()) });
  const view = new View(parse(spec), { renderer: "none" });
  try {
    await view.runAsync();
    const labels: Item[] = [];
    function walk(item: Item) {
      if (item.mark?.marktype === "text" && item.datum?.__valueLabel) labels.push(item);
      item.items?.forEach(walk);
    }
    walk((view.scenegraph() as unknown as { root: Item }).root);
    expect(labels).toHaveLength(3);
    for (const label of labels) {
      const negative = Number(label.datum!.delta) < 0;
      if (orient === "horizontal") {
        expect(label.align).toBe(negative ? "right" : "left");
        expect(label.dx).toBe(negative ? -5 : 5);
      } else {
        expect(label.dy).toBe(negative ? 8 : -8);
      }
    }
  } finally {
    view.finalize();
  }
});

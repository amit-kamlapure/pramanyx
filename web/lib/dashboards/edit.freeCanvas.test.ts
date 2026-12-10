/**
 * On the one canvas of pieces, placed freely (v14), "Move earlier" and "Take off" change what a person SEES (audit
 * 2026-12-08, A10): Move earlier reordered a list nothing draws by and moved nothing on screen; Take off left a hole.
 * Shaped after the audit's own app: a note, a figure and its copy beside it, a wide note, a table, a metric.
 */
import { describe, expect, it } from "vitest";

import { canMove, moveWithin, takeOff, type DashboardSpec } from "@/lib/dashboards/edit";
import { checkDashboardSpec } from "@/lib/dashboards/rules";
import { cardsDashboardSpec } from "@/lib/dashboards/start";

const at = (x: number, y: number, w: number, h: number) => ({ x, y, w, h });
function canvas(): DashboardSpec {
  const el = (type: string, props: Record<string, unknown>) => ({ type, props, children: [] as string[] });
  const spec = cardsDashboardSpec("Audit pass", []);
  const sec = Object.keys(spec.elements).find(k => spec.elements[k].type === "Section")!;
  if (sec !== "sec") { spec.elements.sec = spec.elements[sec]; delete spec.elements[sec];
    for (const e of Object.values(spec.elements)) e.children = e.children.map(c => (c === sec ? "sec" : c)); }
  spec.elements.sec = { type: "Section", props: { title: "Overview", grid: 12 }, children: ["note", "fig", "copy", "wide", "table", "metric"] };
  Object.assign(spec.elements, {
    note: el("Note", { text: "Audit pass.", ...at(1, 1, 4, 3) }),
    fig: el("Card", { card: "c0000001", ...at(7, 2, 4, 4) }),
    copy: el("Card", { card: "c0000002", ...at(7, 6, 4, 4) }),
    wide: el("Note", { text: "Orders by month.", ...at(1, 10, 12, 2) }),
    table: el("Card", { card: "c0000003", ...at(7, 15, 6, 16) }),
    metric: el("MetricBreakdown", { metric: "revenue", label: "Revenue", ...at(3, 31, 6, 8) }),
  });
  return spec;
}
const place = (s: DashboardSpec, k: string) => { const p = s.elements[k].props; return [p.x, p.y]; };
const accepted = (s: DashboardSpec) => { expect(checkDashboardSpec(s).issues.map(i => i.message)).toEqual([]); return s; };

describe("Move earlier on a canvas of placed pieces", () => {
  it("changes places with the piece before it as a person reads them, on screen", () => {
    const s = accepted(moveWithin(canvas(), "metric", -1));
    expect(place(s, "metric")).toEqual([7, 15]);                // where the table stood
    expect(place(s, "table")[1]).toBeGreaterThanOrEqual(15 + 8); // the table below it, nothing sharing a cell
    expect(s.elements.sec.children.indexOf("metric")).toBeLessThan(s.elements.sec.children.indexOf("table"));
  });

  it("a figure moved earlier stands where the note stood, the note where the figure was", () => {
    const s = accepted(moveWithin(canvas(), "fig", -1));
    expect(place(s, "fig")).toEqual([1, 1]);
    expect(place(s, "note")).toEqual([7, 2]);
  });

  it("moved later, in one column, the one now first keeps its place and the other goes below it", () => {
    const s = accepted(moveWithin(canvas(), "fig", 1));
    expect(place(s, "copy")).toEqual([7, 2]);
    expect(place(s, "fig")).toEqual([7, 6]);
  });

  it("offers no move past the first or the last piece", () => {
    expect(canMove(canvas(), "note", -1)).toBe(false);
    expect(canMove(canvas(), "metric", 1)).toBe(false);
    expect(canMove(canvas(), "metric", -1)).toBe(true);
  });
});

describe("Take off on a canvas of placed pieces", () => {
  it("closes the room it leaves: what stood beneath it rises, as far as it was tall", () => {
    const s = accepted(takeOff(canvas(), "fig"));
    expect(s.elements.fig).toBeUndefined();
    expect(place(s, "copy")).toEqual([7, 2]);                    // into the figure's room
    expect(place(s, "wide")).toEqual([1, 6]);                    // the wide note under it rises with it
    expect(place(s, "table")).toEqual([7, 11]);
    expect(place(s, "metric")).toEqual([3, 27]);
  });

  it("leaves a gap a person left elsewhere as it was", () => {
    const s = takeOff(canvas(), "metric");                      // the last piece: nothing beneath it
    expect(place(s, "table")).toEqual([7, 15]);
    expect(place(s, "wide")).toEqual([1, 10]);
  });

  it("never lifts a piece into another", () => {
    const s = takeOff(canvas(), "note");                        // the figure beside it is in other columns
    expect(place(s, "fig")).toEqual([7, 2]);
    expect(place(s, "wide")).toEqual([1, 10]);                  // under the note, but rising would take it into the copy
  });
});

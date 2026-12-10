/** A piece placed as a box first (the user, 2026-11-19): the box set down a grid cell at a time, and the piece made then drawn
 *  where it was set down — whatever door made it. */
import { describe, expect, it } from "vitest";

import { placeGlobalFilterIn, placeNote, type DashboardSpec } from "@/lib/dashboards/edit";
import { checkDashboardSpec } from "@/lib/dashboards/rules";
import { cardsDashboardSpec } from "@/lib/dashboards/start";
import { PLACE_SIZE, cellOf, intoBox, type PlacedBox } from "@/lib/dashboards/placing";

// a dashboard of one empty section, "sec", as a dashboard made from a sheet starts
const spec = (): DashboardSpec => cardsDashboardSpec("Ops", []);

describe("setting a box down", () => {
  it("takes the cell under the pointer — a column a twelfth of the section and the gap, a row 40 px — held within the twelve columns", () => {
    const rect = { left: 100, top: 200, width: 1192 };                 // 12 columns of 92.67 px and 11 gaps of 8: a pitch of 100
    expect(cellOf(rect, 1192, 100, 200, PLACE_SIZE.chart)).toEqual({ x: 1, y: 1 });
    expect(cellOf(rect, 1192, 100 + 250, 200 + 85, PLACE_SIZE.filter)).toEqual({ x: 3, y: 3 });
    // a chart six columns wide set down at the eleventh column stands at the seventh, so it fits
    expect(cellOf(rect, 1192, 100 + 1050, 210, PLACE_SIZE.chart)).toEqual({ x: 7, y: 1 });
    // drawn at half its size by the canvas's zoom, the same place is the same cell
    expect(cellOf({ left: 100, top: 200, width: 596 }, 1192, 100 + 125, 200 + 42, PLACE_SIZE.filter)).toEqual({ x: 3, y: 3 });
  });
});

describe("the piece made, in its box", () => {
  const box: PlacedBox = { kind: "text", section: "sec", x: 3, y: 4, w: 12, h: 2, measured: {} };

  it("draws a note made for the box where the box was set down, and keeps the spec within the rules", () => {
    const before = spec();
    const placed = intoBox(before, placeNote(before, "Check returns", "sec"), box)!;
    const key = placed.elements.sec.children.find(k => placed.elements[k].type === "Note")!;
    expect(placed.elements[key].props).toMatchObject({ text: "Check returns", x: 1, y: 4, w: 12, h: 2 });   // twelve wide stands at the first
    expect(checkDashboardSpec(placed).issues).toEqual([]);
  });

  it("draws a global filter placed on the canvas in its box, as a piece of the section", () => {
    const before = spec();
    const made = placeGlobalFilterIn(before, "sec", { kind: "single" }).spec;
    const placed = intoBox(before, made, { ...box, kind: "filter", x: 5, y: 1, w: 4, h: 2 })!;
    const key = placed.elements.sec.children[0];
    expect(placed.elements[key]).toMatchObject({ type: "GlobalFilter", props: { kind: "single", x: 5, y: 1, w: 4, h: 2 } });
    expect(checkDashboardSpec(placed).issues).toEqual([]);
  });

  it("leaves a change that made nothing in the box's section alone: the box still waits", () => {
    const before = spec();
    const renamed = { ...before, elements: { ...before.elements, sec: { ...before.elements.sec, props: { title: "Other" } } } };
    expect(intoBox(before, renamed, box)).toBeNull();
  });
});

describe("a box set down over a piece already there (the 2026-12-10 audit)", () => {
  it("is drawn where it was set down, and what it covers moves down below it — never to the canvas's end", () => {
    // the audit's canvas: a note at columns 1–4, rows 1–3, and a chart at columns 7–12, rows 2–9; a chart's box set down
    // at column 4, row 2 went to row 10, below both
    const before = cardsDashboardSpec("Ops", [{ card: "c1", size: "small" }]);
    const card = before.elements.sec.children[0];
    const withNote = placeNote(before, "Test of where a placed chart lands.", "sec");
    const note = withNote.elements.sec.children.find(k => withNote.elements[k].type === "Note")!;
    const measured = { [note]: { x: 1, y: 1, w: 4, h: 3 }, [card]: { x: 7, y: 2, w: 6, h: 8 } };
    const box: PlacedBox = { kind: "filter", section: "sec", x: 4, y: 2, w: 6, h: 8, measured };
    const placed = intoBox(withNote, placeGlobalFilterIn(withNote, "sec", { kind: "single" }).spec, box)!;
    const made = placed.elements.sec.children.find(k => placed.elements[k].type === "GlobalFilter")!;
    expect(placed.elements[made].props).toMatchObject({ x: 4, y: 2 });
    // what it covers sits just below it; nothing shares a cell
    expect(placed.elements[note].props).toMatchObject({ x: 1, y: 10, w: 4, h: 3 });
    expect(placed.elements[card].props).toMatchObject({ x: 7, y: 10, w: 6, h: 8 });
    expect(checkDashboardSpec(placed).issues).toEqual([]);
  });

  it("keeps every piece it does not cover where it was", () => {
    const before = cardsDashboardSpec("Ops", [{ card: "c1", size: "small" }]);
    const card = before.elements.sec.children[0];
    const box: PlacedBox = { kind: "filter", section: "sec", x: 9, y: 3, w: 4, h: 2, measured: { [card]: { x: 1, y: 1, w: 8, h: 10 } } };
    const placed = intoBox(before, placeGlobalFilterIn(before, "sec", { kind: "single" }).spec, box)!;
    const filter = placed.elements.sec.children.find(k => placed.elements[k].type === "GlobalFilter")!;
    expect(placed.elements[filter].props).toMatchObject({ x: 9, y: 3, w: 4, h: 2 });
    expect(placed.elements[card].props).toMatchObject({ x: 1, y: 1, w: 8, h: 10 });
  });
});

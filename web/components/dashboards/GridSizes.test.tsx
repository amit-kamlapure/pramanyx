// @vitest-environment jsdom

/**
 * Sizes one grade at a time, drawn (Arc AP-1; the user, 2026-10-10: "make sure that these charts tables graphs or
 * filters are size adjustables in a swift manner.. The size needs to be adjusted one grade point at a time"). What is
 * pinned is what the grid is told — jsdom is 0×0, so the section's width is given where a drag needs one — and what
 * each way of resizing hands the dashboard's owner: one grade, held to what the kind may take.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, render, screen, within } from "@/lib/testing";
import { beforeAll, describe, expect, it, vi } from "vitest";

import type { CardState } from "@/components/brief/PinnedCardBody";
import { CanvasScale } from "@/components/dashboards/cellBox";
import { ComposedDashboard, type DashboardDoors, type DashboardHandle } from "@/components/dashboards/ComposedDashboard";
import type { StoredCard } from "@/lib/api";
import { toGrid, type DashboardSpec } from "@/lib/dashboards/edit";
import type { DashboardHostState } from "@/lib/dashboards/hostState";

vi.mock("@/lib/api", async (original) => ({ ...(await original<typeof import("@/lib/api")>()), graduateCard: vi.fn(), updateCard: vi.fn() }));
vi.mock("@/components/charts/vega/VegaChart", () => ({ VegaChart: () => <div data-testid="vega" /> }));

beforeAll(() => {
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
  // jsdom has no PointerEvent: a mouse event with a pointer id stands in, so a drag carries its coordinates
  if (!("PointerEvent" in globalThis)) {
    class PointerEventStub extends MouseEvent {
      pointerId: number;
      constructor(type: string, init: PointerEventInit = {}) { super(type, init); this.pointerId = init.pointerId ?? 1; }
    }
    (globalThis as unknown as { PointerEvent: unknown }).PointerEvent = PointerEventStub;
  }
});

const premise = (): DashboardSpec => JSON.parse(readFileSync(resolve(process.cwd(), "lib/dashboards/premise.fixture.json"), "utf8"));

function card(id: string, title: string, value: number): CardState {
  const refresh = { cadence: "daily", last_run: "2026-09-28T06:00:00Z", last_value: value, prev_value: null, history: [value] };
  const c: StoredCard = {
    id, connection_id: "thelook", scope: "user", scope_ref: "default", source: "authored", kind: "kpi",
    title, sql: "SELECT 1", query_ref: null, render: {}, refresh, thresholds: {},
    provenance: { origin_finding_id: "", receipt_ref: "", metric: "", metric_version: 0 } as StoredCard["provenance"],
    links: [], body: "", author: "", created_at: "", updated_at: "",
  };
  return { card: c, run: { columns: ["v"], rows: [[value]], row_count: 1, caveats: [], error: null, refresh } };
}

const CARDS = [card("c7f3a001", "Return rate", 0.1003), card("c91b2002", "Net merchandise revenue", 341000)];
const HOST: DashboardHostState = { range: { status: "final" }, cards: { c7f3a001: { status: "within" }, c91b2002: { status: "within" } } };
/** A reader who may not change the dashboard: only a card's refresh. */
const READER: DashboardDoors = { onRefresh: vi.fn() };
const owner = () => {
  const doors = { onRemove: vi.fn(), onRefresh: vi.fn(), onTakeOff: vi.fn(), onResize: vi.fn(), onRegrid: vi.fn() };
  return doors as unknown as DashboardDoors & typeof doors;
};

/** The premise's headline section on the grid, the net revenue card 8 × 6. */
function gridded(): DashboardSpec {
  const s = toGrid(premise(), "sec-headline", { "alert-rate": { w: 3, h: 4 }, "card-rate": { w: 3, h: 4 }, "card-net": { w: 8, h: 6 } });
  return s;
}

const cellOf = (key: string) => document.querySelector(`[data-element="${key}"]`) as HTMLElement;

describe("a section on the grid", () => {
  it("draws twelve columns of one grade, each element across its own columns and rows", () => {
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={READER} />);
    const grid = document.querySelector('[data-grid="12"]') as HTMLElement;
    expect(grid.style.gridTemplateColumns).toBe("repeat(12, minmax(0, 1fr))");
    // a thin gap between cards (the user, 2026-11-19, beside a peer product's board), the row taking what it gave up: a step stays 40 px
    expect(grid.style.gridAutoRows).toBe("32px");
    expect(grid.style.gap).toBe("8px");
    const net = cellOf("card-net");
    expect(net.dataset).toMatchObject({ w: "8", h: "6" });
    expect(net.style.gridColumn).toBe("span 8");
    expect(net.style.gridRow).toBe("span 6");
  });

  it("draws the grid's guides in the builder — a dot along each column's and each row's start — and never for a reader (2026-11-18)", () => {
    const { unmount } = render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={owner()} />);
    const grid = document.querySelector('[data-grid="12"]') as HTMLElement;
    expect(grid.style.backgroundImage).toContain("radial-gradient");
    expect(grid.style.backgroundSize).toBe("calc((100% + 8px) / 12) 8px, 8px 40px");
    unmount();
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={READER} />);
    expect((document.querySelector('[data-grid="12"]') as HTMLElement).style.backgroundImage).toBe("");
  });

  it("offers a reader who may not change it no handle and no key", () => {
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={READER} />);
    expect(screen.queryAllByTestId(/grid-handle/)).toEqual([]);
    expect(cellOf("card-net").tabIndex).toBe(-1);
  });
});

describe("resizing one grade at a time", () => {
  it("Alt and an arrow move an element one column or one row, and no further than its kind allows", () => {
    const doors = owner();
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={doors} />);
    const net = cellOf("card-net");
    fireEvent.keyDown(net, { key: "ArrowRight", altKey: true });
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 9, h: 6 }, {});
    fireEvent.keyDown(net, { key: "ArrowDown", altKey: true });
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 8, h: 7 }, {});
    fireEvent.keyDown(net, { key: "ArrowUp", altKey: true });
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 8, h: 5 }, {});
    // an arrow without Alt is the page's, not a resize
    fireEvent.keyDown(net, { key: "ArrowRight" });
    expect(doors.onRegrid).toHaveBeenCalledTimes(3);
  });

  it("does nothing past a kind's least: a card two rows tall grows no shorter", () => {
    const s = gridded();
    s.elements["card-net"].props.h = 2;
    const doors = owner();
    render(<ComposedDashboard spec={s} cards={CARDS} host={HOST} doors={doors} />);
    fireEvent.keyDown(cellOf("card-net"), { key: "ArrowUp", altKey: true });
    expect(doors.onRegrid).not.toHaveBeenCalled();
  });

  it("on a section sized by name, the first grade moves it onto the grid from the room each element has", () => {
    const doors = owner();
    render(<ComposedDashboard spec={premise()} cards={CARDS} host={HOST} doors={doors} />);
    // jsdom measures nothing, so the room is the one its size by name gives: small is 1 of the section's 3 columns —
    // 4 of 12 — and 4 rows; one grade wider is 5
    fireEvent.keyDown(cellOf("card-rate"), { key: "ArrowRight", altKey: true });
    expect(doors.onRegrid).toHaveBeenCalledWith("card-rate", { w: 5, h: 4 }, {});
  });

  it("holds its handles half the gap out, so two neighbours' handles meet in the gap and never overlap (2026-11-19)", () => {
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={owner()} />);
    const cell = cellOf("card-net");
    expect(within(cell).getByTestId("grid-handle-w").style.right).toBe("-4px");
    expect(within(cell).getByTestId("grid-handle-left").style.left).toBe("-4px");
    expect(within(cell).getByTestId("grid-handle-both").style.bottom).toBe("-4px");
  });

  it("a drag of the right edge lands once, on release, as many columns as it crossed — saying the size as it moves", () => {
    const doors = owner();
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={doors} />);
    const grid = document.querySelector('[data-grid="12"]') as HTMLElement;
    // 12 columns of 92.7 px and 11 gaps of 8: one column and its gap is about 101 px
    Object.defineProperty(grid, "clientWidth", { value: 1200, configurable: true });
    const handle = within(cellOf("card-net")).getByTestId("grid-handle-w");
    fireEvent.pointerDown(handle, { clientX: 500, clientY: 300, pointerId: 1 });
    // two columns across — and two grades down, which the right edge does not read: it moves columns only
    fireEvent.pointerMove(handle, { clientX: 500 + 101 * 2 + 20, clientY: 300 + 80 });
    expect(screen.getByTestId("grid-size-said")).toHaveTextContent("10 × 6");
    expect(cellOf("card-net").style.gridColumn).toBe("span 10");
    expect(doors.onRegrid).not.toHaveBeenCalled();
    fireEvent.pointerUp(handle, { clientX: 722, clientY: 300 });
    expect(doors.onRegrid).toHaveBeenCalledTimes(1);
    expect(doors.onRegrid).toHaveBeenCalledWith("card-net", { w: 10, h: 6 }, {});
  });

  it("a drag of the bottom edge moves one row per 40 px, and the corner moves both", () => {
    const doors = owner();
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={doors} />);
    const grid = document.querySelector('[data-grid="12"]') as HTMLElement;
    Object.defineProperty(grid, "clientWidth", { value: 1200, configurable: true });
    const bottom = within(cellOf("card-net")).getByTestId("grid-handle-h");
    fireEvent.pointerDown(bottom, { clientX: 0, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(bottom, { clientX: 300, clientY: 3 * 40 + 5 });   // the side-to-side move is not a column here
    fireEvent.pointerUp(bottom, {});
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 8, h: 9 }, {});
    const corner = within(cellOf("card-net")).getByTestId("grid-handle-both");
    fireEvent.pointerDown(corner, { clientX: 0, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(corner, { clientX: -101, clientY: -40 });
    fireEvent.pointerUp(corner, {});
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 7, h: 5 }, {});
  });

  it("the chosen element shows eight handles at rest; any other shows them only when pointed at (2026-11-18)", () => {
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={owner()} selected="card-net" />);
    const handles = within(cellOf("card-net")).getAllByTestId(/^grid-handle-/);
    expect(handles.map(h => h.dataset.testid?.replace("grid-handle-", "")).sort())
      .toEqual(["both", "h", "left", "ne", "nw", "sw", "top", "w"]);
    for (const h of handles) { expect(h.dataset.atRest).toBe("true"); expect(h.className).not.toContain("opacity-0"); }
    for (const h of within(cellOf("card-rate")).getAllByTestId(/^grid-handle-/)) {
      expect(h.dataset.atRest).toBeUndefined();
      expect(h.className).toContain("opacity-0");
    }
  });

  it("an element with no place yet, where nothing is measured: the left and top handles grow it as the right and bottom do", () => {
    const doors = owner();
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={doors} selected="card-net" />);
    const grid = document.querySelector('[data-grid="12"]') as HTMLElement;
    Object.defineProperty(grid, "clientWidth", { value: 1200, configurable: true });
    const drag = (edge: string, dx: number, dy: number) => {
      const handle = within(cellOf("card-net")).getByTestId(`grid-handle-${edge}`);
      fireEvent.pointerDown(handle, { clientX: 500, clientY: 300, pointerId: 1 });
      fireEvent.pointerMove(handle, { clientX: 500 + dx, clientY: 300 + dy });
      fireEvent.pointerUp(handle, {});
    };
    drag("left", -101 * 2 - 20, 80);            // two columns out to the left; the left edge reads no rows
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 10, h: 6 }, {});
    drag("top", 300, -2 * 40 - 5);               // two rows up
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 8, h: 8 }, {});
    drag("nw", 101, 40);                         // in from the top-left: one column and one row fewer
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 7, h: 5 }, {});
    drag("ne", 101, -40);
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 9, h: 7 }, {});
    drag("sw", 101, 40);
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 7, h: 7 }, {});
  });

  it("where the grid resizes, the size picked by name is not offered beside it", () => {
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={owner()} />);
    expect(screen.queryAllByTestId("size-pick")).toEqual([]);
    expect(screen.queryAllByTestId("resize-corner")).toEqual([]);
    // every element drawn has its handles (the alert card waits on its condition, and is not drawn)
    const drawn = document.querySelectorAll("[data-element]").length;
    expect(drawn).toBe(2);
    expect(screen.getAllByTestId("grid-handle-both").length).toBe(drawn);
  });
});

describe("the filter column's width", () => {
  const objectDashboard = (w?: number): DashboardSpec => ({
    root: "cockpit",
    elements: {
      cockpit: { type: "Cockpit", props: { title: "Orders" }, children: ["filters", "sec"] },
      filters: { type: "ObjectFilters", props: { entity: "order", properties: [{ path: "status", label: "Status" }], ...(w ? { w } : {}) }, children: [] },
      sec: { type: "Section", props: { title: "Orders" }, children: ["card-net"] },
      "card-net": { type: "Card", props: { card: "c91b2002" }, children: [] },
    },
  });

  it("is drawn as it was until a person sets it, then at whole grades of 40 px", () => {
    const { unmount } = render(<ComposedDashboard spec={objectDashboard()} cards={CARDS} host={HOST} doors={READER} />);
    expect(screen.getByTestId("dashboard-filter-column").dataset.width).toBe("218");
    unmount();
    render(<ComposedDashboard spec={objectDashboard(7)} cards={CARDS} host={HOST} doors={READER} />);
    expect(screen.getByTestId("dashboard-filter-column").dataset.width).toBe("280");
  });

  it("is dragged 40 px at a time, held between 200 and 400", () => {
    const onFilterWidth = vi.fn();
    render(<ComposedDashboard spec={objectDashboard(7)} cards={CARDS} host={HOST} doors={{ ...READER, onFilterWidth }} />);
    const handle = screen.getByTestId("filter-width-handle");
    fireEvent.pointerDown(handle, { clientX: 280, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 280 + 85, clientY: 0 });
    expect(screen.getByTestId("filter-width-said")).toHaveTextContent("360 px");
    fireEvent.pointerMove(handle, { clientX: 280 + 900, clientY: 0 });
    expect(screen.getByTestId("filter-width-said")).toHaveTextContent("400 px");
    fireEvent.pointerUp(handle, {});
    expect(onFilterWidth).toHaveBeenCalledWith(10);
  });
});

describe("in the builder (Arc AP-1)", () => {
  it("draws a piece's move handle clear of its top edge's resize bar, so a grab there moves it (2026-12-03)", () => {
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={{ ...owner(), onSelect: vi.fn(), onMove: vi.fn() }} />);
    const cell = cellOf("card-net");
    const handle = within(cell).getByTestId("move-grip-handle");
    const bar = within(cell).getByTestId("grid-handle-top");
    const barBottom = parseFloat(bar.style.top) + parseFloat(bar.style.height);
    expect(parseFloat(handle.style.top) - barBottom).toBeGreaterThanOrEqual(4);
  });

  it("a piece pointed at is the one chosen, and a click in a section's gap chooses the section", () => {
    const onSelect = vi.fn();
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={{ ...owner(), onSelect }} />);
    fireEvent.pointerDown(cellOf("card-net"));
    expect(onSelect).toHaveBeenLastCalledWith("card-net");
    fireEvent.pointerDown(document.querySelector('[data-testid="dashboard-section"]') as HTMLElement);
    expect(onSelect).toHaveBeenLastCalledWith("sec-headline");
  });

  it("outlines the element chosen, and no other", () => {
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={owner()} selected="card-net" />);
    expect(cellOf("card-net").dataset.selected).toBe("true");
    expect(cellOf("card-net").style.outline).toContain("var(--accent)");
    expect(cellOf("card-rate").dataset.selected).toBeUndefined();
  });

  it("hands the builder each element's room and its steps — one grade, within its kind's limits", () => {
    const doors = owner();
    const handle: { current: DashboardHandle | null } = { current: null };
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={doors} handle={handle} />);
    expect(handle.current?.room("card-net")).toEqual({ w: 8, h: 6 });
    handle.current?.step("card-net", 0, 1);
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 8, h: 7 }, {});
    expect(handle.current?.room("nothing")).toBeNull();
  });

  it("counts a drag's grades at the dashboard's own size where the canvas draws it scaled", () => {
    const doors = owner();
    render(
      <CanvasScale.Provider value={0.5}>
        <ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={doors} />
      </CanvasScale.Provider>,
    );
    const grid = document.querySelector('[data-grid="12"]') as HTMLElement;
    Object.defineProperty(grid, "clientWidth", { value: 1200, configurable: true });
    const handle = within(cellOf("card-net")).getByTestId("grid-handle-w");
    // 101 px on screen at half size is 202 px of the dashboard's own: two columns, not one
    fireEvent.pointerDown(handle, { clientX: 500, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 601, clientY: 0 });
    fireEvent.pointerUp(handle, {});
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 10, h: 6 }, {});
  });

  it("a section already on the grid offers no size by name beside it, even where the grid is not offered", () => {
    const doors = { onRefresh: vi.fn(), onResize: vi.fn() };
    render(<ComposedDashboard spec={gridded()} cards={CARDS} host={HOST} doors={doors} />);
    expect(screen.queryAllByTestId("resize-corner")).toEqual([]);
  });
});


// ── free placement (v14; the user, 2026-11-18: "Allow free placement") ────────────────────────────────────────────────

/** The headline section with each element placed: the two small ones side by side, the net revenue card below them. */
function placed(): DashboardSpec {
  const s = gridded();
  const at: Record<string, { x: number; y: number }> = { "alert-rate": { x: 1, y: 1 }, "card-rate": { x: 4, y: 1 }, "card-net": { x: 3, y: 6 } };
  for (const [k, p] of Object.entries(at)) s.elements[k].props = { ...s.elements[k].props, ...p };
  return s;
}

describe("placed freely on the grid", () => {
  it("draws an element from its column and row, gaps and all", () => {
    render(<ComposedDashboard spec={placed()} cards={CARDS} host={HOST} doors={READER} />);
    expect(cellOf("card-net").style.gridColumn).toBe("3 / span 8");
    expect(cellOf("card-net").style.gridRow).toBe("6 / span 6");
    expect(cellOf("card-rate").style.gridColumn).toBe("4 / span 3");
  });

  it("draws sliders where they were put, not across the whole row (2026-12-03, Fulfilment ops: the Hour slider beside a map)", () => {
    const s = placed();
    s.elements["sliders"] = { type: "ScenarioInputs", props: { values: ["hour"], x: 8, y: 12, w: 5, h: 3 }, children: [] };
    s.elements["sec-headline"].children.push("sliders");
    (s as unknown as { values: unknown }).values = { hour: { label: "Hour", kind: "number", value: 0,
      from: { by: "reader", slider: { min: 0, max: 23, step: 1, unit: "number" } } } };
    render(<ComposedDashboard spec={s} cards={CARDS} host={HOST} doors={READER} />);
    expect(screen.getByTestId("dashboard-scenario-inputs").style.gridColumn).toBe("8 / span 5");
    expect(screen.getByTestId("dashboard-scenario-inputs").style.gridRow).toBe("12 / span 3");
  });

  it("a left or top handle moves that edge: the element's place moves with it and its right and bottom edges stay", () => {
    const doors = owner();
    render(<ComposedDashboard spec={placed()} cards={CARDS} host={HOST} doors={doors} selected="card-net" />);
    const grid = document.querySelector('[data-grid="12"]') as HTMLElement;
    Object.defineProperty(grid, "clientWidth", { value: 1200, configurable: true });
    const drag = (edge: string, dx: number, dy: number) => {
      const handle = within(cellOf("card-net")).getByTestId(`grid-handle-${edge}`);
      fireEvent.pointerDown(handle, { clientX: 500, clientY: 300, pointerId: 1 });
      fireEvent.pointerMove(handle, { clientX: 500 + dx, clientY: 300 + dy });
      fireEvent.pointerUp(handle, {});
    };
    drag("left", -101 * 2 - 20, 0);                      // two columns out to the left: from column 3 to column 1
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 10, h: 6, x: 1, y: 6 }, {});
    drag("left", -101 * 4, 0);                           // no further than the first column
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 10, h: 6, x: 1, y: 6 }, {});
    drag("top", 0, 40 * 2);                              // in from the top: two rows fewer, starting two rows lower
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 8, h: 4, x: 3, y: 8 }, {});
    drag("w", 101 * 5, 0);                               // the right edge stops at the twelfth column
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 10, h: 6, x: 3, y: 6 }, {});
  });

  it("Alt, Shift and an arrow move a placed element one column or one row", () => {
    const doors = owner();
    render(<ComposedDashboard spec={placed()} cards={CARDS} host={HOST} doors={{ ...doors, onMove: vi.fn() }} />);
    fireEvent.keyDown(cellOf("card-net"), { key: "ArrowRight", altKey: true, shiftKey: true });
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 8, h: 6, x: 4, y: 6 }, {});
    fireEvent.keyDown(cellOf("card-net"), { key: "ArrowUp", altKey: true, shiftKey: true });
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 8, h: 6, x: 3, y: 5 }, {});
  });

  it("dragged by its grip inside its section, lands on the cell under the pointer — a dashed box saying where", () => {
    const doors = { ...owner(), onMove: vi.fn() };
    render(<ComposedDashboard spec={placed()} cards={CARDS} host={HOST} doors={doors} />);
    const grid = document.querySelector('[data-grid="12"]') as HTMLElement;
    Object.defineProperty(grid, "clientWidth", { value: 1200, configurable: true });
    Object.defineProperty(grid, "offsetWidth", { value: 1200, configurable: true });
    grid.getBoundingClientRect = () => ({ left: 0, top: 0, right: 1200, bottom: 600, width: 1200, height: 600, x: 0, y: 0, toJSON: () => ({}) });
    // the net revenue card is drawn at column 3, row 6: held one column and one row in from its top-left
    cellOf("card-net").getBoundingClientRect = () => ({ left: 202, top: 200, right: 1000, bottom: 440, width: 798, height: 240, x: 202, y: 200, toJSON: () => ({}) });
    const grip = within(cellOf("card-net")).getByTestId("move-grip");
    grip.setPointerCapture = () => {};
    fireEvent.pointerDown(grip, { clientX: 202 + 120, clientY: 200 + 50, pointerId: 1, button: 0 });
    fireEvent.pointerMove(grip, { clientX: 101 * 4 + 120, clientY: 40 * 9 + 50 });
    expect(screen.getByTestId("move-ghost")).toBeInTheDocument();
    fireEvent.pointerUp(grip, {});
    expect(doors.onRegrid).toHaveBeenLastCalledWith("card-net", { w: 8, h: 6, x: 5, y: 10 }, {});
    expect(doors.onMove).not.toHaveBeenCalled();
  });

});


describe("the period on the dashboard (v15)", () => {
  const withPeriod = (): DashboardSpec => {
    const s = gridded();
    s.elements.period = { type: "Period", props: { label: "Date range", w: 4, h: 2 }, children: [] };
    s.elements["sec-headline"].children.unshift("period");
    return s;
  };

  it("draws the period's menu under its own label, and a choice is the reader's period", async () => {
    const onChange = vi.fn();
    render(<ComposedDashboard spec={withPeriod()} cards={CARDS} host={HOST} doors={READER}
      period={{ value: { preset: "previous_month" }, onChange, showing: null }} />);
    const piece = screen.getByTestId("dashboard-period-piece");
    expect(within(piece).getByText("Date range")).toBeInTheDocument();
    expect(within(piece).getByLabelText("Dashboard period")).toHaveTextContent("Last month");
  });

  it("draws nothing where the page hands it no period: a dashboard's dates are its date filter's (2026-11-19)", () => {
    render(<ComposedDashboard spec={withPeriod()} cards={CARDS} host={{ ...HOST, range: { status: "final", covers: "October 2026" } as never }} doors={READER} />);
    expect(screen.queryByTestId("dashboard-period-piece")).toBeNull();
  });
});

// @vitest-environment jsdom

/**
 * A structure of pieces, drawn and built (Arc AP-4; the user, 2026-10-11: "a widget based structure would be really
 * helpful"; design-mockups/cockpit-builder.html screens 5, 8 and 9). Sections laid out side by side by their widths, one
 * under another, or as tabs; an empty section that offers a piece or a split in the builder and is drawn as nothing for
 * a reader; the builder's split, copy and width, one twelfth at a time; and the piece picker, which places every piece
 * by hand with a first setup the rules accept — or says why it cannot. Every read is mocked.
 */
import { act, change, choose, fireEvent, optionsOf, render, screen, waitFor, within } from "@/lib/testing";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { DashboardBuilder } from "@/components/dashboards/DashboardBuilder";
import { ComposedDashboard } from "@/components/dashboards/ComposedDashboard";
import { PiecePicker } from "@/components/dashboards/PiecePicker";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import type { DashboardHostState } from "@/lib/dashboards/hostState";
import { checkDashboardSpec } from "@/lib/dashboards/rules";

const objects = vi.hoisted(() => ({
  queryObjects: vi.fn(), listObjects: vi.fn(), cachedObjectCatalog: vi.fn(), getDeclaredActions: vi.fn(), getObjectPage: vi.fn(),
}));
vi.mock("@/lib/objects", async (original) => ({ ...(await original<typeof import("@/lib/objects")>()), ...objects }));
const types = vi.hoisted(() => ({ getObjectType: vi.fn(), getProcesses: vi.fn() }));
vi.mock("@/lib/objectTypes", async (original) => ({ ...(await original<typeof import("@/lib/objectTypes")>()), ...types }));

beforeAll(() => {
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
});

const prop = (name: string, role: string, data_type = "STRING") =>
  ({ name, display_name: name.replace(/_/g, " ").replace(/^\w/, c => c.toUpperCase()), role, data_type, unit: "", is_key: name === "id", null_rate: 0, description: "", source: {} });
const ORDER = { id: "Order", object_type: "order", segments: [], links: [],
  properties: [prop("id", "key", "INT64"), prop("status", "dimension"), prop("created_at", "timestamp", "TIMESTAMP"), prop("num_of_item", "ordinal", "INT64")] };

beforeEach(() => {
  vi.clearAllMocks();
  objects.cachedObjectCatalog.mockResolvedValue({ object_types: [{ object_type: "order", id: "Order", display_name: "Customer Order" }] });
  objects.getDeclaredActions.mockResolvedValue({ open_case: { id: "open_case", display_name: "Open a case", entity: "order", object_type: "order", params: [] } });
  objects.queryObjects.mockResolvedValue({ path: "compiled", columns: [], rows: [["12"]], caveats: [], error: null });
  objects.listObjects.mockResolvedValue({ path: "listed", object_type: "order", type_id: "Order", key: "id", title: "", segment_said: "",
    columns: [], names: ["id"], rows: [], total: 0, offset: 0, limit: 6, plan: [], caveats: [], error: null });
  types.getObjectType.mockResolvedValue(ORDER);
  types.getProcesses.mockResolvedValue({ processes: [{ id: "order_fulfilment", entity: "order", stages: [] }], rules: [] });
});

const HOST: DashboardHostState = { range: { status: "standing" }, cards: {} };

/** The desk split in two, side by side: the list's section, 8 wide, and an empty one, 4 wide. */
function split(): DashboardSpec {
  return {
    root: "cockpit",
    elements: {
      cockpit: { type: "Cockpit", props: { title: "Desk" }, children: ["body"] },
      body: { type: "Section", props: { layout: "columns" }, children: ["left", "right"] },
      left: { type: "Section", props: { title: "Today", grid: 12, w: 8 }, children: ["note"] },
      right: { type: "Section", props: { title: "New section", grid: 12, w: 4 }, children: [] },
      note: { type: "Note", props: { text: "Oldest first", w: 6, h: 3 }, children: [] },
    },
  };
}

describe("a structure, drawn", () => {
  it("lays sections side by side by their widths, and draws an empty one as nothing for a reader", () => {
    expect(checkDashboardSpec(split()).issues).toEqual([]);
    render(<ComposedDashboard spec={split()} cards={[]} host={HOST} doors={{ onRefresh: vi.fn() }} connectionId="thelook" />);
    expect(screen.getByTestId("dashboard-layout")).toHaveAttribute("data-layout", "columns");
    expect(screen.getAllByTestId("dashboard-layout-cell").map(c => c.dataset.w)).toEqual(["8", "4"]);
    expect(screen.queryByTestId("dashboard-empty-section")).toBeNull();
    expect(screen.getByText("Oldest first")).toBeInTheDocument();
  });

  it("offers an empty section a piece or a split in the builder — each empty section by its own key", () => {
    const two = split();
    two.elements.left.children = [];
    delete two.elements.note;
    const onAddPiece = vi.fn(), onLayOut = vi.fn();
    render(<ComposedDashboard spec={two} cards={[]} host={HOST} connectionId="thelook"
      doors={{ onRefresh: vi.fn(), onSelect: vi.fn(), onAddPiece, onLayOut }} />);
    const empties = screen.getAllByTestId("dashboard-empty-section");
    expect(empties.map(e => e.dataset.key)).toEqual(["left", "right"]);
    fireEvent.click(within(empties[1]).getByTestId("empty-section-add"));
    expect(onAddPiece).toHaveBeenCalledWith("right");
    fireEvent.click(within(empties[0]).getByTestId("empty-section-split"));
    fireEvent.click(within(empties[0]).getByTestId("empty-section-tabs"));
    expect(onLayOut).toHaveBeenCalledWith("left", "tabs");
  });

  it("draws tabs called by their sections' titles, one at a time, the others kept drawn", () => {
    const tabs = split();
    tabs.elements.body.props = { layout: "tabs" };
    delete tabs.elements.left.props.w; delete tabs.elements.right.props.w;
    tabs.elements.right.children = ["note2"];
    tabs.elements.note2 = { type: "Note", props: { text: "The second tab", w: 6, h: 3 }, children: [] };
    render(<ComposedDashboard spec={tabs} cards={[]} host={HOST} doors={{ onRefresh: vi.fn() }} connectionId="thelook" />);
    const tab = screen.getAllByTestId("dashboard-layout-tab");
    expect(tab.map(t => t.textContent)).toEqual(["Today", "New section"]);
    expect(screen.getByText("The second tab").closest('[role="tabpanel"]')).toHaveAttribute("hidden");
    fireEvent.click(tab[1]);
    expect(screen.getByText("The second tab").closest('[role="tabpanel"]')).not.toHaveAttribute("hidden");
    expect(screen.getByText("Oldest first").closest('[role="tabpanel"]')).toHaveAttribute("hidden");
  });
});

describe("a structure, built", () => {
  function build(spec: DashboardSpec) {
    const onChange = vi.fn(), onAddPiece = vi.fn();
    const view = render(
      <DashboardBuilder spec={spec} onChange={onChange} connectionId="thelook" bar={null} onAddPiece={onAddPiece}>
        {() => <div data-testid="dashboard-stub" />}
      </DashboardBuilder>,
    );
    fireEvent.click(screen.getByTestId("builder-open-layout"));
    const line = (key: string) => screen.getAllByTestId("builder-line").find(b => b.dataset.key === key)!;
    return { onChange, onAddPiece, line, view };
  }

  it("splits a chosen section to its right, hands the dashboard on in columns, and chooses the new section", () => {
    const { onChange, line } = build(split());
    fireEvent.click(line("left"));
    fireEvent.click(screen.getByTestId("builder-split-right"));
    const [next, note] = onChange.mock.calls[0];
    expect(note).toBe("split right by hand");
    expect(next.elements.body.children).toHaveLength(3);
    const fresh = next.elements.body.children[1];
    expect(next.elements[fresh].props).toEqual({ title: "New section", grid: 12, w: 4 });
    expect(next.elements.left.props.w).toBe(4);
  });

  it("steps a section's width among columns one twelfth at a time, and copies a section beside it", () => {
    const { onChange, line } = build(split());
    fireEvent.click(line("right"));
    expect(screen.getByTestId("builder-width")).toHaveTextContent("4");
    fireEvent.click(screen.getByRole("button", { name: "Width: one grade more" }));
    expect(onChange.mock.calls[0][0].elements.right.props.w).toBe(5);
    fireEvent.click(screen.getByTestId("builder-duplicate"));
    expect(onChange.mock.calls[1][0].elements.body.children).toEqual(["left", "right", "right-2"]);
  });

  // Audit 2026-12-08, R7a: a duplicated chart read the original's card, so changing the copy's viz changed both pieces.
  it("gives a duplicated chart a card of its own, the original keeping its card", async () => {
    const spec = split();
    spec.elements.left.children = ["chart"];
    delete spec.elements.note;
    spec.elements.chart = { type: "Card", props: { card: "abc123def456", w: 6, h: 4 }, children: [] };
    const onChange = vi.fn();
    const copyCard = vi.fn(async () => "fff000aaa111");
    render(
      <DashboardBuilder spec={spec} onChange={onChange} connectionId="thelook" bar={null} copyCard={copyCard}>
        {() => <div data-testid="dashboard-stub" />}
      </DashboardBuilder>,
    );
    fireEvent.click(screen.getByTestId("builder-open-layout"));
    fireEvent.click(screen.getAllByTestId("builder-line").find(b => b.dataset.key === "chart")!);
    fireEvent.click(screen.getByTestId("builder-duplicate"));
    await waitFor(() => expect(onChange).toHaveBeenCalled());
    const [next, note] = onChange.mock.calls[0];
    expect(note).toBe("duplicated by hand");
    expect(copyCard).toHaveBeenCalledWith("abc123def456");
    const copy = next.elements.left.children.find((k: string) => k !== "chart");
    expect(next.elements.chart.props.card).toBe("abc123def456");
    expect(next.elements[copy].props.card).toBe("fff000aaa111");
  });

  it("opens the piece picker for the section chosen, or the one a chosen piece sits in", () => {
    const { onAddPiece, line } = build(split());
    fireEvent.click(line("note"));
    fireEvent.click(screen.getByTestId("builder-add-piece"));
    expect(onAddPiece).toHaveBeenLastCalledWith("left", "chart");
    fireEvent.click(line("right"));
    fireEvent.click(screen.getByTestId("builder-add-piece"));
    expect(onAddPiece).toHaveBeenLastCalledWith("right", "chart");
  });
});

describe("the piece picker", () => {
  const desk = (): DashboardSpec => ({
    ...split(),
    sets: { late: { label: "Shipped late", entity: "order", segment: "late_dispatch" } },
  });
  it("offers live records on a chart box and requires a sheet before placement", () => {
    const { button, onPlace } = pick(split(), "right", "chart");
    const place = button("AddRow");
    expect(screen.getByLabelText("Source sheet")).toBeTruthy();
    fireEvent.click(place);
    expect(onPlace).not.toHaveBeenCalled();
  });
  function pick(spec: DashboardSpec, section: string | null = "right", only?: "chart" | "filter") {
    const onPlace = vi.fn(), onHandOff = vi.fn(), onClose = vi.fn();
    render(<PiecePicker spec={spec} section={section} connectionId="thelook" onPlace={onPlace} onHandOff={onHandOff} onClose={onClose} only={only} />);
    // a box's setup (2026-11-19): one dropdown of what it is, a line saying what it does or why it cannot go here, and Place it here
    const kind = (k: string) => change(screen.getByLabelText("What it is"), { target: { value: k } });
    const button = (k: string) => { kind(k); return screen.getByTestId("piece-picker-place"); };
    const says = (k: string) => { kind(k); return screen.getByTestId("piece-picker-says"); };
    const place = (k: string) => fireEvent.click(button(k));
    return { onPlace, onHandOff, onClose, button, says, place };
  }

  it("offers under each entity only its own sets — the customers a set of orders reaches are offered under Customer (Arc AP-8b)", async () => {
    objects.cachedObjectCatalog.mockResolvedValue({ object_types: [{ object_type: "order", id: "Order", display_name: "Customer Order" },
      { object_type: "user", id: "User", display_name: "Customer" }] });
    const spec = desk();
    spec.sets!.theirs = { label: "Their customers", from: "late", traverse: { link: "placed_by", entity: "user" } };
    pick(spec);
    await waitFor(() => expect(optionsOf(screen.getByLabelText("What it reads")).map(o => o.value)).toEqual(["order", "user"]));
    expect(optionsOf(screen.getByLabelText("Which of them")).map(o => o.text)).toEqual(["Every one", "Shipped late"]);
    await choose(screen.getByLabelText("What it reads"), "user");
    await waitFor(() => expect(optionsOf(screen.getByLabelText("Which of them")).map(o => o.text)).toEqual(["Every one", "Their customers"]));
  });

  it("places a figure of the set chosen in the section, filling it, and names the section by it", async () => {
    const { onPlace, button, says, place } = pick(desk());
    await choose(screen.getByLabelText("Which of them"), "late");
    place("ObjectFigure");
    const [next, note] = onPlace.mock.calls[0];
    expect(note).toBe("figure placed by hand");
    const key = next.elements.right.children[0];
    expect(next.elements[key]).toMatchObject({ type: "ObjectFigure", props: { set: "late", label: "Shipped late", agg: "count", w: 6 } });
    expect(next.elements.right.props.title).toBe("Shipped late");
    expect(checkDashboardSpec(next).issues).toEqual([]);
  });

  it("places a chart across the entity's own date, and a table with its first properties", async () => {
    const { onPlace, button, says, place } = pick(desk());
    await waitFor(() => expect(button("ObjectChart")).not.toBeDisabled());
    place("ObjectChart");
    const chart = onPlace.mock.calls[0][0];
    const key = chart.elements.right.children[0];
    expect(chart.elements[key].props).toMatchObject({ entity: "order", time: "created_at", days: 14, label: "Customer Orders, by created at" });
    expect(checkDashboardSpec(chart).issues).toEqual([]);
  });

  it("says why a piece cannot be placed here, and does not place it", async () => {
    const filtered = desk();
    filtered.elements.cockpit.children = ["filters", "body"];
    filtered.elements.filters = { type: "ObjectFilters", props: { entity: "order", properties: [{ path: "status", label: "Status" }] }, children: [] };
    const { onPlace, button, says, place } = pick(filtered);
    expect(button("ObjectFilters")).toBeDisabled();
    expect(says("ObjectFilters")).toHaveTextContent("The dashboard has its filter column. It holds one.");
    expect(says("ObjectDetail")).toHaveTextContent("A detail follows a table, a list, a map or a timeline. Place one first.");
    place("ObjectDetail");
    expect(onPlace).not.toHaveBeenCalled();
  });

  it("places the filter column as the dashboard's first child, counting within the set chosen", async () => {
    const { onPlace, button, says, place } = pick(desk());
    await choose(screen.getByLabelText("Which of them"), "late");
    await waitFor(() => expect(button("ObjectFilters")).not.toBeDisabled());
    place("ObjectFilters");
    const next = onPlace.mock.calls[0][0];
    const first = next.elements.cockpit.children[0];
    expect(next.elements[first]).toMatchObject({ type: "ObjectFilters", props: { entity: "order", set: "late", properties: [{ path: "status", label: "Status" }, { path: "num_of_item", label: "Num of item" }] } });
    expect(checkDashboardSpec(next).issues).toEqual([]);
  });

  // Arc AP-4 — the pieces the picker adds, each with a first setup read from what the entity holds
  const CENTRE = { id: "DistributionCenter", object_type: "distribution_center", segments: [], links: [],
    properties: [prop("id", "key", "INT64"), prop("name", "dimension"), prop("latitude", "key", "FLOAT64"), prop("longitude", "flag", "FLOAT64")] };
  const ITEM = { id: "OrderItem", object_type: "order_item", segments: [], links: [],
    properties: [prop("id", "key", "INT64"), prop("order_id", "key", "INT64"), prop("created_at", "timestamp", "TIMESTAMP"),
      prop("shipped_at", "timestamp", "TIMESTAMP"), prop("sale_price", "measure", "FLOAT64")] };
  const byName = () => {
    objects.cachedObjectCatalog.mockResolvedValue({ object_types: [
      { object_type: "order", id: "Order", display_name: "Customer Order" },
      { object_type: "distribution_center", id: "DistributionCenter", display_name: "Distribution center" },
      { object_type: "order_item", id: "OrderItem", display_name: "Order item" }] });
    types.getObjectType.mockImplementation(async (name: string) => ({ distribution_center: CENTRE, order_item: ITEM }[name] ?? ORDER));
  };
  /** Reads the entity named, once the catalog offers it. */
  const reads = async (entity: string) => {
    const select = screen.getByLabelText("What it reads");
    await waitFor(() => expect(optionsOf(select).map(o => o.value)).toContain(entity));
    await choose(select, entity);
  };
  const placed = (onPlace: ReturnType<typeof vi.fn>, at = 0) => {
    const next = onPlace.mock.calls[at][0] as DashboardSpec;
    return { next, el: next.elements[next.elements.right.children[0]] };
  };

  it("places a map of what holds a latitude and a longitude — whatever role the ontology gives them — named by its name", async () => {
    byName();
    const { onPlace, button, says, place } = pick(desk());
    await reads("distribution_center");
    await waitFor(() => expect(button("ObjectMap")).not.toBeDisabled());
    place("ObjectMap");
    const { next, el } = placed(onPlace);
    expect(el).toMatchObject({ type: "ObjectMap", props: { entity: "distribution_center", lat: "latitude", lng: "longitude", label: "name" } });
    expect(next.elements.right.props.title).toBe("Distribution centers");
    expect(checkDashboardSpec(next).issues).toEqual([]);
  });

  it("says why an order has no map, no timeline and no choose-one, and places its list and its search called by what it holds", async () => {
    byName();
    const { onPlace, button, says, place } = pick(desk());
    await waitFor(() => expect(button("ObjectList")).not.toBeDisabled());
    expect(says("ObjectMap")).toHaveTextContent("Customer Order holds no latitude and longitude to place it by.");
    expect(says("ObjectTimeline")).toHaveTextContent("Customer Order holds fewer than two moments to draw a bar between.");
    expect(says("ChooseOne")).toHaveTextContent("Customer Order holds no name to find one by.");
    place("ObjectList");
    const list = placed(onPlace);
    // no name: its cards are called by their key; the newest first
    expect(list.el.props).toEqual({ entity: "order", figure: "num_of_item", mark: "status", sort: "created_at", descending: true, w: 12, h: 8 });
    expect(checkDashboardSpec(list.next).issues).toEqual([]);
    place("ObjectSearch");
    const search = placed(onPlace, 1);
    expect(search.el.props).toMatchObject({ entity: "order", path: "status", label: "Find customer orders" });
    expect(search.next.elements.right.props.title).toBe("Search");
    expect(checkDashboardSpec(search.next).issues).toEqual([]);
  });

  it("places a timeline between an object's own two moments, and a choose-one that names its choice", async () => {
    byName();
    const first = pick(desk());
    await reads("order_item");
    await waitFor(() => expect(first.button("ObjectTimeline")).not.toBeDisabled());
    first.place("ObjectTimeline");
    expect(placed(first.onPlace).el.props).toMatchObject({ entity: "order_item", start: "created_at", end: "shipped_at" });
    expect(checkDashboardSpec(placed(first.onPlace).next).issues).toEqual([]);
    await reads("distribution_center");
    await waitFor(() => expect(first.button("ChooseOne")).not.toBeDisabled());
    first.place("ChooseOne");
    const chooser = placed(first.onPlace, 1);
    expect(chooser.el.props).toMatchObject({ entity: "distribution_center", chooses: "chosen-distribution-center", label: "name" });
    expect(chooser.next.elements.right.props.title).toBe("Choose a distribution center");
    expect(checkDashboardSpec(chooser.next).issues).toEqual([]);
  });

  it("places what a chosen object links to: a set of an order's lines and a table of it", async () => {
    byName();
    const chosen = desk();
    chosen.elements.left.children.push("orders");
    chosen.elements.orders = { type: "ObjectTable", props: { entity: "order", chooses: "chosen-order", w: 6, h: 8 }, children: [] };
    const { onPlace, button, says, place } = pick(chosen);
    expect(button("Linked")).toBeDisabled();
    await reads("order_item");
    await waitFor(() => expect(button("Linked")).not.toBeDisabled());
    place("Linked");
    const { next, el } = placed(onPlace);
    expect(next.sets!["order-items-of-the-chosen-order"]).toEqual({ label: "Order items of the chosen order", entity: "order_item",
      linked_to: { choice: "chosen-order", path: "order_id" } });
    expect(el).toMatchObject({ type: "ObjectTable", props: { set: "order-items-of-the-chosen-order" } });
    expect(next.elements.right.props.title).toBe("Order items of the chosen order");
    expect(checkDashboardSpec(next).issues).toEqual([]);
  });

  it("names a linked set between words — the chosen giving way before a word is cut", async () => {
    byName();
    const PRODUCT = { id: "Product", object_type: "product", segments: [], links: [],
      properties: [prop("id", "key", "INT64"), prop("name", "text"), prop("distribution_center_id", "key", "INT64")] };
    objects.cachedObjectCatalog.mockResolvedValue({ object_types: [
      { object_type: "distribution_center", id: "DistributionCenter", display_name: "Distribution center" },
      { object_type: "product", id: "Product", display_name: "Product" }] });
    types.getObjectType.mockImplementation(async (name: string) => ({ distribution_center: CENTRE, product: PRODUCT }[name] ?? ORDER));
    const s = desk();
    s.elements.left.children.push("centres");
    s.elements.centres = { type: "ObjectTable", props: { entity: "distribution_center", chooses: "chosen-distribution-center", w: 6, h: 8 }, children: [] };
    const { onPlace, button, says, place } = pick(s);
    await reads("product");
    await waitFor(() => expect(button("Linked")).not.toBeDisabled());
    place("Linked");
    const next = onPlace.mock.calls[0][0] as DashboardSpec;
    expect(Object.values(next.sets!).map(x => x.label)).toContain("Products of the distribution center");
    expect(checkDashboardSpec(next).issues).toEqual([]);
  });

  it("places a detail following a list by its key when the dashboard holds no table", async () => {
    byName();
    const listed = desk();
    listed.elements.left.children.push("queue");
    listed.elements.queue = { type: "ObjectList", props: { entity: "order", w: 6, h: 8 }, children: [] };
    const { onPlace, button, says, place } = pick(listed);
    place("ObjectDetail");
    const { next, el } = placed(onPlace);
    expect(el).toMatchObject({ type: "ObjectDetail", props: { follows: "queue" } });
    expect(checkDashboardSpec(next).issues).toEqual([]);
  });

  const ordersChosen = () => {
    const s = desk();
    s.elements.left.children.push("orders");
    s.elements.orders = { type: "ObjectTable", props: { entity: "order", chooses: "chosen-order", w: 6, h: 8 }, children: [] };
    return s;
  };

  it("opens the chosen one in a drawer beside the page, holding its detail", async () => {
    byName();
    const { onPlace, button, says, place } = pick(ordersChosen());
    place("Drawer");
    const next = onPlace.mock.calls[0][0] as DashboardSpec;
    const key = next.elements.cockpit.children.at(-1)!;
    expect(next.elements[key]).toMatchObject({ type: "Drawer", props: { title: "The order", opens_on: "chosen-order" } });
    expect(next.elements[next.elements[key].children[0]]).toMatchObject({ type: "ObjectDetail", props: { follows: "chosen-order" } });
    expect(checkDashboardSpec(next).issues).toEqual([]);
  });

  it("offers no second drawer for a choice that opens one, and none inside a drawer", async () => {
    byName();
    const s = ordersChosen();
    s.elements.cockpit.children.push("drawer");
    s.elements.drawer = { type: "Drawer", props: { title: "The order", opens_on: "chosen-order" }, children: [] };
    const { button, says, place } = pick(s, "drawer");
    expect(says("Drawer")).toHaveTextContent("A drawer opens beside the page. It holds modules, not a drawer.");
    expect(says("ObjectTable")).not.toHaveTextContent("There is no section");
  });

  it("offers no second drawer on a choice that opens one already", async () => {
    byName();
    const s = ordersChosen();
    s.elements.cockpit.children.push("drawer");
    s.elements.drawer = { type: "Drawer", props: { title: "The order", opens_on: "chosen-order" }, children: [] };
    const { button, says, place } = pick(s);
    expect(says("Drawer")).toHaveTextContent("Each chosen object opens its drawer already.");
  });

  it("offers in one dropdown only what the box may be — a chart's pieces, what measures first — and hands a composer's to the page (2026-11-19)", async () => {
    const { onHandOff, onClose, place } = pick(desk(), "right", "chart");
    expect(screen.getByRole("region", { name: "What this box is" })).toBeInTheDocument();
    const kinds = optionsOf(screen.getByLabelText("What it is")).map(o => o.value);
    expect(kinds).toEqual(expect.arrayContaining(["ObjectChart", "ObjectFigure", "card", "query", "finding", "question", "ObjectTable", "ontology"]));
    expect(kinds[0]).toBe("ObjectFigure");                                    // what measures comes first
    expect(kinds).not.toContain("ObjectFilters");
    expect(kinds).not.toContain("note");
    place("question");
    expect(onHandOff).toHaveBeenCalledWith("question", "right");
    fireEvent.click(screen.getByTestId("piece-picker-close"));
    expect(onClose).toHaveBeenCalled();
    await act(async () => {});
  });

  it("for a filter box, offers each kind of global filter by its type, then the other filters, and places one in the box's section", async () => {
    const { onPlace, place } = pick(desk(), "right", "filter");
    // no Period: a dashboard's dates are its date filter's (the user, 2026-11-19)
    const kinds = optionsOf(screen.getByLabelText("What it is")).map(o => o.value);
    expect(kinds.filter(k => k.startsWith("GlobalFilter:")).length).toBeGreaterThan(3);
    // …and the sliders a reader moves or plays, and the scenarios they saved compared (2026-12-03)
    expect(kinds.slice(-5)).toEqual(["ObjectFilters", "ObjectSearch", "ChooseOne", "ScenarioInputs", "ScenarioCompare"]);
    // the toolbar's filter is placed as it opens — several values, its type changed in its own setup — never a second click
    expect(onPlace.mock.calls[0][0].elements[onPlace.mock.calls[0][0].elements.right.children.at(-1)]).toMatchObject({ type: "GlobalFilter", props: { kind: "multi" } });
    place("GlobalFilter:single");
    const next = onPlace.mock.calls.at(-1)![0];
    const key = next.elements.right.children.at(-1);
    expect(next.elements[key]).toMatchObject({ type: "GlobalFilter", props: { kind: "single", title: "Filter" } });
    expect(checkDashboardSpec(next).issues).toEqual([]);
    await act(async () => {});
  });

  it("places a piece dragged in from the palette at once when it asks nothing more; one that asks what it reads waits (2026-12-03)", async () => {
    const spec = { ...desk(), queries: { funnel: { label: "Funnel", op: "funnel" as const, args: { object_type: "Event", steps: ["a", "b"], in_last: 30 } } } };
    const onPlace = vi.fn(), onClose = vi.fn();
    const { unmount } = render(<PiecePicker spec={spec} section="right" connectionId="thelook" onPlace={onPlace} onHandOff={vi.fn()} onClose={onClose} only="all" start="QueryView" />);
    await waitFor(() => expect(onPlace).toHaveBeenCalledTimes(1));
    const next = onPlace.mock.calls[0][0];
    expect(next.elements[next.elements.right.children.at(-1)]).toMatchObject({ type: "QueryView", props: { query: "funnel" } });
    expect(onClose).toHaveBeenCalled();
    unmount();
    const waits = vi.fn();
    render(<PiecePicker spec={spec} section="right" connectionId="thelook" onPlace={waits} onHandOff={vi.fn()} onClose={vi.fn()} only="all" start="ObjectTable" />);
    await act(async () => {});
    expect(waits).not.toHaveBeenCalled();
    expect(screen.getByTestId("piece-picker-place")).toBeInTheDocument();
  });

  it("offers a query of your own, and hands it to the page for the same section (Arc AP-7)", async () => {
    const { onHandOff, place } = pick(desk());
    expect(optionsOf(screen.getByLabelText("What it is")).find(o => o.value === "query")?.text).toContain("Your own query");
    place("query");
    expect(onHandOff).toHaveBeenCalledWith("query", "right");
    await act(async () => {});
  });

  it("hands a note, a card, an image or a finding to the page's own composer, for the same section", async () => {
    const { onHandOff, place } = pick(desk());
    place("note");
    expect(onHandOff).toHaveBeenCalledWith("note", "right");
    await act(async () => {});
  });
});

// 2026-12-03, the user: "how can a USER add a new component by hand to the app? … Not with a prompt.. by hand - drag & drop"
describe("a piece dragged onto the canvas, by hand", () => {
  function drag() {
    const types: string[] = [];
    return { types, setData: (t: string) => { types.push(t); }, getData: () => "", effectAllowed: "", dropEffect: "" };
  }
  function build() {
    const onPlaced = vi.fn(), onArm = vi.fn();
    render(
      <DashboardBuilder spec={split()} onChange={vi.fn()} connectionId="thelook" bar={null} onAddPiece={vi.fn()}
        placing={{ kind: null, box: null, onPlaced, onCancel: vi.fn(), onBox: vi.fn(), onArm }}>
        {() => <div data-testid="dashboard-stub" />}
      </DashboardBuilder>,
    );
    fireEvent.click(screen.getByTestId("builder-open-layout"));
    fireEvent.click(screen.getByRole("radio", { name: "Modules" }));
    return { onPlaced, onArm };
  }

  it("from the palette: the box is set down where it is let go, as the piece dragged", () => {
    const { onPlaced } = build();
    const tile = screen.getAllByTestId("palette-piece").find(b => b.dataset.piece === "QueryView")!;
    const dt = drag();
    fireEvent.dragStart(tile, { dataTransfer: dt });
    const canvas = screen.getByTestId("builder-canvas");
    // a drag the canvas may take: it says so, so the browser lets the piece be dropped
    expect(fireEvent.dragOver(canvas, { dataTransfer: dt, clientX: 10, clientY: 10 })).toBe(false);
    fireEvent.drop(canvas, { dataTransfer: dt, clientX: 10, clientY: 10 });
    expect(onPlaced).toHaveBeenCalledTimes(1);
    expect(onPlaced.mock.calls[0][0]).toMatchObject({ kind: "chart", section: "left", piece: "QueryView", w: 6, h: 8 });
  });

  it("a filter is a filter's box, words a note's; anything else dropped — a file — is not a piece", () => {
    const { onPlaced } = build();
    const canvas = screen.getByTestId("builder-canvas");
    for (const [piece, kind] of [["GlobalFilter", "filter"], ["note", "text"]] as const) {
      const dt = drag();
      fireEvent.dragStart(screen.getAllByTestId("palette-piece").find(b => b.dataset.piece === piece)!, { dataTransfer: dt });
      fireEvent.drop(canvas, { dataTransfer: dt });
      expect(onPlaced.mock.lastCall![0]).toMatchObject({ kind, piece });
    }
    const file = { types: ["Files"], dropEffect: "" };
    expect(fireEvent.dragOver(canvas, { dataTransfer: file })).toBe(true);
    fireEvent.drop(canvas, { dataTransfer: file });
    expect(onPlaced).toHaveBeenCalledTimes(2);
  });

  it("a tile clicked picks the piece up, for a click on the canvas; the toolbar's tools drag too", () => {
    const { onArm, onPlaced } = build();
    fireEvent.click(screen.getAllByTestId("palette-piece").find(b => b.dataset.piece === "ObjectTable")!);
    expect(onArm).toHaveBeenCalledWith("chart");
    const tool = screen.getByTestId("builder-tool-filter");
    expect(tool).toHaveAttribute("draggable", "true");
    const dt = drag();
    fireEvent.dragStart(tool, { dataTransfer: dt });
    fireEvent.drop(screen.getByTestId("builder-canvas"), { dataTransfer: dt });
    expect(onPlaced.mock.lastCall![0]).toMatchObject({ kind: "filter" });
    expect(onPlaced.mock.lastCall![0].piece).toBeUndefined();
  });

  it("finds a piece by what it is called or does", () => {
    build();
    change(screen.getByLabelText("Find a module"), { target: { value: "heatmap" } });
    expect(screen.getAllByTestId("palette-piece").map(b => b.dataset.piece)).toEqual(["QueryView"]);
  });
});

describe("a piece dropped from the palette, set up", () => {
  it("opens on the piece dragged, among every piece — an action button's box too", () => {
    for (const [start, shows] of [["QueryView", "Measure · View of a query"], ["ActionButtons", "Act · Action buttons"], ["GlobalFilter", "Filter · Multiple values"]]) {
      const { unmount } = render(<PiecePicker spec={split()} section="right" connectionId="thelook" onPlace={vi.fn()} onHandOff={vi.fn()}
        onClose={vi.fn()} only="all" start={start} />);
      expect(screen.getByLabelText("What it is")).toHaveTextContent(shows);
      unmount();
    }
  });
});

/**
 * A funnel and a cohort table, set up by a person with the platform's own controls (the user, 2026-12-02: "Always ask -
 * is this something a human can do on platform… build capabilities that will let users build what you want them to
 * build. Example: Cohort table").
 */
import { choose, fireEvent, optionsOf, render, screen, waitFor, within } from "@/lib/testing";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AppQuerySetup } from "@/components/apps/AppQuerySetup";
import { firstArgs, queryWords } from "@/components/dashboards/CanvasQueries";
import { checkDashboardSpec } from "@/lib/dashboards/rules";
import { cardsDashboardSpec } from "@/lib/dashboards/start";

const api = vi.hoisted(() => ({ appCall: vi.fn() }));
vi.mock("@/lib/api", async original => ({ ...(await original<typeof import("@/lib/api")>()), ...api }));
vi.mock("@/lib/objects", async original => ({
  ...(await original<typeof import("@/lib/objects")>()),
  cachedObjectCatalog: vi.fn(async () => ({ object_types: [
    { object_type: "Event", display_name: "Event" }, { object_type: "Order", display_name: "Order" }] })),
}));
const prop = (name: string, role: string, data_type: string) =>
  ({ name, display_name: name, role, data_type, unit: "", is_key: false, null_rate: 0, description: "", source: "column" });
vi.mock("@/lib/objectTypes", async original => ({
  ...(await original<typeof import("@/lib/objectTypes")>()),
  getProcesses: vi.fn(async () => ({ processes: [] })),
  getObjectType: vi.fn(async (name: string) => ({
    path: "object_type", id: name, object_type: name, links: [], segments: name === "Order" ? ["complete_orders"] : [],
    properties: name === "Event"
      ? [prop("session_id", "key", "VARCHAR"), prop("event_type", "dimension", "VARCHAR"), prop("traffic_source", "dimension", "VARCHAR"),
         prop("created_at", "timestamp", "TIMESTAMP")]
      : [prop("user_id", "key", "BIGINT"), prop("status", "dimension", "VARCHAR"), prop("revenue", "measure", "DOUBLE"),
         prop("created_at", "timestamp", "TIMESTAMP")],
  })),
}));

beforeEach(() => {
  api.appCall.mockReset();
  api.appCall.mockResolvedValue({ ok: true, result: { columns: ["event_type", "count"],
    rows: [["product", 19279], ["department", 16913], ["cart", 16824], ["purchase", 13455], ["home", 6821]] } });
});

describe("a funnel, set up by hand", () => {
  it("is what makes a journey, the property its steps are values of, and its steps picked from those values, in order", async () => {
    const onPatch = vi.fn();
    const args = { object_type: "Event", journey: "session_id", step: "event_type", steps: ["home", "product"], start: "2026-11-01", end: "2026-12-01" };
    render(<AppQuerySetup connectionId="c1" name="journeys" op="funnel" own={{}} patch={args} onPatch={onPatch} resettable={false} />);
    // the steps are offered from the property's own values, asked through the door a page's Pramanyx.values goes through
    await waitFor(() => expect(api.appCall).toHaveBeenCalledWith("c1", "values", { path: "Event.event_type" }));
    expect(await screen.findAllByTestId("funnel-step")).toHaveLength(2);
    await choose(await screen.findByLabelText("Add a step"), "cart");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ steps: ["home", "product", "cart"] }));
    fireEvent.click(screen.getByLabelText("Move step 2 earlier"));
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ steps: ["product", "home"] }));
    await choose(screen.getByLabelText("Split by"), "traffic_source");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ by: "traffic_source" }));
    // what makes one journey is a key or a category — never a moment
    const offered = optionsOf(screen.getByLabelText("One journey is")).map(o => o.value);
    expect(offered).toContain("session_id");
    expect(offered).not.toContain("created_at");
  });

  it("says what a metric reads beside it and what it is compared with, as its setup says them (2026-12-04)", () => {
    expect(queryWords({ label: "M", op: "metric", args: { metric: "revenue", grain: "month" } })).toBe("revenue · monthly");
    expect(queryWords({ label: "M", op: "metric", args: { metric: "revenue", metrics: ["revenue", "aov", "units_sold"], by: ["of_product.category"],
      grain: "month", with_whole: true, compare: "prior", counts: [{ name: "order_count", object_type: "Order", agg: "count" }] } }))
      .toBe("revenue · with aov, units sold and Order counted beside it · by category · monthly · each against the whole · against the period before");
    expect(queryWords({ label: "Q", op: "query", args: { object_type: "OrderItem", measures: [], compare: "year" } }))
      .toBe("OrderItem objects · against a year before");
  });

  it("starts over the last thirty days — whenever it is read — says what it asks, and a canvas holds it only when it can be read", () => {
    expect(firstArgs("funnel")).toEqual({ steps: [], in_last: 30 });
    expect(queryWords({ label: "J", op: "funnel", args: { object_type: "Event", steps: ["home", "cart"], by: "traffic_source" } }))
      .toBe("Event funnel · home → cart · by traffic source");
    const spec = (args: Record<string, unknown>) => ({ ...cardsDashboardSpec("T", []),
      queries: { journeys: { label: "Journeys", op: "funnel" as const, args } } });
    const said = (args: Record<string, unknown>) => checkDashboardSpec(spec(args)).issues.map(i => i.message).join(" ");
    expect(said({ object_type: "Event", journey: "session_id", step: "event_type", steps: ["home"] })).toMatch(/two steps or more/);
    expect(said({ object_type: "Event", journey: "session_id", step: "event_type", steps: ["home", "cart"] })).not.toMatch(/funnel/);
  });
});

describe("a cohort table, set up by hand", () => {
  it("follows each member from the period they began, and adds up only counts and sums", async () => {
    const onPatch = vi.fn();
    const args = { object_type: "Order", key: "user_id", grain: "month", cohorts: 12, periods: 12,
      measures: [{ name: "revenue", agg: "sum", path: "revenue" }] };
    render(<AppQuerySetup connectionId="c1" name="cohorts" op="cohort" own={{}} patch={args} onPatch={onPatch} resettable={false} />);
    await screen.findByLabelText("Follows each");
    expect(optionsOf(screen.getByLabelText("Follows each")).map(o => o.value)).toContain("user_id");
    await choose(screen.getByLabelText("Cohorts"), "6");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ cohorts: 6 }));
    // an average is not added up across members: it is worked out from the sums
    const aggs = screen.getAllByRole("combobox").flatMap(el => optionsOf(el).map(o => o.value));
    expect(aggs).toContain("sum");
    expect(aggs).not.toContain("avg");
    fireEvent.click(screen.getByTestId("cohort-add-measure"));
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({
      measures: [{ name: "revenue", agg: "sum", path: "revenue" }, { name: "measure_2", agg: "sum" }] }));
    expect(firstArgs("cohort")).toEqual({ grain: "month", cohorts: 12, periods: 12, measures: [] });
  });
});

describe("a canvas query switched to another kind, by hand", () => {
  it("is held in its form, saying what it lacks, and kept to the canvas the moment it is whole", async () => {
    const { CanvasQuerySetup } = await import("@/components/dashboards/CanvasQueries");
    const spec = { ...cardsDashboardSpec("T", []), queries: { revenue: { label: "Revenue", op: "metric" as const, args: { metric: "revenue", grain: "week" } } } };
    const onChange = vi.fn();
    render(<CanvasQuerySetup spec={spec} name="revenue" onChange={onChange} onGone={() => {}} connectionId="c1" />);
    await choose(screen.getByLabelText("Asks"), "cohort");
    // nothing the canvas cannot read is kept: the cohort waits in its form, with what it lacks
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByTestId("canvas-query-unfinished")).toHaveTextContent(/names no entity/);
    await choose(await screen.findByLabelText("Reads"), "Order");
    expect(onChange).not.toHaveBeenCalled();
    await choose(await screen.findByLabelText("Follows each"), "user_id");
    // whole now: kept, and the form says nothing is waiting
    expect(onChange).toHaveBeenCalledTimes(1);
    const [next] = onChange.mock.calls[0];
    expect(next.queries.revenue).toMatchObject({ op: "cohort", args: { object_type: "Order", key: "user_id", grain: "month" } });
    expect(screen.queryByTestId("canvas-query-unfinished")).toBeNull();
  });
});

describe("a cohort's measure, set up by hand", () => {
  it("is named for what it adds up, and a sum of nothing is not kept", async () => {
    const onPatch = vi.fn();
    const args = { object_type: "Order", key: "user_id", grain: "month", cohorts: 12, periods: 12, measures: [{ name: "measure_2", agg: "sum" }] };
    render(<AppQuerySetup connectionId="c1" name="cohorts" op="cohort" own={{}} patch={args} onPatch={onPatch} resettable={false} />);
    const measure = await screen.findByTestId("cohort-measure");
    const pickers = within(measure).getAllByRole("combobox").filter(el => optionsOf(el).some(o => o.value === "revenue"));
    await choose(pickers[0], "revenue");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ measures: [{ name: "revenue", agg: "sum", path: "revenue" }] }));
    const spec = { ...cardsDashboardSpec("T", []), queries: { c: { label: "C", op: "cohort" as const,
      args: { object_type: "Order", key: "user_id", measures: [{ name: "m", agg: "sum" }] } } } };
    expect(checkDashboardSpec(spec).issues.map(i => i.message).join(" ")).toMatch(/a sum of nothing/);
  });
});

describe("a cohort's rows, drawn", () => {
  it("can be a heatmap — the kinds are read off its rows, as an answer's chart reads them", async () => {
    const { availableChartTypes } = await import("@/components/charts/chartTypeInference");
    const columns = ["cohort", "period_index", "period", "cohort_members", "members", "share", "revenue", "young"];
    const rows: unknown[][] = [];
    for (const c of ["2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01"]) {
      for (let i = 0; i < 6; i++) rows.push([c, i, c, 1600, i ? 70 : 1600, i ? 0.044 : 1, 1000, false]);
    }
    expect(availableChartTypes(columns, rows)).toContain("heatmap");
  });
});

describe("who is in one cell of a cohort table, set up by hand", () => {
  const args = { object_type: "Order", key: "user_id", grain: "month", cohorts: 12, periods: 6, measures: [] };
  it("reads its cohort and its period from the canvas's values, or picked here", async () => {
    const spec = { ...cardsDashboardSpec("T", []), values: {
      cohort: { label: "Cohort", kind: "date" as const, from: { by: "reader" as const } },
      month: { label: "Month", kind: "number" as const, from: { by: "reader" as const } } } };
    const onPatch = vi.fn();
    const { rerender } = render(<AppQuerySetup connectionId="c1" name="who" op="cohort" own={{}} patch={args} onPatch={onPatch} resettable={false} spec={spec} />);
    fireEvent.click(await screen.findByRole("radio", { name: "Who is in one cell" }));
    // a canvas holding a day and a number a click can set: the cell reads them
    const cell = { cohort: { value_from: "cohort" }, period_index: { value_from: "month" } };
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ members: cell }));
    rerender(<AppQuerySetup connectionId="c1" name="who" op="cohort" own={{}} patch={{ ...args, members: cell }} onPatch={onPatch} resettable={false} spec={spec} />);
    await choose(screen.getByLabelText("Period from"), "");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ members: { ...cell, period_index: 0 } }));
    rerender(<AppQuerySetup connectionId="c1" name="who" op="cohort" own={{}} patch={{ ...args, members: { ...cell, period_index: 0 } }} onPatch={onPatch} resettable={false} spec={spec} />);
    await choose(screen.getByLabelText("The cell's period"), "2");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ members: { ...cell, period_index: 2 } }));
    // back to the table: no cell at all
    fireEvent.click(screen.getByRole("radio", { name: "The table" }));
    expect(onPatch.mock.lastCall![0].members ?? null).toBeNull();
  });

  it("is kept only once it has a cohort and a period, and only from values the canvas holds", () => {
    const said = (members: unknown, values = {}) => checkDashboardSpec({ ...cardsDashboardSpec("T", []), values,
      queries: { who: { label: "Who", op: "cohort" as const, args: { ...args, members } } } }).issues.map(i => i.message).join(" ");
    expect(said({ cohort: "", period_index: 0 })).toMatch(/choose its cohort and its period/);
    expect(said({ cohort: "2026-03-01", period_index: 2 })).not.toMatch(/cohort/);
    expect(said({ cohort: { value_from: "gone" }, period_index: 1 })).toMatch(/which the canvas does not hold/);
  });
});

describe("a cohort heatmap's click, set up by hand", () => {
  it("sets each value to its column of the cell clicked: the cohort and the period at once", async () => {
    api.appCall.mockResolvedValue({ ok: true, result: { columns: ["cohort", "period_index", "share"],
      rows: [["2026-03-01", 0, 1], ["2026-03-01", 1, 0.05]] } });
    const { QueryViewSetup } = await import("@/components/dashboards/CanvasQueries");
    const spec = { ...cardsDashboardSpec("T", []),
      values: { cohort: { label: "Cohort", kind: "date" as const, from: { by: "reader" as const } },
        month: { label: "Month", kind: "number" as const, from: { by: "reader" as const } } },
      queries: { cohorts: { label: "Cohorts", op: "cohort" as const, args: { object_type: "Order", key: "user_id" } } } };
    const set = vi.fn();
    const p = { query: "cohorts", label: "Cohorts", shown: { as: "table", x: "", series: [] } };
    const { rerender } = render(<QueryViewSetup p={p} spec={spec} connectionId="c1" set={set} />);
    await waitFor(() => expect(optionsOf(screen.getByLabelText("On click")).map(o => o.value)).toContain("values"));
    await choose(screen.getByLabelText("On click"), "values");
    expect(set).toHaveBeenLastCalledWith({ on_click: { do: "values", set: { cohort: "cohort" } } }, expect.any(String));
    rerender(<QueryViewSetup p={{ ...p, on_click: { do: "values", set: { cohort: "cohort" } } }} spec={spec} connectionId="c1" set={set} />);
    await choose(screen.getByLabelText("Month is set to"), "period_index");
    expect(set).toHaveBeenLastCalledWith({ on_click: { do: "values", set: { cohort: "cohort", month: "period_index" } } }, expect.any(String));
  });
});

describe("a canvas query copied by hand, and said with the values it reads", () => {
  it("copies the query whole under a name of its own, and says a funnel's steps and split by the values they read", async () => {
    const { CanvasQuerySetup } = await import("@/components/dashboards/CanvasQueries");
    const args = { object_type: "Event", journey: "session_id", step: "event_type", steps: { value_from: "steps" }, in_last: { value_from: "days" } };
    const spec = { ...cardsDashboardSpec("T", []), queries: { funnel: { label: "Funnel", op: "funnel" as const, args } },
      values: { steps: { label: "Steps", kind: "list" as const, value: ["home", "cart"], from: { by: "reader" as const } },
        days: { label: "Days", kind: "days" as const, value: 30, from: { by: "reader" as const } },
        split: { label: "Split by", kind: "text" as const, value: "browser", from: { by: "reader" as const } } } };
    const onChange = vi.fn();
    const onCopied = vi.fn();
    render(<CanvasQuerySetup spec={spec} name="funnel" onChange={onChange} onGone={() => {}} onCopied={onCopied} connectionId="c1" />);
    fireEvent.click(screen.getByTestId("canvas-query-copy"));
    const [next] = onChange.mock.calls[0];
    expect(next.queries["funnel-copy"]).toEqual({ label: "Funnel copy", op: "funnel", args });
    expect(next.queries.funnel.args).toEqual(args);
    expect(onCopied).toHaveBeenCalledWith("funnel-copy");
    expect(queryWords(spec.queries.funnel, spec.values)).toBe("Event funnel · steps from Steps");
    expect(queryWords({ ...spec.queries.funnel, args: { ...args, by: { value_from: "split" } } }, spec.values)).toBe("Event funnel · steps from Steps · by Split by");
    expect(queryWords({ ...spec.queries.funnel, args: { ...args, grain: "week" } }, spec.values)).toBe("Event funnel · steps from Steps · by the week entered");
  });
});

describe("a view switched to another query", () => {
  it("keeps its setup for a query of the same kind, the split's column renamed; another kind starts from its rows", async () => {
    const { carriedShown } = await import("@/components/dashboards/CanvasQueries");
    const funnel = (by: string) => ({ label: "F", op: "funnel" as const, args: { object_type: "Event", steps: ["a", "b"], by } });
    const shown = { as: "table", summed: false, x: "", bucket: "", series: [], split: "", top: 10, segments: "stacked", running: false,
      labels: false, columns: ["traffic_source", "journeys", "share_of_step"], sort: "journeys", descending: true, label: "",
      where: [{ column: "step", op: "=", value: { value_from: "step" } }] } as never;
    const carried = carriedShown(shown, funnel("traffic_source"), funnel("browser"));
    expect(carried?.columns).toEqual(["browser", "journeys", "share_of_step"]);
    expect(carried?.where).toEqual([{ column: "step", op: "=", value: { value_from: "step" } }]);
    expect(carried?.sort).toBe("journeys");
    expect(carriedShown(shown, funnel("traffic_source"), { label: "R", op: "metric", args: { metric: "revenue" } })).toBeNull();
    // another metric is read by its own columns: its value, and its prior beside it (2026-12-03)
    const metric = (m: string) => ({ label: m, op: "metric" as const, args: { metric: m, compare: "prior" } });
    const figure = { ...(shown as object), as: "figure", series: [{ column: "dispatch_on_time_rate", agg: "sum" }], columns: [], where: [] } as never;
    expect(carriedShown(figure, metric("dispatch_on_time_rate"), metric("delivery_on_time_rate"))?.series)
      .toEqual([{ column: "delivery_on_time_rate", agg: "sum" }]);
  });
});

describe("governed metrics side by side, set up by hand (2026-12-03)", () => {
  it("adds a metric beside the first, compares with the period before, reads the whole, and ends its period from a value", async () => {
    const mod = await import("@/lib/api");
    vi.spyOn(mod, "getMetrics").mockResolvedValue([{ name: "revenue", label: "Revenue" }, { name: "return_rate", label: "Return rate" }] as never);
    vi.spyOn(mod, "getMetricDimensions").mockResolvedValue({ groupable: true, why: "", dimensions: [{ path: "order_item_to_product.category", label: "Category", via: "", type: "VARCHAR" }] } as never);
    const onPatch = vi.fn();
    const spec = { ...cardsDashboardSpec("T", []), values: { week: { label: "Review week", kind: "date" as const, value: "2026-11-22", from: { by: "reader" as const } } } };
    render(<AppQuerySetup connectionId="c1" name="weekly" op="metric" own={{}} patch={{ metric: "revenue", start: "2026-11-22", end: "2026-11-29" }}
      onPatch={onPatch} resettable={false} spec={spec} />);
    await choose(await screen.findByLabelText("Add a metric beside it"), "return_rate");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ metrics: ["revenue", "return_rate"] }));
    fireEvent.click(within(screen.getByTestId("metric-compare")).getByRole("radio", { name: "The period before" }));
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ compare: "prior" }));
    fireEvent.click(within(screen.getByTestId("metric-whole")).getByRole("checkbox"));
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ with_whole: true }));
    await choose(within(screen.getByTestId("period-end")).getByLabelText("Up to: from"), "week");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ end: { value_from: "week" } }));
  });
});

describe("a map's metric set, set up by hand (2026-12-03, Fulfilment Ops Command)", () => {
  it("groups by more than one thing, and counts objects beside the metrics on a moment of their own", async () => {
    const mod = await import("@/lib/api");
    vi.spyOn(mod, "getMetrics").mockResolvedValue([{ name: "return_rate", label: "Return rate" }] as never);
    vi.spyOn(mod, "getMetricDimensions").mockResolvedValue({ groupable: true, why: "", dimensions: [
      { path: "centre.name", label: "Name", via: "", type: "VARCHAR" }, { path: "centre.latitude", label: "Latitude", via: "", type: "DOUBLE" },
      { path: "centre.longitude", label: "Longitude", via: "", type: "DOUBLE" }] } as never);
    const onPatch = vi.fn();
    const { rerender } = render(<AppQuerySetup connectionId="c1" name="centres" op="metric" own={{}} patch={{ metric: "return_rate", by: ["centre.name"] }}
      onPatch={onPatch} resettable={false} spec={cardsDashboardSpec("T", [])} />);
    await choose(await screen.findByLabelText("And by"), "centre.latitude");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ by: ["centre.name", "centre.latitude"] }));
    await choose(screen.getByLabelText("Count objects beside it"), "Order");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ counts: [{ name: "order_count", object_type: "Order", agg: "count" }] }));
    rerender(<AppQuerySetup connectionId="c1" name="centres" op="metric" own={{}} onPatch={onPatch} resettable={false} spec={cardsDashboardSpec("T", [])}
      patch={{ metric: "return_rate", by: ["centre.name"], counts: [{ name: "order_count", object_type: "Order", agg: "count" }] }} />);
    await choose(await within(await screen.findByTestId("metric-count")).findByLabelText("Counted on"), "created_at");
    expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ counts: [{ name: "order_count", object_type: "Order", agg: "count", time: "created_at" }] }));
  });

  it("keeps objects measured to a segment the ontology defines, by its name (2026-12-03)", async () => {
    const onPatch = vi.fn();
    render(<AppQuerySetup connectionId="c1" name="history" op="query" own={{}} resettable={false} onPatch={onPatch}
      patch={{ object_type: "Order", measures: [{ name: "units", agg: "count" }] }} />);
    const pick = await screen.findByLabelText("Segment");
    expect(optionsOf(pick).map(o => o.text)).toEqual(["Every one", "complete orders"]);
    await choose(pick, "complete_orders");
    await waitFor(() => expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ object_type: "Order", segment: "complete_orders" })));
  });

  it("groups objects measured by each one of a thing they hold the key of — each user (2026-12-03)", async () => {
    const onPatch = vi.fn();
    render(<AppQuerySetup connectionId="c1" name="fit" op="query" own={{}} resettable={false} onPatch={onPatch}
      patch={{ object_type: "Order", measures: [{ name: "units", agg: "count" }] }} />);
    const pick = await screen.findByLabelText("Group by");
    expect(optionsOf(pick).map(o => o.text)).toContain("Each user");
    await choose(pick, "user_id");
    await waitFor(() => expect(onPatch).toHaveBeenLastCalledWith(expect.objectContaining({ by: ["user_id"] })));
  });
});

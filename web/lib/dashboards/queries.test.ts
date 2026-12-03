/**
 * Arc CA, queries and events (the user, 2026-12-02, after Appsmith: "Queries and events first") — a canvas's named
 * queries and its query views, as the rules hold them and as a view asks its query.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { askedArgs } from "@/components/dashboards/QueryViewPiece";
import { checkDashboardSpec } from "@/lib/dashboards/rules";
import { dropQuery, putQuery, queryReaders, type DashboardSpec } from "@/lib/dashboards/edit";

const premise = (): DashboardSpec => JSON.parse(readFileSync(resolve(process.cwd(), "lib/dashboards/premise.fixture.json"), "utf8"));
const REVENUE = { label: "Revenue by category", op: "metric" as const,
  args: { metric: "revenue", by: ["order_item_to_product.category"], grain: "week",
    filters: [{ path: "order_item_to_product.brand", op: "=", value_from: "brand" }] } };

/** The premise with a query, a value it reads, and a view of it in the first section. */
function withView(onClick: unknown = { do: "filter" }): DashboardSpec {
  const s = putQuery(premise(), "revenue", REVENUE);
  s.values = { brand: { label: "Brand", kind: "text", value: "Levi's", from: { by: "reader" } } };
  const section = Object.entries(s.elements).find(([, el]) => el.type === "Section")![0];
  s.elements.view = { type: "QueryView", props: { query: "revenue", label: "Revenue", shown: { as: "bar", x: "category", series: [] },
    ...(onClick ? { on_click: onClick } : {}) }, children: [] };
  s.elements[section].children.push("view");
  return s;
}

const messages = (s: unknown) => checkDashboardSpec(s).issues.map(i => i.message);

describe("a canvas's named queries and its views", () => {
  it("keeps a query, a view of it and its click", () => {
    expect(messages(withView())).toEqual([]);
    expect(messages(withView({ do: "value", value: "brand" }))).toEqual([]);
  });

  it("refuses a view of a query the canvas does not hold, a click on a value or a page it does not hold", () => {
    const s = withView();
    s.elements.view.props.query = "gone";
    expect(messages(s).join(" ")).toContain('draws the query "gone", which the canvas does not hold');
    expect(messages(withView({ do: "value", value: "nope" })).join(" ")).toContain('sets the value "nope", which the canvas does not hold');
    expect(messages(withView({ do: "page", page: "view" })).join(" ")).toContain('opens the page "view", which the canvas does not hold');
  });

  it("refuses a condition that compares with a value the canvas does not hold, and a query that names no metric", () => {
    const s = withView();
    delete s.values;
    expect(messages(s).join(" ")).toContain('compares with the value "brand", which the canvas does not hold');
    const t = putQuery(withView(), "revenue", { ...REVENUE, args: { grain: "week" } });
    expect(messages(t).join(" ")).toContain('The query "revenue" names no metric');
  });

  it("takes a query away only once no view reads it", () => {
    const s = withView();
    expect(queryReaders(s, "revenue")).toEqual(["view"]);
    expect(dropQuery(s, "revenue").queries?.revenue).toBeDefined();
    delete s.elements.view;
    expect(dropQuery(s, "revenue").queries).toBeUndefined();
  });
});

describe("a view asks its query", () => {
  it("with the value a condition reads, and the canvas's filters beside it", () => {
    const focus = [{ table: "products", column: "category", op: "in", values: ["Jeans"] }];
    const { args, waiting } = askedArgs(REVENUE, n => (n === "brand" ? "Levi's" : undefined), focus);
    expect(waiting).toEqual([]);
    expect(args!.filters).toEqual([{ path: "order_item_to_product.brand", op: "=", value: "Levi's" }]);
    expect(args!.focus).toEqual(focus);
  });

  it("leaves a condition out, and says so, while the value it reads has none; a list is asked as one of them", () => {
    const none = askedArgs(REVENUE, () => undefined, []);
    expect(none.args!.filters).toEqual([]);
    expect(none.waiting).toEqual(["brand"]);
    expect("focus" in none.args!).toBe(false);
    const list = askedArgs(REVENUE, () => ["A", "B"], []);
    expect(list.args!.filters).toEqual([{ path: "order_item_to_product.brand", op: "in", values: ["A", "B"] }]);
  });
});

describe("what a drafting model is told of queries", () => {
  it("is taught only when asked, and teaches what the rules accept", async () => {
    const { grammar } = await import("@/lib/dashboards/grammar");
    expect(grammar()).not.toContain("- QueryView:");
    const text = grammar({ queries: true });
    for (const said of ["named queries", "- QueryView:", "on_click", "- CustomApp:", "\"period\" column"]) expect(text).toContain(said);
    // a canvas written as the text says — a query, a view of it with a filter click — is one the rules keep
    expect(messages(withView({ do: "filter" }))).toEqual([]);
  });

  it("waits for a cohort's cell, never asking another one: each value of the cell put in place once chosen", () => {
    const def = { label: "Who", op: "cohort" as const, args: { object_type: "Order", key: "user_id",
      members: { cohort: { value_from: "picked_cohort" }, period_index: { value_from: "picked_month" } } } };
    const none = askedArgs(def, () => undefined, []);
    expect(none.args).toBeNull();
    expect(none.waiting).toEqual(["picked_cohort", "picked_month"]);
    const half = askedArgs(def, n => (n === "picked_cohort" ? "2026-10-01" : undefined), []);
    expect(half.args).toBeNull();
    expect(half.waiting).toEqual(["picked_month"]);
    const both = askedArgs(def, n => (n === "picked_cohort" ? "2026-10-01" : "1"), []);
    expect(both.args!.members).toEqual({ cohort: "2026-10-01", period_index: 1 });
  });
});

describe("a click that sets values, each to a column of what was clicked", () => {
  it("is kept for values the canvas holds, and each value it sets is read by the view", async () => {
    const { readersOf } = await import("@/lib/dashboards/sets");
    const s = withView({ do: "values", set: { brand: "category" } });
    expect(messages(s)).toEqual([]);
    expect(readersOf(s as never, "brand").elements).toContain("view");
    expect(messages(withView({ do: "values", set: { brand: "category", gone: "x" } })).join(" "))
      .toContain('sets the value "gone", which the canvas does not hold');
    expect(messages(withView({ do: "values", set: {} })).length).toBeGreaterThan(0);
  });

  it("reads a heatmap's cell by the grid's own columns, a day as its day; an axis or a legend is no cell", async () => {
    const { rowOf } = await import("@/components/dashboards/QueryViewPiece");
    const cols = ["period_index", "cohort", "share"];
    expect(rowOf({ period_index: 2, cohort: new Date(Date.UTC(2026, 2, 1)), share: 0.05 }, cols))
      .toEqual({ period_index: 2, cohort: "2026-03-01", share: 0.05 });
    expect(rowOf({ period_index: 2, cohort: "2026-03-01", share: 0.05, __extra: 1 }, cols))
      .toEqual({ period_index: 2, cohort: "2026-03-01", share: 0.05 });
    expect(rowOf({ value: "2026-03-01" }, cols)).toBeNull();
    expect(rowOf(null, cols)).toBeNull();
  });
});

describe("a canvas view asks with what each value holds now", () => {
  it("the value itself — never the pieces' answer about it — and nothing while it waits or is read", async () => {
    const { heldNow } = await import("@/components/dashboards/QueryViewPiece");
    const def = { label: "Who", op: "cohort" as const, args: { object_type: "Order", key: "user_id",
      filters: [{ path: "status", op: "=", value_from: "status" }],
      members: { cohort: { value_from: "cohort" }, period_index: { value_from: "month" } } } };
    const now: Record<string, Parameters<typeof heldNow>[0]> = {
      cohort: { value: "2026-06-01" }, month: { value: 1 }, status: { value: "Complete" } };
    const asked = askedArgs(def, n => heldNow(now[n]), []);
    expect(asked.args!.members).toEqual({ cohort: "2026-06-01", period_index: 1 });
    expect(asked.args!.filters).toEqual([{ path: "status", op: "=", value: "Complete" }]);
    now.month = { waiting: "a choice" };
    expect(askedArgs(def, n => heldNow(now[n]), []).waiting).toEqual(["month"]);
    now.month = { reading: true };
    expect(askedArgs(def, n => heldNow(now[n]), []).args).toBeNull();
  });
});

describe("any argument read from a canvas value (2026-12-03, Funnel Studio on a canvas)", () => {
  it("a funnel's steps in the order the value holds them, its days as a number; it waits while one holds nothing", () => {
    const def = { label: "F", op: "funnel" as const, args: { object_type: "Event", journey: "session_id", step: "event_type",
      steps: { value_from: "steps" }, in_last: { value_from: "days" } } };
    const now: Record<string, unknown> = { steps: ["department", "product", "cart"], days: "14" };
    expect(askedArgs(def, n => now[n], []).args).toMatchObject({ steps: ["department", "product", "cart"], in_last: 14 });
    now.steps = "home, cart";
    expect(askedArgs(def, n => now[n], []).args!.steps).toEqual(["home", "cart"]);
    now.days = undefined;
    expect(askedArgs(def, n => now[n], [])).toMatchObject({ args: null, waiting: ["days"] });
    const base = withView();
    const spec = { ...base, queries: { ...base.queries, f: def } };
    expect(messages(spec).join(" ")).toContain('reads the value "steps", which the canvas does not hold');
    spec.values = { ...spec.values, steps: { label: "Steps", kind: "list", value: ["department", "cart"], from: { by: "reader" } }, days: { label: "Days", kind: "days", value: 30, from: { by: "reader" } } };
    expect(messages(spec)).toEqual([]);
  });
});

describe("a view's rows kept by a condition comparing with a canvas value (2026-12-03, Funnel Studio's step breakdown)", () => {
  it("reads a value the canvas holds, is one of the value's readers, and keeps every row while the value holds nothing", async () => {
    const { readersOf } = await import("@/lib/dashboards/sets");
    const { shapeAnswer, typedColumns } = await import("@/lib/dashboards/answerShape");
    const s = withView();
    s.elements.view.props.shown = { as: "table", x: "", series: [], where: [{ column: "category", op: "=", value: { value_from: "brand" } }] };
    expect(messages(s)).toEqual([]);
    expect(readersOf(s as never, "brand").elements).toContain("view");
    const gone = withView();
    gone.elements.view.props.shown = { as: "table", x: "", series: [], where: [{ column: "category", op: "=", value: { value_from: "nope" } }] };
    expect(messages(gone).join(" ")).toContain('is the value "nope", which the canvas does not hold');
    const cols = typedColumns(["category", "n"], [["A", 1], ["B", 2]]);
    const unread = shapeAnswer(cols, [["A", 1], ["B", 2]], { as: "table", columns: [], where: [{ column: "category", op: "=", value: { value_from: "brand" } }] } as never);
    expect(unread.as === "table" && unread.rows.length).toBe(2);
  });
});

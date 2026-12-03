/**
 * A view's "the top N, the rest as Other" is kept where it is offered (2026-12-03: a daily revenue multi-line said top 5
 * and drew all 26 categories) — and a grid's kinds draw every row, as a cohort's grid is every cohort.
 */
import { beforeAll, describe, expect, it, vi } from "vitest";
import { render } from "@/lib/testing";

const drawn = vi.hoisted(() => ({ rows: [] as unknown[][] }));
vi.mock("@/components/Chart", () => ({
  Chart: ({ rows }: { rows: unknown[][] }) => { drawn.rows = rows; return <div data-testid="engine-chart" />; },
}));
beforeAll(() => {
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
  // the result grid is Ant Design's, which measures itself
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {} }));
});

import { QueryViewPiece } from "@/components/dashboards/QueryViewPiece";
import { keepsTop } from "@/lib/dashboards/queryChart";

const CATS = ["Jeans", "Swim", "Shorts", "Socks"];
const answer = {
  columns: ["period", "category", "revenue"],
  rows: CATS.flatMap((c, i) => ["2026-11-22", "2026-11-23"].map(d => [d, c, (4 - i) * 100])),
  byColumn: null, unfollowed: [], said: [], units: {},
};
const shown = { as: "line", summed: false, x: "period", bucket: "", series: [{ column: "revenue", agg: "sum" }], split: "category",
  top: 2, segments: "stacked", running: false, labels: false, columns: [], sort: "", descending: false, label: "" };

const draw = (type: string) => {
  render(<QueryViewPiece label="Daily revenue" answer={answer as never} error="" reading={false} waiting={[]}
    shown={shown as never} viz={{ type } as never} emphasis={null} />);
  return [...new Set(drawn.rows.map(r => r[1]))];
};

describe("a view's top values", () => {
  it("a multi-line keeps the largest two of its split, as chosen", () => {
    expect(draw("multi-line")).toEqual(["Jeans", "Swim"]);
  });

  it("a heatmap keeps every row", () => {
    expect(draw("heatmap")).toEqual(CATS);
  });

  it("is offered only where it is kept", () => {
    expect(keepsTop("multi-line")).toBe(true);
    expect(keepsTop("stacked-bar")).toBe(true);
    expect(keepsTop("heatmap")).toBe(false);
    expect(keepsTop("cohort")).toBe(false);
  });
});

describe("a table's click", () => {
  it("hands over the row clicked — never the one below it (2026-12-03: a click on Swim picked Fashion Hoodies)", () => {
    const picked: unknown[] = [];
    const table = { ...shown, as: "table", columns: ["category", "revenue"], sort: "", split: "" };
    const rows = { columns: ["category", "revenue"], rows: [["Swim", 9627], ["Fashion Hoodies", 8569], ["Tops & Tees", 7173]],
      byColumn: null, unfollowed: [], said: [], units: {} };
    const { container } = render(<QueryViewPiece label="Consider promoting" answer={rows as never} error="" reading={false} waiting={[]}
      shown={table as never} viz={{} as never} emphasis={null} onClick={v => picked.push(v)} />);
    const swim = [...container.querySelectorAll("tbody td")].find(td => td.textContent?.trim() === "Swim")!;
    swim.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    const tops = [...container.querySelectorAll("tbody td")].find(td => td.textContent?.trim() === "Tops & Tees")!;
    tops.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(picked).toEqual(["Swim", "Tops & Tees"]);
  });
});

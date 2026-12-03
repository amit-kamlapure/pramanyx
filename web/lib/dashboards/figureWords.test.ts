import { describe, expect, it } from "vitest";

import { shapeAnswer, typedColumns } from "@/lib/dashboards/answerShape";
import { figureWords } from "@/lib/dashboards/figureText";
import { QUERY_DEFAULT } from "@/lib/dashboards/queryShown";

const FIG = { ...QUERY_DEFAULT, as: "figure" as const, summed: false, series: [{ column: "units_sold", agg: "sum" as const }] };

describe("a figure (2026-12-02, the user: \"Two different Figure modules on the same app?\")", () => {
  it("reads a series over time at its latest period, beside the one before — never its first row", () => {
    const rows = [["2026-11-22", 3536], ["2026-11-08", 1725], ["2026-11-15", 2337]];
    const shaped = shapeAnswer(typedColumns(["period", "units_sold"], rows), rows, FIG);
    expect(shaped).toMatchObject({ as: "figure", value: 3536, label: "Units Sold", prior: { value: 2337, period: "week" }, said: [] });
  });

  it("writes its change on the period before and that period's value", () => {
    expect(figureWords({ value: 3536, prior: { value: 2337, period: "week" } })).toEqual({ value: "3,536", sub: "+51.3% · Prior week 2,337" });
    expect(figureWords({ value: 211, prior: { value: 240, period: "week" } }).sub).toBe("−12.1% · Prior week 240");
    expect(figureWords({ value: 5 }).sub).toBe("");
    // a share moves in points, never a percent of a percent
    expect(figureWords({ value: 0.099, format: "percent", prior: { value: 0.081, period: "week" } }).sub).toBe("+1.8 pts · Prior week 8.1%");
  });

  it("reads no series when a period repeats (the answer is split by something else): its first row, said", () => {
    const rows = [["2026-11-22", "web", 30], ["2026-11-15", "web", 20], ["2026-11-15", "store", 5]];
    const shaped = shapeAnswer(typedColumns(["period", "channel", "units_sold"], rows), rows, FIG);
    expect(shaped).toMatchObject({ value: 30, said: ["The answer returns more than one row; the figure is its first."] });
    expect("prior" in shaped && shaped.prior).toBeFalsy();
  });

  it("still says it when an undated answer returns more than one row", () => {
    const rows = [["a", 1], ["b", 2]];
    const shaped = shapeAnswer(typedColumns(["k", "units_sold"], rows), rows, FIG);
    expect(shaped).toMatchObject({ value: 1, said: ["The answer returns more than one row; the figure is its first."] });
  });

  it("writes a metric's own unit as the platform does everywhere: \"$\" in money, \"ratio\" as a share", () => {
    const rows = [["2026-11-15", 117387.94], ["2026-11-22", 179911.09]];
    const cols = typedColumns(["period", "revenue"], rows);
    const money = { ...FIG, series: [{ column: "revenue", agg: "sum" as const }] };
    expect(shapeAnswer(cols, rows, money, { units: { revenue: "$" } })).toMatchObject({ format: "money", value: 179911.09 });
    expect(shapeAnswer(cols, rows, money, { units: { revenue: "ratio" } })).toMatchObject({ format: "percent" });
    expect(shapeAnswer(cols, rows, money, { units: { revenue: "currency:USD" } })).toMatchObject({ format: "money" });
    expect(shapeAnswer(cols, rows, money)).not.toHaveProperty("format");
  });
});

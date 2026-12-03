/**
 * A view's worked-out columns (2026-12-03, Fulfilment Ops Command on a canvas): an order's wait as of the day after the
 * period's last, and a day's hourly rows kept up to the hour a replay has reached.
 */
import { describe, expect, it } from "vitest";

import { shapeAnswer, typedColumns } from "@/lib/dashboards/answerShape";
import { QUERY_DEFAULT } from "@/lib/dashboards/queryShown";
import { momentOf, withWorked, workedColumns } from "@/lib/dashboards/worked";
import type { QueryShown } from "@/lib/api";

describe("a worked column", () => {
  it("reads a moment however a row writes it", () => {
    const t = Date.UTC(2026, 10, 20, 5, 13);
    expect(momentOf("2026-11-20 05:13:00+00:00")).toBe(t);
    expect(momentOf("2026-11-20 05:13:00+00")).toBe(t);
    expect(momentOf("2026-11-20T05:13:00Z")).toBe(t);
    expect(momentOf("2026-11-20")).toBe(Date.UTC(2026, 10, 20));
    expect(momentOf("")).toBeNull();
    expect(momentOf("soon")).toBeNull();
  });

  it("counts the days from a date up to a day, and leaves a row with no date empty", () => {
    const out = withWorked(["order_id", "created_at"], [[1, "2026-11-29 12:00:00+00:00"], [2, null]],
      [{ name: "days_waited", op: "days_since", column: "created_at", to: "2026-12-02" }]);
    expect(out.names).toEqual(["order_id", "created_at", "days_waited"]);
    expect(out.rows).toEqual([[1, "2026-11-29 12:00:00+00:00", 2.5], [2, null, null]]);
  });

  it("is the hour of a time, and a number column", () => {
    const out = withWorked(["period", "orders"], [["2026-11-20 05:00:00+00:00", 3]], [{ name: "hour", op: "hour_of", column: "period" }]);
    expect(out.rows[0][2]).toBe(5);
    expect(workedColumns([{ name: "period", type: "TIMESTAMP" }], [{ name: "hour", op: "hour_of", column: "period" }]))
      .toEqual([{ name: "period", type: "TIMESTAMP" }, { name: "hour", type: "DOUBLE" }]);
  });

  it("is never one the answer already has, nor of a column it has not", () => {
    const out = withWorked(["period"], [["2026-11-20"]], [{ name: "period", op: "hour_of", column: "period" },
      { name: "h", op: "hour_of", column: "missing" }]);
    expect(out.names).toEqual(["period"]);
  });
});

describe("a view reads its worked columns as any column", () => {
  const shown = (patch: Partial<QueryShown>): QueryShown => ({ ...QUERY_DEFAULT, ...patch } as QueryShown);

  it("adds up a day's hourly rows up to the hour reached — placed so far", () => {
    const rows = [["2026-11-20 00:00:00+00:00", 4], ["2026-11-20 05:00:00+00:00", 6], ["2026-11-20 09:00:00+00:00", 9]];
    const typed = typedColumns(["period", "orders"], rows);
    const f = shapeAnswer(typed, rows, shown({ as: "figure", series: [{ column: "orders", agg: "sum" }], from: "sum",
      worked: [{ name: "hour", op: "hour_of", column: "period" }], where: [{ column: "hour", op: "<=", value: 5 }] }));
    expect(f).toMatchObject({ as: "figure", value: 10 });
  });

  it("sorts a backlog by how long each order has waited, and shows the wait", () => {
    const rows = [[7, "2026-11-30 00:00:00+00:00"], [8, "2026-11-25 00:00:00+00:00"]];
    const typed = typedColumns(["order_id", "created_at"], rows);
    const t = shapeAnswer(typed, rows, shown({ as: "table", columns: ["order_id", "days_waited"], sort: "days_waited", descending: true,
      worked: [{ name: "days_waited", op: "days_since", column: "created_at", to: "2026-12-02" }] }));
    expect((t as { rows: unknown[][] }).rows).toEqual([[8, 7], [7, 2]]);
  });
});

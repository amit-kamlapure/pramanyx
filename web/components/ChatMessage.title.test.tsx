// @vitest-environment jsdom
/**
 * The title over an answer's rows: a grain word ("Daily", "Monthly") only over rows that are a series in time — the date
 * column decided by the shared classifier, never by a name's ending alone.
 */
import { describe, expect, it } from "vitest";

import { inferSourceTitle } from "./ChatMessage";

describe("inferSourceTitle", () => {
  it("names both measures in a source containing counts and prices", () => {
    expect(inferSourceTitle(["status", "item_count", "average_sale_price"], [["Returned", 60, 31.67]]))
      .toBe("Item Count & Average Sale Price by Status");
  });
  it("calls a count named like a date a count, not a day (a sheet's breakdown by status, 2026-10-27)", () => {
    const columns = ["order_status", "orders_without_carrier_date"];
    const rows = [["shipped", 1107], ["canceled", 550], ["invoiced", 314]];
    expect(inferSourceTitle(columns, rows)).toBe("Orders Without Carrier Date by Order Status");
  });

  it("still names the grain over a series of days", () => {
    const columns = ["order_date", "orders"];
    const rows = [["2018-08-01", 120], ["2018-08-02", 131], ["2018-08-03", 118]];
    expect(inferSourceTitle(columns, rows)).toBe("Daily Orders");
  });

  it("names no grain over two periods compared (the deep-analysis audit, 2026-12-10: \"Daily Total by Segment\")", () => {
    const columns = ["period_start", "segment", "total"];
    const rows = [["2026-06-11", "paid_social", 41000], ["2026-09-10", "paid_social", 82500],
                  ["2026-06-11", "organic", 30100], ["2026-09-10", "organic", 2700]];
    expect(inferSourceTitle(columns, rows)).toBe("Total by Segment");
  });
});

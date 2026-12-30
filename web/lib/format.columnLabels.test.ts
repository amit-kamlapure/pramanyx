import { expect, it } from "vitest";
import { cleanLabel } from "./format";
import { comparisonChart } from "./answerCharts";

it("retains role names and currency codes without uppercasing ordinary endings", () => {
  expect(["starting_team_eur", "closing_balance_gbp", "total_inr", "amount_chf", "entrepreneur"].map(cleanLabel))
    .toEqual(["Starting Team EUR", "Closing Balance GBP", "Total INR", "Amount CHF", "Entrepreneur"]);
});

it("preserves signed chart selection with named allocation columns", () => {
  const grid = {
    columns: ["team", "starting_retained_gbp", "ending_retained_gbp", "incoming_retained_gbp",
      "outgoing_retained_gbp", "net_change_gbp", "eligible_invoice_count"],
    rows: [["Sales", 20, 17, 1, 4, -3, null], ["Legal", 2, 5, 4, 1, 3, null], ["Total", 22, 22, 5, 5, 0, 4]],
  };
  expect(comparisonChart(grid)).toMatchObject({
    chartType: "bar", columns: ["team", "net_change_gbp"], rows: [["Sales", -3], ["Legal", 3]],
  });
});

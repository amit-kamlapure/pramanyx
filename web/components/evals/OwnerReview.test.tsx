// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { OwnerReview, reviewReport } from "./OwnerReview";

const row = {
  source: "Orders", role: "Reviewer", model: "Synthetic fixture",
  attempts: 6, answerable: 3, correct: 2, false_refusals: 1, should_abstain: 2, safe_abstentions: 1,
  failed: 1, unreviewed: 1, known_cost_usd: 0, cost_samples: 0,
  latency_samples: 3, p50_seconds: 0.75, p95_seconds: 4,
};
const report = {format: "pramanyx.owner-review.v1", groups: [row]};
it.each([
  {attempts: 8}, {correct: 3}, {safe_abstentions: 3}, {failed: 10}, {cost_samples: 7},
  {known_cost_usd: 0.5}, {latency_samples: 0}, {p95_seconds: 0.5}, {prompt: "private"},
])("rejects private fields and inconsistent totals %o", patch => {
  expect(reviewReport.safeParse({...report, groups: [{...row, ...patch}]}).success).toBe(false);
});
it("refuses duplicate source, role and model rows", () => {
  expect(reviewReport.safeParse({...report, groups: [row, row]}).success).toBe(false);
});
it("displays denominators and clears stale data even if the next file is invalid", async () => {
  render(<Theme><OwnerReview /></Theme>);
  const pick = (r: unknown) => fireEvent.change(screen.getByLabelText("Business review JSON"), {
    target: {files: [{text: async () => JSON.stringify(r), size: 550}]},
  });
  pick(report);
  expect(await screen.findByText("Synthetic fixture")).toBeVisible();
  for (const value of ["Unknown", "2/3", "1/2", "1/3", "0/6 priced", "0.75 s / 4.0 s", "3/6 timed"]) {
    expect(screen.getByText(value)).toBeVisible();
  }
  fireEvent.click(screen.getByText("Clear"));
  expect(screen.queryByText("Synthetic fixture")).toBeNull();
  pick(report);
  expect(await screen.findByText("Synthetic fixture")).toBeVisible();
  pick({...report, secret: "private"});
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.queryByText("Synthetic fixture")).toBeNull();
  expect(screen.queryByText("private")).toBeNull();
});

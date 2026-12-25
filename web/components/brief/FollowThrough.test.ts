import { expect, it } from "vitest";
import type { Decision } from "@/lib/record";
import { priorities } from "./FollowThrough";

const decision = (id: string, patch: Partial<Decision>): Decision => ({
  id, owner: "someone", question: "", chosen: "", objective: "", review_on: "", decided_at: "2026-10-01", ...patch,
} as Decision);

it("prioritises overdue team commitments while retaining personal outcomes and avoiding unrelated decisions", () => {
  const rows = [
    decision("unrelated", { owner: "group:finance" }),
    decision("superseded", { owner: "Alex", superseded_by: "later" }),
    decision("outcome", { owner: "user:Alex", outcome_verdict: "worse" }),
    decision("watched", { objective: "Reduce refund rate" }),
    decision("direct", { owner: "user:colleague@example.com" }),
    decision("review", { owner: "group:operations", review_on: "2026-12-24" }),
  ];
  const result = priorities(rows, "alex", "Operations", ["Refund rate"], "2026-12-25", ["colleague@example.com"]);
  expect(result.map(r => r.d.id)).toEqual(["review", "watched", "direct", "outcome"]);
  expect(result[0].due).toBe(true);
  expect(result[3].closed).toBe(true);
});

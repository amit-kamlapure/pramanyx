// @vitest-environment jsdom
/**
 * A finished turn has no step in hand (the Data Canvas, 2026-12-01: "the answer is given and yet the thinking step shows
 * that it's running.. how intelligent!"). A conversation's answer, or a turn read back after a refresh, carries no route
 * frame, so its route step never left "Classifying question…" — under "Completed in 29.2s".
 */
import { describe, expect, it } from "vitest";

import { ThinkingTrace, deriveSteps, latestThought, turnToTraceState } from "@/components/ThinkingTrace";
import type { ChatTurn } from "@/lib/chatTurn";
import { render, screen } from "@/lib/testing";

const NO_ROUTE = { phases: [], route: null, deepReport: null, queryMode: null, columns: [] } as unknown as ChatTurn;

describe("a finished turn's trace", () => {
  it("shows no step still running once the answer is given", () => {
    render(<ThinkingTrace state={turnToTraceState(NO_ROUTE, false)} />);
    expect(screen.queryByText(/Classifying question/)).toBeNull();
    expect(latestThought(turnToTraceState(NO_ROUTE, false))).not.toBe("Classifying question…");
  });

  it("still says it is classifying while the turn runs and nothing is decided", () => {
    expect(latestThought(turnToTraceState(NO_ROUTE, true))).toBe("Classifying question…");
  });

  it("closes a step left running as done, and as failed when the turn failed", () => {
    const direct = { ...turnToTraceState({ ...NO_ROUTE, queryMode: "direct" } as unknown as ChatTurn, false), queriesExecuted: 0 };
    expect(deriveSteps(direct).filter(s => s.status === "running")).toEqual([]);
    expect(deriveSteps({ ...direct, status: "error", error: "the query failed" }).find(s => s.id === "query")?.status)
      .toBe("error");
  });
});

// @vitest-environment jsdom
/**
 * The answer pairs (2026-11-30): each door's headline beside the plain model's, each quick question's figure followed
 * run to run — held, moved with the data, or moved — and a run only on a person's click, saying it is real answers.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { AnswerPairsPanel } from "@/components/evals/AnswerPairsPanel";
import type { KindsEvals } from "@/lib/kindsEvals";
import { fireEvent, render, screen, waitFor } from "@/lib/testing";

const ok = (door: string, headline: string, s: number) => ({ door, ran: true, headline, duration_ms: s * 1000 });

const EVALS: KindsEvals = {
  suite: { id: "s1" },
  has_case_set: true,
  running: false,
  cases: [{ id: "a", question: "How many orders were placed in the last 30 days?", kind: "figure", follow_up: "" }],
  latest: {
    run: { id: "r2", status: "succeeded", started_at: "2026-11-30T10:00:00Z", finished_at: "2026-11-30T11:00:00Z" },
    questions: [{
      case_id: "a", kind: "figure", question: "How many orders were placed in the last 30 days?",
      answers: { web: ok("web", "9,938 orders were placed.", 23), coworker: ok("coworker", "9,938 orders.", 25),
                 agent: { door: "agent", ran: false, error: "the agent is paused", headline: "" } },
      baseline: ok("baseline", "9,938 orders.", 8),
    }],
  },
  over_time: [
    { question: "How many orders were placed in the last 30 days?", kind: "figure", doors: {
      web: { values: [{ run: "r1", at: "", value: 9715 }, { run: "r2", at: "", value: 9938 }], steps: ["with_data"], held: true },
      coworker: { values: [{ run: "r1", at: "", value: 9938 }, { run: "r2", at: "", value: 10060 }], steps: ["moved"], held: false },
    } },
  ],
};

function serve() {
  const calls: { url: string; method: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.endsWith("/run")) return new Response(JSON.stringify({ run_id: "r3" }));
    return new Response(JSON.stringify(EVALS));
  }));
  return calls;
}

afterEach(() => { vi.unstubAllGlobals(); });

describe("the answer pairs", () => {
  it("shows each door's headline beside the plain model's, with a failed door said", async () => {
    serve();
    render(<AnswerPairsPanel connId="c1" />);
    const [q] = await screen.findAllByTestId("answer-pairs-question");
    expect(q).toHaveTextContent("Ask panel · 23 s9,938 orders were placed.");
    expect(q).toHaveTextContent("Plain model · 8 s9,938 orders.");
    expect(q).toHaveTextContent("Failed: the agent is paused");
  });

  it("says a figure that moved with the data apart from one that moved on its own", async () => {
    serve();
    render(<AnswerPairsPanel connId="c1" />);
    const [row] = await screen.findAllByTestId("answer-pairs-over-time-row");
    expect(row).toHaveTextContent("Ask panelMoved with the data9,715 → 9,938");
    expect(row).toHaveTextContent("CoworkerMoved9,938 → 10,060");
    expect(screen.getByTestId("answer-pairs-over-time")).toHaveTextContent("1 moved on its own");
  });

  it("asks only on a click, at three doors and of the plain model", async () => {
    const calls = serve();
    render(<AnswerPairsPanel connId="c1" />);
    await screen.findAllByTestId("answer-pairs-question");
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
    expect(screen.getByText(/4 model-backed answers/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Ask 1/ }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual(
      { limit: 10, doors: ["web", "coworker", "agent"], baseline: true }));
  });
});

// @vitest-environment jsdom
/**
 * The metric engine on the Evals page: always on (the user, 2026-11-30: "the engine must be a default with no option to
 * turn it off"), measured here question by question, a measurement only on a click, its cost said. A measurement kept
 * before that day (each question without the engine and with it) is read as its answers with it.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { MetricBarCard } from "@/components/evals/MetricBarCard";
import { fireEvent, render, screen, waitFor } from "@/lib/testing";

const BAR = {
  connection: "c1", running: false,
  questions: [{ id: "q1", question: "Revenue by category?" }, { id: "q2", question: "Orders by country?" }],
  verdict: { connection: "c1", cases: 2, passed: 1, at: "2026-11-30T10:00:00Z", rows: [
    { id: "q1", question: "Revenue by category?", passed: false, why: "not the reference's rows (26 against 26)" },
    { id: "q2", question: "Orders by country?", passed: true, why: "matched the reference" },
  ] },
};

afterEach(() => vi.unstubAllGlobals());

describe("the metric engine's measurement", () => {
  it("says it is always on, says each answer, and measures only on a click", async () => {
    const posts: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if ((init?.method ?? "GET") === "POST") { posts.push(String(url)); return new Response(JSON.stringify({ started: true, questions: 2 })); }
      return new Response(JSON.stringify(BAR));
    }));
    render(<MetricBarCard connId="c1" />);
    expect(await screen.findByTestId("metric-bar-verdict")).toHaveTextContent("1 of 2 right");
    expect(screen.getByTestId("metric-bar")).toHaveTextContent("Always on");
    expect(screen.getAllByTestId("metric-bar-row")[0]).toHaveTextContent(
      "Revenue by category?Not right — not the reference's rows (26 against 26)");
    expect(screen.getAllByTestId("metric-bar-row")[1]).toHaveTextContent("Orders by country?Right");
    expect(screen.getByText("2 model-backed answers: one a question")).toBeTruthy();
    expect(posts).toEqual([]);
    fireEvent.click(screen.getByTestId("metric-bar-run"));
    await waitFor(() => expect(posts).toEqual([expect.stringContaining("/evals/metric-bar/c1/run")]));
  });

  it("reads a measurement kept before the engine was always on as its answers with it", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ ...BAR, offered: false,
      verdict: { connection: "c1", cases: 9, with_tool: 7, without_tool: 7, used: 0, met: false, at: "2026-11-26T10:00:00Z",
        rows: [{ id: "q1", question: "Revenue by category?", without: { passed: true, why: "matched the reference" },
          with: { passed: false, why: "not the reference's rows (1 against 5)" } }] } }))));
    render(<MetricBarCard connId="c1" />);
    expect(await screen.findByTestId("metric-bar-verdict")).toHaveTextContent("7 of 9 right");
    expect(screen.getAllByTestId("metric-bar-row")[0]).toHaveTextContent("Not right — not the reference's rows (1 against 5)");
  });

  it("says when there is nothing to measure on", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ ...BAR, questions: [], verdict: null }))));
    render(<MetricBarCard connId="c1" />);
    expect(await screen.findByText(/no golden metric-by-dimension questions/)).toBeTruthy();
  });
});

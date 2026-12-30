// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { render, fireEvent, screen, waitFor } from "@/lib/testing";
import { traceForRun, type TraceDetail } from "@/lib/api";
import { TracePrompts } from "./TracePrompts";

afterEach(() => vi.unstubAllGlobals());
const question = "Compare months";
const run = { trace_id: "one", question, conn_id: "warehouse", events: [
  { kind: "llm_call", seq: 1, content_captured: true, prompt_tokens: 3000, completion_tokens: 51,
    total_tokens: 3051, payload: { capture_format: "responses", system_prompt: "x".repeat(9000) + "end-of-system",
      caller: "pramanyx.agent.tool_loop:<lambda>",
      user_prompt: JSON.stringify({ input: [{ role: "user", content: question }], tools: [{ name: "run_sql" }] }),
      response: JSON.stringify({ tool_calls: [{ function: { name: "run_sql", arguments: "SELECT 1" } }] }) } },
  { kind: "tool_call", seq: 2 },
  { kind: "llm_call", seq: 3, prompt_tokens: 20, completion_tokens: 4, total_tokens: 24 },
] } as unknown as TraceDetail;

it("preserves long instructions and tool arguments and only enables scoped capture on demand", async () => {
  let active = false;
  const fetcher = vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "POST") active = true;
    if (init.method === "DELETE") active = false;
    return Response.json({ scope: "question", active, remaining: 20 });
  });
  vi.stubGlobal("fetch", fetcher);
  render(<TracePrompts run={run} />);
  expect(screen.getByText("3,075 tokens")).toBeTruthy();
  expect(screen.getByText(/1 of 2 calls captured/)).toBeTruthy();
  fireEvent.click(screen.getByText(/1. Analyst · run_sql/));
  expect(screen.getByText(/end-of-system$/)).toBeVisible();
  expect(screen.getByText(/SELECT 1/)).toBeVisible();
  expect(screen.getByText(question)).toBeVisible();
  fireEvent.click(await screen.findByText("Capture next matching run"));
  await waitFor(() => expect(screen.getByText("Stop capture")).toBeTruthy());
  const writes = fetcher.mock.calls.filter(([, opts]) => opts.method === "POST");
  expect(writes).toHaveLength(1);
  expect(JSON.parse(String(writes[0][1].body))).toMatchObject({ question, conn_id: "warehouse" });
  fireEvent.click(screen.getByText("Stop capture"));
  await screen.findByText("Capture next matching run");
  expect(fetcher.mock.calls.some(([url, opts]) => opts.method === "DELETE" && url.endsWith("question_only=true"))).toBe(true);
});

it("never offers global capture on an older server and marks clipped or masked text", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ active: false })));
  render(<TracePrompts run={{ ...run, events: [{ ...run.events[0], credentials_masked: 1,
    payload: { response: "{", response_truncated: true, capture_format: "responses" } }] }} />);
  await screen.findByText(/Restart the updated API/);
  expect(screen.getByText(/Capture truncated/)).toBeTruthy();
  expect(screen.getByText(/Credentials have been masked/)).toBeTruthy();
  expect(screen.queryByText("Capture next matching run")).toBeNull();
});

it("matches the prior identical question on the same connection without reading its payload", async () => {
  const before = { trace_id: "baseline", started: "2026-10-01", conn_id: run.conn_id, question, ok: true,
    llm_calls: 6, prompt_tokens: 5700, completion_tokens: 450, total_tokens: 6150 };
  const after = { ...run, ok: true, events: run.events.map(e => ({ ...e, at: "2026-12-01" })) };
  const fetcher = vi.fn(async (url: string) => url.includes("/traces?")
    ? Response.json({ traces: [{ ...before, question: "Other" }, { ...before, started: "2027-02-01" },
      { ...before, conn_id: "another" }, { ...before, user_id: "someone" }, before] })
    : Response.json({ scope: "question", active: false }));
  vi.stubGlobal("fetch", fetcher);
  render(<TracePrompts run={after} />);
  expect(await screen.findByText("3,075 fewer tokens (50.0%)")).toBeVisible();
  expect(screen.getByText("Before · baseline")).toBeVisible();
  expect(screen.getByText("After · one")).toBeVisible();
  expect(fetcher.mock.calls.every(([url]) => !url.includes("/traces/"))).toBe(true);
});

it("shows real elapsed time and zero usage only for a verified query without model calls", async () => {
  const before = { trace_id: "baseline", started: "2026-10-01", conn_id: run.conn_id, question, ok: true,
    llm_calls: 1, prompt_tokens: 1300, completion_tokens: 200, total_tokens: 1500, duration_ms: 18000, model_ms: 9000, before_intake_ms: 6000 };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url.includes("/traces?")
    ? Response.json({ traces: [before] }) : Response.json({ scope: "question", active: false })));
  const after = { ...run, ok: true, duration_ms: 4500, events: [
    { at: "2026-12-01", kind: "tool_call_result", name: "sql.execute", ok: true, duration_ms: 112 },
    { at: "2026-12-01", kind: "tool_call", name: "ask.analyst", ok: true, payload: { checked_comparison: true } },
  ], timeline: { nodes: [{ name: "ada_intake", offset_ms: 1700 }] } } as unknown as TraceDetail;
  const { rerender } = render(<TracePrompts run={after} />);
  expect(await screen.findByText("1,500 fewer tokens (100.0%)")).toBeVisible();
  expect(screen.getByText("13.5s faster (75.0%)")).toBeVisible();
  expect(screen.getByText("4.5s")).toBeVisible();
  expect(screen.getByText("Before intake 6s → 1.7s")).toBeVisible();
  expect(screen.getByText("Model 9s → 0ms")).toBeVisible();
  expect(screen.getByText(/No model prompt was sent/)).toBeVisible();
  rerender(<TracePrompts run={{ ...after, events: after.events.slice(0, 1) }} />);
  expect(await screen.findByText("Usage is incomplete for this comparison.")).toBeVisible();
  expect(screen.queryByText("0 tokens")).toBeNull();
  expect(screen.queryByText("Model 0ms")).toBeNull();
});

it("checks cited cells across wordings, including failures and missing counts, within the same scope", async () => {
  const reference = { ...run, ok: true, ...traceForRun("original") };
  const summary = { question: "Other wording", conn_id: run.conn_id, ok: true, llm_calls: 1,
    prompt_tokens: 220, completion_tokens: 16, total_tokens: 236, duration_ms: 8500 };
  const traces = ["same", "changed", "partial", "failed", "foreign"].map(id => ({ ...summary,
    trace_id: id, ...traceForRun(id), user_id: id === "foreign" ? "other" : null, ok: id !== "failed",
    calls_without_usage: id === "partial" ? 1 : 0, duration_ms: id === "changed" ? 10000 : summary.duration_ms }));
  const fetched: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/traces?")) return Response.json({ traces });
    if (!url.includes("/investigations/")) return Response.json({ scope: "question", active: false });
    const id = url.split("/").pop()!;
    fetched.push(id);
    const rows = [["A", 4], ["B", id === "changed" ? 4.01 : 4]];
    return Response.json({ report: { exhibits: [{ finding_id: id }], phases: [{ findings: [
      { finding_id: id, columns: ["group", "sales"], rows: id === "same" ? rows.reverse() : rows, truncated: id === "partial" },
      { finding_id: "uncited", columns: ["note"], rows: [[id]] },
    ] }] } });
  }));
  render(<TracePrompts run={reference} />);
  fireEvent.click(screen.getByText("Compare answers"));
  fireEvent.click(await screen.findByText("Compare 4 selected"));
  expect(await screen.findByText("1/4 matched · 2/4 under 10s")).toBeVisible();
  for (const s of ["4/4 cells", "Differs", "Incomplete result", "Failed"]) expect(screen.getByText(s)).toBeVisible();
  expect(fetched.sort()).toEqual(["changed", "original", "partial", "same"]);
});

it("pairs each question with its earlier wording and excludes later and off-connection traces", async () => {
  const reference = { ...run, ok: true, ...traceForRun("ref") };
  const summary = { conn_id: run.conn_id, ok: true, llm_calls: 1,
    prompt_tokens: 100, completion_tokens: 10, total_tokens: 110, duration_ms: 1050 };
  const picks = Array.from({ length: 5 }, (_, i) => ({ ...summary, started: "2026-12-04",
    question: "Variant " + i, trace_id: "trace" + i, ...traceForRun("row" + i) }));
  const prior = picks.map(t => ({ ...t, started: "2026-11-09", trace_id: "prior-" + t.trace_id, total_tokens: 900 }));
  const traces = [...picks, { ...prior[0], started: "2026-12-05", trace_id: "later" },
    { ...prior[1], conn_id: "another", trace_id: "elsewhere" }, ...prior];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/traces?")) return Response.json({ traces });
    if (url.includes("/investigations/")) return Response.json({ report: { columns: ["a"], rows: [[3]] } });
    return Response.json({ scope: "question", active: false });
  }));
  render(<TracePrompts run={reference} />);
  fireEvent.click(screen.getByText("Compare answers"));
  fireEvent.click(await screen.findByText("Compare 5 selected"));
  expect(await screen.findByText("5/5 matched · 5/5 under 10s")).toBeVisible();
  expect(screen.getByText(/Total tokens · 4,500/)).toHaveTextContent("550");
  expect(screen.getAllByText(/Prior · prior-trace/)).toHaveLength(5);
});

// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { change, choose, fireEvent, render, screen, waitFor } from "@/lib/testing";
import type { TraceSummary } from "@/lib/api";
import { parseSamples, stats, usage, type Result } from "./answerCheckData";
import AnswerChecks from "./AnswerChecks";

const mocks = vi.hoisted(() => ({
  chat: vi.fn(), send: vi.fn(), traces: vi.fn(), reference: vi.fn(), session: "",
}));
vi.mock("@/lib/usePramanyxChat", () => ({
  usePramanyxChat: (options:{sessionId:string}) => {
    mocks.chat(options);
    mocks.session = options.sessionId;
    return {messages: [], status: "ready", sendMessage:mocks.send};
  },
}));
vi.mock("@/lib/api", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api")>(),
  getDatasets: async () => ({schemas:[{name:"sales"}]}),
  getTraces: mocks.traces, runWorkbenchQuery:mocks.reference,
}));
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });

it("preserves unknown usage and counts only reviewed, correct results strictly below ten seconds", () => {
  const trace = {llm_calls:1, total_tokens:35, ok:true, calls_without_usage:0} as TraceSummary;
  expect(usage({...trace, calls_without_usage:1})).toBeNull();
  expect(usage({...trace, ok:null})).toBeNull();
  const row:Result = {id:"x",traceId:"a",question:"count",sql:[],grids:[],ms:9999,
    text:"3",cached:false,problem:"",reference:[[3]],trace,verdict:"Correct"};
  expect(stats([row,{...row,ms:10000},{...row,ms:4000,verdict:"Partial",trace:undefined}]))
    .toMatchObject({median:9999,p95:10000,correct:2,fast:1,under:2,coverage:2,tokens:70});
  expect(() => parseSamples('[{"question":"q","sql":"SELECT 1; DELETE FROM t"}]')).toThrow();
});

it("recovers only the matching completed session, never sends the control SQL to chat, and runs it once after recovery", async () => {
  const question = "How many locations?";
  const sql = "SELECT count(*) FROM sales.locations";
  const past = vi.fn(async () => Response.json([
    {id:"a",role:"user",parts:[{type:"text",text:question}]},
    {id:"b",role:"assistant",parts:[{type:"text",text:"There are three locations."}]},
  ]));
  vi.stubGlobal("fetch",past);
  mocks.reference.mockResolvedValue({columns:["n"],rows:[[3]],row_count:1});
  const trace = {trace_id:"t",conn_id:"c",ok:true,question,duration_ms:3210,total_tokens:123,llm_calls:1};
  mocks.traces.mockResolvedValueOnce({traces:[{...trace,session_id:"different"}]})
    .mockImplementation(async () => ({traces:[{...trace,session_id:mocks.session}]}));
  render(<AnswerChecks conn="c"/>);
  await choose(await screen.findByLabelText("Dataset"),"sales");
  change(screen.getByLabelText("Question set"),{target:{value:JSON.stringify([{question,sql}])}});
  fireEvent.click(screen.getByText("Run 1 questions"));
  expect(mocks.send).toHaveBeenCalledTimes(1);
  expect(mocks.chat).toHaveBeenCalledWith(expect.objectContaining({
    connectionId: "c", sessionId: mocks.session, resume: false, body: { surface: "ask_panel" },
  }));
  expect(JSON.stringify(mocks.send.mock.calls)).not.toContain(sql);
  fireEvent.click(await screen.findByText("Recover saved answer"));
  const retry = await screen.findByText(/Retry recovery/);
  expect(past).not.toHaveBeenCalled();
  expect(mocks.reference).not.toHaveBeenCalled();
  fireEvent.click(retry);
  await waitFor(()=>expect(mocks.reference).toHaveBeenCalledTimes(1));
  expect(mocks.send).toHaveBeenCalledTimes(1);
  expect(screen.getByText("3.21s*")).toBeTruthy();
  expect(await screen.findByText(/1 references checked/)).toBeTruthy();
});

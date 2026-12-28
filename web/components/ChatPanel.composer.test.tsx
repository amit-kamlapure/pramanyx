// @vitest-environment jsdom
/**
 * The Ask composer (Stage 1, the user's shape for the panel): "@ for objects, / for commands, ↑↓ for history". A mention
 * offers the connection's tables and metrics, read only once one is started; a command at the start changes how the next
 * question is answered; ↑ in an empty box brings back what was asked. The chat transport is a double: no network.
 */
import { StrictMode } from "react";
import { act, fireEvent, render as mount, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getSchemaRich: vi.fn(async () => ({ tables: [{ name: "main.orders", row_count: "1", columns: [] }, { name: "main.order_items", row_count: "1", columns: [] }], joins: [], isolated: [], warnings: [] })),
  getMetrics: vi.fn(async () => [{ name: "gross_revenue", label: "Gross revenue" }]),
  listDashboards: vi.fn(async () => ({ person: "ana", cockpits: [{ cockpit_id: "d1", title: "Operations", retired: false, cards: ["c1"] }] })),
  listCards: vi.fn(async () => [{ id: "c1", title: "Orders by day" }, { id: "c9", title: "Someone else's" }]),
}));
const sent: { text: string; body: Record<string, unknown> }[] = [];
const resumeCheck = vi.hoisted(() => vi.fn());
const prior = vi.hoisted(() => ({ messages: [] as unknown[] }));

vi.mock("@/lib/usePramanyxChat", () => ({
  usePramanyxChat: ({ resume }: { resume: boolean }) => {
    resumeCheck(resume);
    return {
      messages: prior.messages,
      sendMessage: (m: { text: string }, o: { body: Record<string, unknown> }) => { sent.push({ ...m, body: o.body }); return Promise.resolve(); },
      setMessages: vi.fn(), regenerate: vi.fn(), stop: vi.fn(), status: "ready", error: undefined, clearError: vi.fn(),
    };
  },
}));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  ...api,
  getCanvases: vi.fn(async () => []),
  getConnections: vi.fn(async () => []),
  getSystemFlags: vi.fn(async () => ({})),
  listUserAgents: vi.fn(async () => []),
  recordOverviewDrill: vi.fn(),
  cancelActiveDeepRun: vi.fn(),
}));

import { dashboardSubject, setAskSubject } from "@/lib/askSubject";

import { ChatPanel } from "./ChatPanel";
import { ExperienceContext, makeProfile } from "@/lib/profiles";

function render(children: React.ReactElement, catalog = true) {
  const profile = makeProfile();
  return mount(children, {wrapper: ({children}) => <ExperienceContext.Provider value={{
    profile, base:profile, actor:"ana", org:"demo", workspace:"default", scope:"demo/ana",
    canAnalyze:true, canWrite:true, canConnect:true, ready:true, managed:true,
    signedIn:true, selected:true, canManage:false, error:"", choices:[],
    allows:tool => catalog || tool !== "catalog", refresh:() => {},
  }}>{children}</ExperienceContext.Provider>});
}

beforeEach(() => {
  sent.length = 0;
  prior.messages = [];
  api.getSchemaRich.mockClear();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ suggestions: [], starters: [] }), { status: 200 })));
});

async function panel(onNew = vi.fn()) {
  render(<QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="sheets" harness beside onNew={onNew} /></QueryClientProvider>);
  await act(async () => {});
  return { box: screen.getByRole("textbox") as HTMLTextAreaElement, onNew };
}
const type = (box: HTMLTextAreaElement, value: string) => {
  fireEvent.change(box, { target: { value, selectionStart: value.length } });
  box.setSelectionRange(value.length, value.length);
  fireEvent.select(box);
};

describe("the Ask composer", () => {
  it("only reconnects an existing session", async () => {
    await panel();
    expect(resumeCheck).toHaveBeenLastCalledWith(false);
    render(<QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="sheets" restoreSessionId="existing" /></QueryClientProvider>);
    await act(async () => {});
    expect(resumeCheck).toHaveBeenLastCalledWith(true);
  });

  it("says what it offers in its placeholder", async () => {
    const { box } = await panel();
    expect(box.placeholder).toContain("@ for objects, / for commands, ↑↓ for history");
  });

  it("opens saying how it answers, with no Quick or Agent to switch to (2026-11-20)", async () => {
    await panel();
    const how = screen.getByTestId("chat-empty-how");
    expect(how).toHaveTextContent("Simple questions get a direct answer. Independent checks can run in parallel.");
    expect(how).not.toHaveTextContent("Quick");
  });

  it("beside a dashboard the person keeps, says a change waits for their Allow", async () => {
    act(() => setAskSubject(dashboardSubject("sheets", "sheets:ops", "Ops", null)));
    await panel();
    expect(screen.getByTestId("chat-empty-how")).toHaveTextContent(
      "Changes require your approval.");
    act(() => setAskSubject(null));
  });

  it("on a Data Canvas is the one conversation: the panel's composer, no picker, /agent to go deep (2026-11-20)", async () => {
    render(<QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="sheets" canvasId="cv1" harness oneConversation /></QueryClientProvider>);
    await act(async () => {});
    expect(screen.getByTestId("chat-empty-how")).toHaveTextContent("Simple questions get a direct answer. Independent checks can run in parallel.");
    expect(screen.queryByRole("radiogroup", { name: "How to answer" })).toBeNull();
    const box = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "how many orders?" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(sent.at(-1)?.body).toMatchObject({ depth: "auto" });   // the router reads it (2026-11-27)
  });

  it("under a canvas's own landing, keeps the composer without repeating general guidance", async () => {
    render(<QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="sheets" canvasId="cv1" harness oneConversation
      capabilities={<div data-testid="the-landing">Returns</div>} /></QueryClientProvider>);
    await act(async () => {});
    expect(screen.getByTestId("the-landing")).toBeInTheDocument();
    expect(screen.queryByTestId("chat-empty-how")).toBeNull();
    expect(screen.queryByText("Ask your data anything")).toBeNull();
  });

  it("starts one warm-up and discards late suggestions from the previous connection", async () => {
    let finish!: (response:Response) => void;
    const pending = new Promise<Response>(resolve => { finish = resolve; });
    const requests = vi.fn(async (url:string, init?:RequestInit) => {
      if (url.includes("/suggestions?connection_id=slow")) return pending;
      return Response.json({suggestions:[{text:"New source", mode:"ask"}], starters:[]});
    });
    vi.stubGlobal("fetch", requests);
    const client = new QueryClient();
    const chat = (id:string) => <StrictMode><QueryClientProvider client={client}>
      <ChatPanel connectionId={id} harness oneConversation />
    </QueryClientProvider></StrictMode>;
    const {rerender} = render(chat("slow"));
    await act(async () => {});
    const calls = requests.mock.calls;
    expect(calls.filter(([url]) => url.endsWith("/slow/prewarm"))).toHaveLength(1);
    const reads = calls.filter(([url]) => url.includes("/suggestions?connection_id=slow"));
    expect(reads).toHaveLength(1);
    rerender(chat("fast"));
    expect(await screen.findByText("New source")).toBeVisible();
    expect(reads[0][1]?.signal?.aborted).toBe(true);
    await act(async () => { finish(Response.json({suggestions:[{text:"Old source", mode:"ask"}]})); });
    expect(screen.queryByText("Old source")).toBeNull();
    expect(screen.getByText("New source")).toBeVisible();
  });

  it("leaves short questions available to Coworker when long starter briefs lead the response", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({
      starters: [1, 2, 3].map(n => ({text: "Review orders ".repeat(10) + n, mode:"explore"})),
      suggestions: [{text:"How many orders today?", mode:"ask"}],
    })));
    render(<QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="sheets" beside
      startPage={(_, prompts) => <div>{prompts.filter(q => q.length <= 90).slice(0, 3).join(" ")}</div>}
    /></QueryClientProvider>);
    expect(await screen.findByText(/How many orders today/)).toBeVisible();
  });

  it("lists a named starter by its short question, says it runs a deep analysis, and asks its whole brief (2026-11-20)", async () => {
    const brief = "Where are we losing money? Quantify money that walks back out — refunds, cancellations, chargebacks.";
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ suggestions: [{ text: "How many orders a day?", mode: "ask" }],
      starters: [{ title: "Where are we losing money?", text: brief, mode: "explore", purpose: "profitability", source: "library" },
        { title: "orders", text: "Which states order most?", mode: "explore", purpose: "curated_question", source: "curated" }] }), { status: 200 })));
    render(<QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="sheets" canvasId="cv1" harness oneConversation /></QueryClientProvider>);
    await act(async () => {});
    const rows = await screen.findAllByTestId("chat-starter");
    const texts = rows.map(r => r.textContent);
    expect(texts).toContain("Where are we losing money?Deep analysis");
    expect(texts).toContain("Which states order most?Deep analysis");   // a curated one is listed by its question, not its table
    expect(texts).toContain("How many orders a day?");                  // a plain suggestion answers straight away
    expect(texts.join(" ")).not.toContain("Quantify");
    fireEvent.click(rows.find(r => r.textContent?.startsWith("Where are we losing money?"))!);
    expect(sent.at(-1)?.text).toBe(brief);
  });

  it("says which saved agent the person arrived talking to, and lets it go", async () => {
    render(<QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="sheets" harness oneConversation initialAgentId="ag1" /></QueryClientProvider>);
    await act(async () => {});
    expect(screen.getByTestId("composer-agent")).toHaveTextContent("Talking to");
    fireEvent.click(screen.getByRole("button", { name: "Stop talking to this agent" }));
    expect(screen.queryByTestId("composer-agent")).toBeNull();
  });

  it("is the one conversation wherever it is mounted: no Quick/Agent picker and no saved-agent picker, even with no props (2026-11-30)", async () => {
    render(<QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="sheets" /></QueryClientProvider>);
    await act(async () => {});
    expect(screen.queryByRole("radiogroup", { name: "How to answer" })).toBeNull();
    expect(screen.getByTestId("chat-empty-how")).toHaveTextContent("Simple questions get a direct answer. Independent checks can run in parallel.");
    expect(screen.queryByText(/switch to Quick/)).toBeNull();
    expect(screen.queryByTitle(/Answer as a saved agent/)).toBeNull();
  });

  it("offers commands at the start, and /quick answers the next question quickly", async () => {
    const { box } = await panel();
    type(box, "/q");
    expect(screen.getByTestId("composer-offers")).toHaveAttribute("data-kind", "command");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(box.value).toBe("");
    type(box, "how many orders?");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(sent.at(-1)?.body).toMatchObject({ depth: "quick" });
    type(box, "and last month?");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(sent.at(-1)?.body).toMatchObject({ depth: "auto" });   // /quick is for the next question only
  });

  it("says Agent while /agent is on, and its × lets it go (2026-11-23: it stayed on unseen)", async () => {
    const { box } = await panel();
    expect(screen.queryByTestId("composer-depth")).toBeNull();
    type(box, "/a");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(screen.getByTestId("composer-depth")).toHaveTextContent("Agent");
    type(box, "why did orders fall?");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(sent.at(-1)?.body).toMatchObject({ depth: "deep" });
    expect(screen.getByTestId("composer-depth")).toBeInTheDocument();   // it stays on, and says so
    fireEvent.click(screen.getByRole("button", { name: "Answer straight away instead" }));
    expect(screen.queryByTestId("composer-depth")).toBeNull();
    type(box, "how many orders?");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(sent.at(-1)?.body).toMatchObject({ depth: "auto" });   // back to the router's reading
  });

  it.each([
    ["Show total freight", "auto", undefined],
    ["What drove freight costs?", "deep", "agent"],
    ["How many items were returned and how many were completed?", "auto", "candidate"],
    ["Compare order freight above 100 and at or below 100", "auto", "candidate"],
    ["Compare sales and freight last month", "auto", "candidate"],
    ["Investigate freight by country and returns by category", "auto", "candidate"],
    ["Rank the top 3 shipping countries by freight", "auto", "candidate"],
    ["Executive brief on freight and returns", "auto", "candidate"],
    ["Order freight from Retail and returned item count from Operations", "auto", "candidate"],
    ["Publish the top 3 regions and alert sales", "auto", undefined],
    ["Compare sales and freight without a team", "auto", undefined],
    ["Email sales and freight independently", "auto", undefined],
    ["/quick Compare sales and freight", "quick", undefined],
    ["/agent Compare sales and freight", "deep", "agent"],
    ["/teams Check these readings", "auto", "teams"],
  ])("routes a submitted question once · %s", async (text, depth, workMode) => {
    const { box } = await panel();
    type(box, text);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(sent).toHaveLength(1);
    expect(sent[0].body.depth).toBe(depth);
    expect(sent[0].body.work_mode).toBe(workMode);
    expect(sent[0].text).toBe(text.replace(/^\/\w+ /, ""));
  });

  it("opens a new conversation with /new", async () => {
    const { box, onNew } = await panel();
    type(box, "/ne");
    fireEvent.click(screen.getByRole("option", { name: /\/new/ }));
    expect(onNew).toHaveBeenCalledTimes(1);
  });

  it("offers the connection's tables and metrics after @, read only once a mention starts", async () => {
    const { box } = await panel();
    expect(api.getSchemaRich).not.toHaveBeenCalled();
    type(box, "How many rows in @ord");
    // the list appears once the objects arrive, with no further keystroke
    // the tables first, then a card on the person's own dashboard, said with the dashboard it is on — never another's
    await waitFor(() => expect(screen.getAllByTestId("composer-offer").map(o => o.textContent))
      .toEqual(["main.orderstable", "main.order_itemstable", "Orders by daycard · Operations"]));
    fireEvent.keyDown(box, { key: "ArrowDown" });
    // the second offer is lit before it is taken — under a loaded run the highlight can land a render later
    await waitFor(() => expect(screen.getAllByTestId("composer-offer")[1]).toHaveAttribute("aria-selected", "true"));
    fireEvent.keyDown(box, { key: "Tab" });
    expect(box.value).toBe("How many rows in @main.order_items ");
    expect(api.getSchemaRich).toHaveBeenCalledTimes(1);
  });

  it("keeps earlier and latest questions read-only when a recalled draft is changed and sent", async () => {
    prior.messages = [
      { id: "u0", role: "user", parts: [{ type: "text", text: "how many customers?" }] },
      { id: "a0", role: "assistant", parts: [{ type: "text", text: "Eight.", state: "done", providerMetadata: { pramanyx: { channel: "headline" } } }] },
      { id: "u1", role: "user", parts: [{ type: "text", text: "how many orders?" }] },
      { id: "a1", role: "assistant", parts: [{ type: "text", text: "Twelve.", state: "done", providerMetadata: { pramanyx: { channel: "headline" } } }] },
    ];
    const { box } = await panel();
    const questions = () => screen.getAllByTestId("question-bubble").map(el => el.textContent);
    expect(questions()).toEqual(["how many customers?", "how many orders?"]);
    expect(screen.queryByRole("button", { name: /^edit$/i })).toBeNull();
    fireEvent.keyDown(box, { key: "ArrowUp" });
    expect(box.value).toBe("how many orders?");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(box.value).toBe("");
    fireEvent.keyDown(box, { key: "ArrowUp" });
    type(box, "how many orders today?");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(sent).toHaveLength(1);
    expect(sent[0].text).toBe("how many orders today?");
    expect(sent[0]).not.toHaveProperty("messageId");
    expect(questions()).toEqual(["how many customers?", "how many orders?"]);
  });
});

it.each([true, false])("offers private review only with Catalog access (%s)", async catalog => {
  render(<QueryClientProvider client={new QueryClient()}><ChatPanel connectionId="sheets" harness beside /></QueryClientProvider>, catalog);
  await act(async () => {});
  type(screen.getByRole("textbox") as HTMLTextAreaElement, "/review");
  expect(Boolean(screen.queryByRole("option", { name: /\/review/ }))).toBe(catalog);
  expect(sent).toHaveLength(0);
});

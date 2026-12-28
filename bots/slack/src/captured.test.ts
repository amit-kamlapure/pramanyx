/**
 * The 2026-12-08 defect, replayed: the REAL `/ask` streams for the two questions whose Slack replies stopped at a
 * title, fed through the real transport (`createAskStream`) and the real Chat pipeline (`buildBot`) into the mock
 * adapter. The fixtures are the platform's own frames, captured from the API as the bot calls it (depth auto, the
 * thread as the session, the bot's agent) — not frames written to make a test pass. One thing in them was changed:
 * the machine's user name, which the platform writes into its SQL comments, reads "someone".
 *
 * What went wrong: the quick path sends a settled `headline` TWICE — first the title of what it compiled, then the
 * sentence that answers. A Slack message only grows, the transport posted the first and dropped the second because
 * it did not continue the first, and the reply was "Order count (from 2026-11-01 up to 2026-12-01)" and nothing else.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { createMockAdapter, createMockState, createTestMessage } from "@chat-adapter/tests";
import { describe, expect, it, vi, type Mock } from "vitest";
import type { Adapter } from "chat";

import { buildBot } from "./bot.js";
import { createAskStream, CUT_OFF_TEXT, NO_ANSWER_TEXT, type AskChunk, type TurnArtifacts } from "./pramanyx.js";

const THREAD = "slack:D1:1712.001";
const fixture = (name: string): string =>
  readFileSync(fileURLToPath(new URL(`./fixtures/${name}`, import.meta.url)), "utf8");

/** An API that answers `/ask` with this stream, in small network chunks as a socket would deliver them. */
function apiStreaming(body: string): typeof fetch {
  return (async () => {
    const bytes = new TextEncoder().encode(body);
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (let i = 0; i < bytes.length; i += 97) controller.enqueue(bytes.slice(i, i + 97));
        controller.close();
      },
    });
    return new Response(stream, { status: 200, headers: { "content-type": "text/event-stream" } });
  }) as unknown as typeof fetch;
}

const sse = (frames: Record<string, unknown>[]): string => frames.map((f) => `data: ${JSON.stringify(f)}\n\n`).join("");

/** The whole reply as the thread ends up reading it: the streamed message's last edit. */
function finalText(adapter: Adapter): string {
  const edits = (adapter.editMessage as unknown as Mock).mock.calls;
  const last = edits[edits.length - 1]?.[2];
  return typeof last === "string" ? last : String((last as { markdown?: string })?.markdown ?? "");
}

async function replyTo(body: string, question = "@pramanyx a question") {
  const adapter = createMockAdapter("slack", { userName: "pramanyx" });
  let turn: TurnArtifacts | null = null;
  const ask = createAskStream({ PRAMANYX_CONNECTION_ID: "c1" }, apiStreaming(body));
  const bot = buildBot({
    ask: (q, opts) => ask(q, { ...opts, onTurn: (a) => { turn = a; opts.onTurn?.(a); } }),
    renderTable: async () => null,
    adapters: { slack: adapter }, state: createMockState(),
  });
  await bot.handleIncomingMessage(adapter, THREAD, createTestMessage("m1", question));
  return { adapter, text: finalText(adapter), turn: turn as TurnArtifacts | null };
}

async function textOf(body: string): Promise<string> {
  const out: string[] = [];
  const ask = createAskStream({}, apiStreaming(body));
  for await (const c of ask("q", { sessionId: "s" }) as AsyncIterable<AskChunk>) if (typeof c === "string") out.push(c);
  return out.join("");
}

describe("the captured streams of 2026-12-08", () => {
  it("theLook — “How many orders did we have last month?” is answered with the figure, not the title", async () => {
    const { text, turn } = await replyTo(fixture("thelook-orders-last-month.sse"), "@pramanyx How many orders did we have last month?");
    expect(text).toBe("We had 7,581 orders last month.");
    expect(text).not.toContain("Order count (from");
    // The turn is known by its id, so a ✅ on the answer is a verdict on it.
    expect(turn?.investigationId).toBeTruthy();
    expect(turn?.envelope?.headline).toBe("We had 7,581 orders last month.");
  });

  it("Lux — “What was GMV last week?” is answered with the figure, not the title", async () => {
    const { text } = await replyTo(fixture("lux-gmv-last-week.sse"), "@pramanyx What was GMV last week?");
    expect(text).toBe("GMV last week was €217,903.35.");
    expect(text).not.toContain("GMV (EUR) (from");
  });

  it("theLook — a top-5 answer leads with the sentence that answers, then the body as it settled", async () => {
    // This stream opens `headline_delta: "Top"`, settles the TITLE "Top 5 product categories by revenue last month",
    // streams a draft body WITHOUT its currency signs, and only then sends the answering headline and the final body.
    const { text, turn } = await replyTo(fixture("thelook-top5-categories.sse"));
    expect(text.startsWith("Outerwear & Coats led last month's revenue at $69,846.83.\n\nJeans trailed narrowly at **$64,305.27**")).toBe(true);
    expect(text).not.toContain("Top 5 product categories by revenue last month");
    expect(text.match(/Jeans trailed narrowly/g)).toHaveLength(1);
    // and its five rows are there for the exhibits
    expect(turn?.envelope?.grid?.rows).toHaveLength(5);
  });

  it("theLook — a request this chat does not serve (a dashboard) is answered with the platform's sentence", async () => {
    const { text } = await replyTo(fixture("thelook-dashboard-ask.sse"));
    expect(text.startsWith("Dashboards are drafted in the Briefing, in its Dashboards tab")).toBe(true);
  });
});

describe("a deep report", () => {
  it("theLook — the daily briefing's deep answer arrives whole: the sentence, its figures, the body, what it could not say", async () => {
    // The report frame of a real deep run carries `executive_summary`, not `summary`: the transport read the latter,
    // so a deep answer reached Slack without its body. The folded answer carries it.
    const { text, turn } = await replyTo(fixture("thelook-daily-briefing-deep.sse"));
    const parts = text.split("\n\n");
    expect(parts).toHaveLength(4);
    expect(parts[0]).toBe("The warehouse contains no order_items rows for 2026-12-07, so governed Revenue is $0 with 0 orders for yesterday.");
    expect(parts[1].startsWith("Revenue 2026-12-07 (yesterday) $0 (No order_items rows exist for this date) · ")).toBe(true);
    expect(parts[2].startsWith("The most recent day with data, 2026-12-06, is provisional")).toBe(true);
    expect(parts[3].startsWith("Yesterday's (2026-12-07) actual revenue and order count cannot be reported")).toBe(true);
    // the rows behind it are there for the exhibits, and the run is known by its id
    expect(turn?.envelope?.grid?.rows).toHaveLength(7);
    expect(turn?.investigationId).toBeTruthy();
  });
});

describe("a deep run whose stream is cut", () => {
  it("theLook — the progress cards stream as the work happens, and the cut is said, never left as silence", async () => {
    // A real deep run ("Why did orders change between October and November 2026?") whose connection was dropped at
    // ten minutes, mid-analysis: phases and steps, no report, no `done`.
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const ask = createAskStream({}, apiStreaming(fixture("thelook-deep-cut-short.sse")));
      const chunks: AskChunk[] = [];
      for await (const c of ask("q", { sessionId: "s" })) chunks.push(c);
      const cards = chunks.filter((c) => typeof c !== "string");
      const text = chunks.filter((c): c is string => typeof c === "string").join("");
      expect(cards.length).toBeGreaterThan(5);            // the phases and steps were shown as they happened
      expect(typeof chunks[chunks.length - 1]).toBe("string");
      expect(text).toBe(CUT_OFF_TEXT);
      expect(logged.mock.calls.some((c) => String(c[0]).includes("no text to post") && String(c[0]).includes("settled false"))).toBe(true);
    } finally { logged.mockRestore(); }
  });
});

describe("every shape of answer reaches the thread", () => {
  it("a stream cut short before the platform folded the answer says what it had, and that it may be incomplete", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const text = await textOf(sse([
        { type: "start", investigation_id: "inv-cut" },
        { type: "headline", headline: "East leads at $12k." },
      ]));
      expect(text).toBe("East leads at $12k.\n\n⚠️ The run stopped before it finished, so this may be incomplete.");
      expect(logged.mock.calls.some((c) => String(c[0]).includes("inv-cut"))).toBe(true);
    } finally { logged.mockRestore(); }
  });

  it("a quick answer with a body — headline, then the body, each once", async () => {
    const text = await textOf(sse([
      { type: "headline", headline: "Revenue by region" },
      { type: "headline", headline: "East leads at $12k." },
      { type: "done", inv_id: "q1" },
      { type: "narrative_delta", narrative: "West follows" },
      { type: "narrative_delta", narrative: "West follows at $9k." },
      { type: "envelope", envelope: { headline: "East leads at $12k.", body: "West follows at $9k." } },
    ]));
    expect(text).toBe("East leads at $12k.\n\nWest follows at $9k.");
  });

  it("a deep report — the title held before it is not said on top of it, and nothing is said twice", async () => {
    const text = await textOf(sse([
      { type: "start", investigation_id: "inv-9" },
      { type: "answer_report", answer_report: {
        headline: "Orders fell 12% in November.", summary: "Paid social drove most of it.",
        figures: [{ label: "Orders", value: "7,581", note: "Nov" }], gaps: "Returns are not in the data." } },
      { type: "done" },
      { type: "envelope", envelope: {
        headline: "Orders fell 12% in November.", body: "Paid social drove most of it.",
        figures: [{ label: "Orders", value: "7,581", note: "Nov" }], gaps: "Returns are not in the data." } },
    ]));
    expect(text).toBe("Orders fell 12% in November.\n\nOrders 7,581 (Nov)\n\nPaid social drove most of it.\n\nReturns are not in the data.");
  });

  it("an answer that only the envelope carries is still said — a shape this transport has no case for", async () => {
    const text = await textOf(sse([
      { type: "some_new_frame", text: "ignored" },
      { type: "done", inv_id: "q2" },
      { type: "envelope", envelope: { headline: "Returns were 4.1% last week.", body: "Up from 3.8%.",
        figures: [{ label: "Return rate", value: "4.1%" }], gaps: "" } },
    ]));
    expect(text).toBe("Returns were 4.1% last week.\n\nReturn rate 4.1%\n\nUp from 3.8%.");
  });

  it("a clarifying question is posted with its readings — it used to be silence", async () => {
    const { text, turn } = await replyTo(sse([
      { type: "clarify", question: "“Revenue” means two things here. Which do you mean?",
        options: ["Gross revenue (Sales)", "Net revenue (Finance)"], source: "rival_meanings", terms: ["revenue"], reason: "" },
      { type: "done" },
    ]));
    expect(text).toContain("“Revenue” means two things here. Which do you mean?");
    expect(text).toContain("1. Gross revenue (Sales)");
    expect(text).toContain("2. Net revenue (Finance)");
    expect(text).toContain("choose 1");
    expect(turn).toBeNull();   // a question asked back is not an answer: no exhibits, nothing to ✅
  });

  it("a refusal — one settled sentence and done — is posted", async () => {
    const text = await textOf(sse([
      { type: "headline", headline: "Dashboards are drafted in the Briefing's Dashboards tab." },
      { type: "done" },
    ]));
    expect(text).toBe("Dashboards are drafted in the Briefing's Dashboards tab.");
  });

  it("an error is one sentence in the thread, and an error in the log", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const text = await textOf(sse([
        { type: "start", investigation_id: "inv-e" },
        { type: "error", message: "429 rate limited · 429 rate limited", hint: "The model is busy — ask again in a minute." },
      ]));
      expect(text).toBe("⚠️ The model is busy — ask again in a minute.");
      expect(logged.mock.calls.some((c) => String(c[0]).includes("inv-e"))).toBe(true);
    } finally { logged.mockRestore(); }
  });

  it("a turn that ends with nothing to post says so in the thread and logs an error", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const { text } = await replyTo(sse([{ type: "start", investigation_id: "inv-0" }, { type: "done" }]));
      expect(text).toBe(NO_ANSWER_TEXT);
      expect(logged.mock.calls.some((c) => String(c[0]).includes("no text to post") && String(c[0]).includes("inv-0"))).toBe(true);
    } finally { logged.mockRestore(); }
  });

  it("a streamed sentence the settled headline CONTINUES is finished, not repeated", async () => {
    const text = await textOf(sse([
      { type: "headline_delta", headline: "West leads" },
      { type: "headline", headline: "West leads in margin." },
      { type: "done" },
      { type: "envelope", envelope: { headline: "West leads in margin.", body: "" } },
    ]));
    expect(text).toBe("West leads in margin.");
  });
});

describe("a reply that cannot be posted", () => {
  it("is posted again as an ordinary message when the stream's post fails, and the failure is logged", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const adapter = createMockAdapter("slack", { userName: "pramanyx" });
      // The streamed message cannot be edited (what a refused stream looks like to the SDK's post-then-edit).
      (adapter.editMessage as unknown as Mock).mockRejectedValue(new Error("missing_scope"));
      const ask = createAskStream({}, apiStreaming(fixture("thelook-orders-last-month.sse")));
      const bot = buildBot({ ask, adapters: { slack: adapter }, state: createMockState() });
      await bot.handleIncomingMessage(adapter, THREAD, createTestMessage("m1", "@pramanyx How many orders did we have last month?"));

      expect(adapter).toHavePosted(THREAD, /We had 7,581 orders last month\./);
      expect(logged.mock.calls.some((c) => String(c[0]).includes("could not be posted") && String(c[0]).includes("missing_scope"))).toBe(true);
    } finally { logged.mockRestore(); }
  });

  it("says so in the thread when even the plain message is refused once", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const adapter = createMockAdapter("slack", { userName: "pramanyx" });
      (adapter.editMessage as unknown as Mock).mockRejectedValue(new Error("stream refused"));
      const post = adapter.postMessage as unknown as Mock;
      const real = post.getMockImplementation();
      let n = 0;
      post.mockImplementation(async (...args: unknown[]) => {
        n += 1;
        if (n === 2) throw new Error("msg_too_long");      // the plain re-post of the answer
        return real ? real(...args) : { id: `msg-${n}`, threadId: THREAD, raw: {} };
      });
      const ask = createAskStream({}, apiStreaming(fixture("lux-gmv-last-week.sse")));
      const bot = buildBot({ ask, adapters: { slack: adapter }, state: createMockState() });
      await bot.handleIncomingMessage(adapter, THREAD, createTestMessage("m1", "@pramanyx What was GMV last week?"));

      expect(adapter).toHavePosted(THREAD, /I couldn't post the answer here \(msg_too_long\)/);
      expect(logged.mock.calls.some((c) => String(c[0]).includes("at all"))).toBe(true);
    } finally { logged.mockRestore(); }
  });
});

it("carries a numbered reading only for the same sender and thread, once", async () => {
  const requests: Record<string, unknown>[] = [];
  const ask = createAskStream({}, async (url, init) => {
    requests.push(JSON.parse(String(init?.body)));
    return apiStreaming(sse(requests.length === 1
      ? [{ type: "clarify", source: "rival_meanings", question: "Which?", options: ["Gross", "Net"] }, { type: "done" }]
      : [{ type: "headline", headline: "Net selected" }, { type: "done" }]))(url, init);
  });
  async function send(question: string, principalRef = "slack:a", sessionId = THREAD) {
    let text = "";
    for await (const chunk of ask(question, { sessionId, principalRef }) as AsyncIterable<AskChunk>) {
      if (typeof chunk === "string") text += chunk;
    }
    return text;
  }
  expect(await send("Revenue?")).toContain("1. Gross");
  expect(await send("choose 2", "slack:b")).toContain("original question");
  expect(await send("choose 2", "slack:a", "different")).toContain("original question");
  expect(await send("choose 3")).toContain("1 to 2");
  expect(await send("choose 2")).toContain("Net selected");
  expect(await send("choose 1")).toContain("original question");
  expect(requests).toHaveLength(2);
  expect(requests[1]).toMatchObject({
    question: "Revenue? — Net", clarify_subject: "Revenue?", clarify_reading: "Net",
    clarify_source: "rival_meanings", skip_clarify: true, principal_ref: "slack:a", session_id: THREAD,
  });
});

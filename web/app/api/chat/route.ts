/**
 * `/api/chat` — the chat surface's one stream — CI-1d, promoted in CA-1.
 *
 * Track C's thesis in one file: the brain stays Python, this handler proxies its
 * SSE, and everything the shell renders arrives as AI SDK chunks. Since CA-1 this
 * is not a proving route but THE chat transport: the workspace panel, the
 * full-page `/chat` and the briefing surfaces all send through here, and the
 * reducer path they used to share is gone.
 *
 * WHY A SERVER ROUTE AND NOT A BROWSER FETCH. The SDK's `useChat` speaks its own
 * SSE dialect (`data: {chunk}\n\n` under the UI-message-stream protocol), while
 * Pramanyx's backend speaks its own (`data: {json}` frames). Something has to
 * translate, and doing it here rather than in the browser means the backend URL
 * and its key never reach the client, and the shell has one wire format to
 * understand.
 *
 * WHAT ONE TURN'S BODY MAY CARRY (all optional beyond the SDK's `messages`):
 *   • `mode` — the depth a button chose: "investigate" deep, "ask" quick unless a depth
 *     rides it, anything else the router's. Every send posts `/ask` (2026-11-27: the
 *     `/investigate` and `/chat` doors took a different engine by the button that sent it).
 *   • per-turn options — depth, schema, canvas_id, agent_id, clarify carryover,
 *     insight_id, seeds, skip_cache, request mode + purpose (R13 starters).
 *
 * HISTORY IS DERIVED, NOT TRUSTED SEPARATELY. The reducer client kept a parallel
 * `history` array; the SDK client sends its `messages`, which carry the same
 * data parts the answers streamed in as. `historyFrom` projects the compact
 * shape (`question · sql · columns · headline · key_rows`) the backend's
 * `build_history_section` reads — one memory, one source. The server still
 * reconstructs from its own store when this comes up empty (CI-1).
 *
 * THE THREE INVARIANTS PORTED FROM `consumeStream` (WP-2) stay:
 *   1. CONTENT-TYPE GUARD — anything that is not a live SSE body becomes an
 *      `error` chunk carrying the upstream's own words (the demo's 501 refusal
 *      is a product surface, not a "Request failed").
 *   2. DROP-RECOVERY — a deep run survives its stream: if the upstream drops
 *      without a terminal frame, this handler polls the investigation's
 *      persisted state (bounded) and emits the recovered report, so the turn
 *      resolves to the truth rather than an "interrupted" guess.
 *   3. ERROR-TERMINAL — nothing is emitted after a terminal frame.
 */

import { createUIMessageStream, createUIMessageStreamResponse } from "ai";

import { projectTurn, UNCERTAIN_RESULT, type PramanyxUIMessage, type ChatTurn } from "@/lib/chatTurn";
import { PramanyxToUIMessage, type PramanyxChunk } from "@/lib/uiMessageAdapter";
import { backendBase, backendHeaders, chatAccessError } from "@/lib/chatProxy";
import { readFrames } from "@/lib/sseFrames";

export const dynamic = "force-dynamic";
// A deep run's drop-recovery may hold the stream open while it polls; the
// default serverless budget would kill it mid-poll.
export const maxDuration = 300;

interface ChatBody {
  expected_api?: string;
  question?: string;
  messages?: PramanyxUIMessage[];
  connection_id?: string;
  session_id?: string;
  /** The reducer path's three doors: investigate | ask (forced Quick) | auto. */
  mode?: "auto" | "ask" | "investigate";
  depth?: string;
  work_context?: string;
  // Presentation hints only. Keep the actual question, subject and scope intact.
  answer_preferences?: { perspective: string; focus: string[] };
  work_mode?: "candidate" | "teams" | "agent";
  schema?: string | null;
  canvas_id?: string | null;
  agent_id?: string | null;
  skip_clarify?: boolean;
  clarify_reading?: string;
  clarify_subject?: string;
  clarify_source?: string;
  /** "Answer anyway": the clarification left unanswered, kept on the answer's receipt. */
  clarify_asked?: string;
  clarify_options?: string[];
  insight_id?: string | null;
  deep?: boolean;
  seed_sql?: string | null;
  seed_context?: string;
  skip_cache?: boolean;
  /** R13 — a named starter's declared route + purpose tag. */
  request_mode?: "investigate" | "explore" | null;
  purpose?: string;
  /** Direct callers may still send the compact history; the SDK client never does. */
  history?: unknown[];
  /** SP-2 — the product screen the question was summoned from (the ⌘K overlay's
   *  host tab; absent from every other caller). Forwarded verbatim; the backend
   *  caps and sanitizes it. */
  surface?: string;
  /** "Ask this briefing" — the range Briefing on screen, by its period key only. The
   *  backend reads that Briefing from its own cache. */
  brief_period?: string;
  /** SP-15 — the OBJECT the question was summoned from (a held row's "Ask Spotlight"),
   *  structurally: kind + id, never parsed out of the prose. Forwarded verbatim; the
   *  backend opens the turn on that object's live state. Arc FA-2 — or the subject a reader
   *  chose on a dashboard (`kind` objects or set, `lib/askSubject.ts`), read again by the backend. */
  focus?: { kind: string; id?: string; [more: string]: unknown } | null;
  /** Keep going (2026-11-20): the steps the turn before took, when it spent every one — forwarded for the
   *  conversation to continue from. */
  keep_going?: string;
}

/**
 * The question this turn is asking.
 *
 * The SDK posts `messages` — a UIMessage list whose text lives in `parts` — and
 * NEVER a `question` field. Reading `body.question` alone therefore sent the
 * backend an empty string on every browser-driven turn, and an empty question is
 * not an error there: the backend answered from whatever context it had, so the
 * UI showed a fluent, confident answer to a question nobody asked. Curl tests
 * passed throughout because curl sends `question` directly — the one shape the
 * real client never uses.
 *
 * `question` is still honoured, so a direct caller (and every test written
 * against it) keeps working.
 */
function questionFrom(body: ChatBody): string {
  if (body.question?.trim()) return body.question;
  const lastUser = [...(body.messages ?? [])].reverse().find((m) => m.role === "user");
  return (lastUser?.parts ?? [])
    .filter((p): p is { type: "text"; text: string } => p.type === "text")
    .map((p) => p.text ?? "")
    .join("")
    .trim();
}

interface ChatHistoryTurn {
  question: string;
  sql: string;
  columns: string[];
  headline: string;
  key_rows: unknown[][];
}

/** Carry a deep turn into the context: its headline for continuity + the first
 *  finding-with-SQL as a representative base a follow-up can compose on. */
function deepHistoryEntry(t: ChatTurn): ChatHistoryTurn | null {
  const headline =
    t.deepReport?.headline || (t.report?.headline as string | undefined) || t.headline || "";
  let rep: { sql: string; columns: string[]; rows: (string | number | null)[][] } | undefined;
  for (const p of t.deepReport?.phases ?? []) {
    rep = p.findings?.find((f) => f.sql && f.sql.trim());
    if (rep) break;
  }
  if (!rep && !headline) return null;
  return {
    question: t.question,
    sql: rep?.sql ?? "",
    columns: rep?.columns ?? [],
    headline,
    key_rows: (rep?.rows ?? []).slice(0, 3),
  };
}

/**
 * The compact conversation history, projected from the SDK's own messages —
 * every COMPLETED prior turn, in the exact shape the reducer client used to
 * keep in parallel. The turn being asked (the trailing user message) is not
 * history. Slightly deeper than the server's verbatim window on purpose (CI-1):
 * the server windows it itself.
 */
function historyFrom(messages: PramanyxUIMessage[]): ChatHistoryTurn[] {
  const out: ChatHistoryTurn[] = [];
  let question = "";
  for (const m of messages) {
    if (m.role === "user") {
      question = m.parts
        .filter((p): p is { type: "text"; text: string } => p.type === "text")
        .map((p) => p.text)
        .join("")
        .trim();
      continue;
    }
    if (m.role !== "assistant" || !question) continue;
    const t = projectTurn(question, m);
    question = "";
    if (t.route?.engine === "team" && t.columns[3] === "Source") continue;
    if (t.status !== "done") continue; // an errored turn is not context to compose on
    if (t.mode === "investigate" || t.deepReport) {
      const e = deepHistoryEntry(t);
      if (e) out.push(e);
    } else if (t.sql) {
      out.push({
        question: t.question,
        sql: t.sql,
        columns: t.columns,
        headline: t.headline ?? "",
        key_rows: (t.rows ?? []).slice(0, 3),
      });
    }
  }
  return out.slice(-8);
}

/** Pick the upstream endpoint + body for this turn — `/ask`, the one door. */
function upstreamRequest(body: ChatBody): { url: string; payload: Record<string, unknown> } {
  const base = backendBase();
  const question = questionFrom(body);
  const history = body.history ?? historyFrom(body.messages ?? []);

  // ONE door (2026-11-27). Until then a send carrying more than a question (seed SQL, a finding, a cache skip) went to
  // `/investigate` — the older graph engine — and a forced Quick to `/chat` — the bare question-to-SQL core with no router,
  // no tools and no subject — so the same question took a different engine by the button that sent it. `/ask` takes
  // every one of those fields; the router decides the body, and a chosen depth rides it.
  const depth = body.mode === "investigate" ? "deep" : body.mode === "ask" ? (body.depth ?? "quick") : (body.depth ?? "auto");
  return {
    url: `${base}/ask`,
    payload: {
      question,
      connection_id: body.connection_id ?? "",
      canvas_id: body.canvas_id ?? null,
      schema: body.schema ?? null,
      history,
      session_id: body.session_id ?? "",
      depth,
      ...(body.work_mode ? { work_mode: body.work_mode } : {}),
      ...(body.work_mode === "candidate" && body.work_context ? { work_context: body.work_context } : {}),
      ...(body.answer_preferences ? { answer_preferences: body.answer_preferences } : {}),
      agent_id: body.agent_id ?? null,
      skip_clarify: body.skip_clarify ?? false,
      clarify_reading: body.clarify_reading ?? "",
      clarify_subject: body.clarify_subject ?? "",
      clarify_source: body.clarify_source ?? "",
      clarify_asked: body.clarify_asked ?? "",
      clarify_options: body.clarify_options ?? [],
      insight_id: body.insight_id ?? null,
      deep: body.deep ?? false,
      seed_sql: body.seed_sql ?? null,
      seed_context: body.seed_context ?? "",
      skip_cache: body.skip_cache ?? false,
      mode: body.request_mode ?? null,
      purpose: body.purpose ?? "",
      surface: body.surface ?? "",
      brief_period: body.brief_period ?? "",
      focus: body.focus ?? null,
      ...(body.keep_going ? { keep_going: String(body.keep_going).slice(0, 4000) } : {}),
    },
  };
}

/**
 * WP-2 drop-recovery, moved to the seam: a deep `/ask` run executes as a
 * kernel-decoupled job that survives a dropped stream and writes its terminal
 * row. Poll for that outcome instead of asserting a bare "interrupted" — always
 * ends in exactly one recovered report, error, or honest-uncertainty abort.
 */
async function recoverAfterDrop(
  firstId: string,
  adapter: PramanyxToUIMessage,
  write: (c: PramanyxChunk) => void,
  signal: AbortSignal,
  headers: Record<string, string>,
): Promise<void> {
  const deadline = Date.now() + 4 * 60 * 1000; // bounded well inside maxDuration
  let invId = firstId;                            // the run read on: a hand-back's names the one that answers it
  let hops = 0;
  while (Date.now() < deadline && !signal.aborted) {
    await new Promise((r) => setTimeout(r, 4000));
    let d: { status?: string; report?: unknown; error?: string; handed_to?: string } | null = null;
    try {
      const r = await fetch(`${backendBase()}/investigations/${encodeURIComponent(invId)}`, {
        headers,
        redirect: "error",
        signal,
      });
      if (!r.ok) continue;
      d = (await r.json()) as { status?: string; report?: unknown; error?: string; handed_to?: string };
    } catch {
      if (signal.aborted) break;
      continue; // transient — keep polling
    }
    const status = d?.status;
    // A run handed the analysis of its question already under way answers nothing itself: the run it names does, and is
    // the one read on — as the coworker's card reads it (2026-11-24).
    if (status === "handed_back" && d?.handed_to && hops < 3) {
      invId = d.handed_to;
      hops += 1;
      continue;
    }
    if (status === "complete") {
      const rep = d?.report as { phases?: unknown[]; headline?: string } | undefined;
      if (rep && Array.isArray(rep.phases) && rep.headline) {
        for (const c of adapter.feed({
          event: "answer_report",
          data: { answer_report: rep, query_mode: "investigate", investigation_id: invId },
        }).chunks) write(c);
      } else {
        for (const c of adapter.feed({ event: "done", data: {} }).chunks) write(c);
      }
      return;
    }
    if (status === "failed" || status === "timed_out" || status === "interrupted" || status === "handed_back") {
      // why it ended, in the platform's own sentence when the row recorded one — withheld is said, never implied
      const why = (d?.error ?? "").trim();
      for (const c of adapter.feed({
        event: "error",
        data: {
          message: why
            || (status === "timed_out"
              ? "The investigation timed out after the connection dropped."
              : status === "failed"
                ? "The investigation failed after the connection dropped."
                : "The investigation stopped after the connection dropped, without recording why."),
        },
      }).chunks) write(c);
      return;
    }
    // running / paused → keep polling until it settles or the deadline passes
  }
  for (const c of adapter.abort(
    `Connection dropped and the run did not settle in time — ${UNCERTAIN_RESULT}.`,
  )) write(c);
}

export async function POST(req: Request): Promise<Response> {
  const denied = chatAccessError(req);
  if (denied) return denied;
  const body = (await req.json()) as ChatBody;
  // A cross-site form must never be able to trigger personal model usage through the local proxy.
  if (body.work_mode && (req.headers.get("sec-fetch-site") === "cross-site" ||
      !req.headers.get("content-type")?.toLowerCase().startsWith("application/json"))) {
    return new Response("Submit this question from the app.", { status: 403 });
  }
  // A runtime override is a consistency check only. Never route requests or
  // server credentials to a client-supplied address.
  const address = (value: string) => {
    try {
      const url = new URL(value);
      if (url.hostname === "localhost") url.hostname = "127.0.0.1";
      return url.href.replace(/\/+$/, "");
    } catch { return ""; }
  };
  if (body.expected_api && (!address(body.expected_api) || address(body.expected_api) !== address(backendBase()))) {
    return new Response("Ask and the workspace use different backends. Check Settings → System → Backend.", { status: 409 });
  }
  const { url, payload } = upstreamRequest(body);

  const upstream = await fetch(url, {
    method: "POST",
    headers: backendHeaders(req),
    redirect: "error",
    body: JSON.stringify(payload),
    signal: req.signal,
  }).catch((e: unknown) => e as Error);

  const stream = createUIMessageStream({
    execute: async ({ writer }) => {
      const adapter = new PramanyxToUIMessage();

      // INVARIANT 1 — anything that is not a live SSE body becomes an error
      // chunk carrying the upstream's own words.
      if (upstream instanceof Error) {
        writer.write({ type: "start" });
        writer.write({ type: "error", errorText: `backend unreachable: ${upstream.message}` });
        writer.write({ type: "finish" });
        return;
      }
      const ctype = upstream.headers.get("content-type") ?? "";
      if (!upstream.ok || !ctype.includes("text/event-stream") || !upstream.body) {
        let detail = "";
        try {
          detail = (await upstream.text()).slice(0, 400).trim();
        } catch {
          /* body unreadable — the status is all we have */
        }
        // The demo's refusal is a PRODUCT surface: unwrap it and show the
        // sentence on its own rather than burying it under "Request failed".
        let demoRefusal = "";
        try {
          const parsed = JSON.parse(detail) as { detail?: string; demo?: boolean };
          if (parsed?.demo && typeof parsed.detail === "string") demoRefusal = parsed.detail;
        } catch {
          /* not JSON — fall through to the generic message */
        }
        writer.write({ type: "start" });
        writer.write({
          type: "error",
          errorText: demoRefusal || detail || `backend returned HTTP ${upstream.status}`,
        });
        writer.write({ type: "finish" });
        return;
      }

      let sawTerminal = false;
      let invId: string | undefined;
      // A turn that settled (not one that failed) holds its `finish` until the stream's last frame, the answer envelope,
      // has been read into it (`adapter.trailing`): the backend can fold it only after every other frame.
      let held: ReturnType<typeof adapter.feed>["chunks"][number] | undefined;
      try {
        for await (const frame of readFrames(upstream.body, req.signal)) {
          if (sawTerminal) {
            // INVARIANT 3 — nothing after a terminal frame but the envelope that folds it
            const tail = adapter.trailing(frame);
            for (const c of tail) writer.write(c);
            if (tail.length) break;
            continue;
          }
          const { chunks, terminal, investigationId } = adapter.feed(frame);
          invId = investigationId ?? invId;
          if (terminal) {
            sawTerminal = true;
            if (!chunks.some((c) => c.type === "error") && chunks[chunks.length - 1]?.type === "finish") held = chunks.pop();
            for (const c of chunks) writer.write(c);
            if (!held) break;
            continue;
          }
          for (const c of chunks) writer.write(c);
        }
      } catch {
        // A rejected read (client abort, upstream reset) is a drop, not a crash
        // — the recovery below decides what it means.
      }
      if (held) writer.write(held);

      if (sawTerminal) return;

      // The upstream ended without saying so. The client walking away is not a
      // failure; a dropped DEEP run gets INVARIANT 2's recovery poll; anything
      // else closes honestly.
      if (req.signal.aborted) {
        for (const c of adapter.abort("client disconnected")) writer.write(c);
      } else if (invId) {
        await recoverAfterDrop(invId, adapter, (c) => writer.write(c), req.signal, backendHeaders(req));
      } else {
        for (const c of adapter.abort("upstream ended without a terminal frame")) {
          writer.write(c);
        }
      }
    },
    // Default masks the reason as "An error occurred."; the shell can show more.
    onError: (e) => (e instanceof Error ? e.message : String(e)),
  });

  return createUIMessageStreamResponse({ stream });
}

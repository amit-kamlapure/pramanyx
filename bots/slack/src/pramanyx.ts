/**
 * The transport half of RC-1/RC-2: one Pramanyx `/ask` turn, folded into an
 * `AsyncIterable` that `thread.post` can stream into Slack.
 *
 * Deliberately thin. The question goes to the `/ask` door at `depth: "auto"` —
 * the same deterministic router the web chat's auto path uses, so a quick
 * question answers in seconds and a deep or wide one runs the full governed
 * path — and the Slack thread id rides as `session_id`, so the turn files under
 * a conversation (FL-6) exactly as a web turn does.
 *
 * Frame → text mapping follows the platform's REPLACE semantics: every text frame says the whole
 * text again, and a later one may say a different text (the quick path opens with a title and
 * settles the answering sentence last). A Slack message only grows, so the text is kept as it
 * settles and said ONCE, at the turn's end, from the folded answer — while the progress cards
 * stream live. Until 2026-12-08 text was appended as it arrived, and the title was the reply.
 *
 * RC-2 adds three things that do not change that shape:
 *   - progress frames become `task_update` chunks (see `progress.ts`), yielded
 *     into the same stream the text rides;
 *   - the turn's grid and chart ride out through `onTurn` once the run settles,
 *     for the caller to post as a table, a CSV and a picture;
 *   - an abandoned run is CANCELLED, not merely disconnected. Since FL-1
 *     detached the producer from its viewer, dropping the SSE connection no
 *     longer stops the work — it just stops anyone watching it burn budget.
 */
import type { StreamChunk } from "chat";

import { createProgressCards } from "./progress.js";

/** CP-4 — the answer, whole, as the platform folded it: what every door selects from. */
export interface AnswerEnvelope {
  version: number;
  question: string;
  headline: string;
  body: string;
  grid: { columns: string[]; rows: unknown[][]; caption?: string } | null;
  chart: { chart_type: string; chart_config: Record<string, unknown> } | null;
  caveats: string[];
  follow_ups: string[];
  provenance: Record<string, unknown>;
  error: string;
  lifted_tables: number;
  /** P6 (envelope v2): the concluded answer's own structure — absent on an older fold. */
  figures?: { label: string; value: string; note?: string }[];
  exhibits?: { claim: string; grid: { columns: string[]; rows: unknown[][]; caption?: string }; chart: { chart_type: string } }[];
  gaps?: string;
}

/** The figures an answer rests on, in one line — `label value (note) · …` — as the canvas's figure row. */
export function figuresLine(figures: unknown): string {
  if (!Array.isArray(figures)) return "";
  return figures
    .filter((f): f is { label?: unknown; value?: unknown; note?: unknown } => !!f && typeof f === "object" && asText((f as { value?: unknown }).value) !== "")
    .map((f) => {
      const head = `${asText(f.label)} ${asText(f.value)}`.trim();
      const note = asText(f.note);
      return note ? `${head} (${note})` : head;
    })
    .join(" · ");
}

/** What the turn produced besides prose — the visual half of the answer. */
export interface TurnArtifacts {
  investigationId: string;
  question: string;
  sessionId: string;
  columns: string[];
  rows: unknown[][];
  chartType: string;
  chartConfig: Record<string, unknown>;
  /** The folded answer — the LAST frame of a completed ask. Absent on an older
   *  platform or an interrupted stream; the grid frames above are the fallback. */
  envelope?: AnswerEnvelope | null;
}

export interface AskOptions {
  sessionId: string;
  /** The platform's cancellation signal — Slack's stop button aborts it. */
  signal?: AbortSignal;
  /** Called once, when a turn settles with a grid worth showing. */
  onTurn?: (artifacts: TurnArtifacts) => void;
  /**
   * RC-4 — who is asking, as `slack:<user id>`. The bot authenticates as itself and
   * reports the human on whose behalf it asks, so a turn is attributed to a person
   * rather than to nobody. Pramanyx honours it only when no authenticated identity is
   * already in scope, so this can never be used to claim to BE someone else.
   */
  principalRef?: string;
}

export type AskChunk = string | StreamChunk;
export type AskStream = (question: string, opts: AskOptions) => AsyncIterable<AskChunk>;

interface Env {
  PRAMANYX_API_URL?: string;
  PRAMANYX_API_KEY?: string;
  PRAMANYX_CONNECTION_ID?: string;
  /**
   * RC-5 — the UserAgent this bot answers as. One process serves N bots that differ
   * ONLY in their connection and their agent: the transport is identical and the
   * platform decides how each one thinks. Per-BOT rather than per-call because that is
   * what it is — a property of the record, fixed for the life of the socket.
   */
  PRAMANYX_AGENT_ID?: string;
}

const asText = (v: unknown): string => (typeof v === "string" ? v : "");

/** Letters and digits only, lower-cased: what two renderings of one sentence share, whatever their marks and spacing. */
const plain = (text: string): string => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

/** The answer's text as a thread reads it — each part once, in the order the canvas shows them: the sentence that
 *  answers, the figures it rests on, the body, what it could not answer. A part that only repeats the one before it
 *  (a body that opens with the headline) is not said twice. */
export function answerText(parts: { headline?: unknown; figures?: unknown; body?: unknown; gaps?: unknown }): string {
  const out: string[] = [];
  for (const part of [asText(parts.headline), figuresLine(parts.figures), asText(parts.body), asText(parts.gaps)]) {
    const text = part.trim();
    if (text && !out.some((said) => plain(said) === plain(text))) out.push(text);
  }
  return out.join("\n\n");
}

/** A clarifying question as a thread reads it: the question, then each reading on its own line. */
function choices(frame: Record<string, unknown>): string[] {
  return Array.isArray(frame.options) ? frame.options.filter((o): o is string => typeof o === "string" && o.trim() !== "") : [];
}

export function clarifyText(frame: Record<string, unknown>, interactive = false): string {
  const question = asText(frame.question).trim() || "Which of these do you mean?";
  const options = choices(frame);
  if (!options.length) return `${question}\n\nAsk again with that detail and I'll answer.`;
  if (interactive) {
    const lines = options.map((option, i) => `${i + 1}. ${option}`);
    return [question, ...lines, "", "Reply in this thread within 10 minutes with “choose” and the option number, for example “choose 1”. Pramanyx may remember that meaning."].join("\n");
  }
  return `${question}\n${options.map((o) => `• ${o}`).join("\n")}\n\nAsk again, saying which one you mean.`;
}

/** What the thread is told when a turn ended with nothing to post. Said, never left as silence. */
export const NO_ANSWER_TEXT =
  "⚠️ Pramanyx finished this question without an answer I can post here. Ask it again, or open Pramanyx to see the run.";

/** What the thread is told when the stream ended before the platform said the turn was done, with nothing to show. */
export const CUT_OFF_TEXT =
  "⚠️ I lost the connection to Pramanyx before it finished answering. The run may still be going there — ask again in a moment, or open Pramanyx to see it.";

export function createAskStream(
  env: Env = process.env,
  fetchImpl: typeof fetch = fetch,
): AskStream {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  const connection = env.PRAMANYX_CONNECTION_ID ?? "workspace";
  const authHeaders: Record<string, string> =
    env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {};
  const agentId = env.PRAMANYX_AGENT_ID ?? "";

  /**
   * Stop the run itself, not just our view of it.
   *
   * FL-1 detached the producer from its SSE consumers so a refresh would stop
   * killing a deep run. The cost of that win is this: after detachment, walking
   * away leaves a supervised kernel job running to completion against a budget
   * nobody is watching. Cancelling the job is the only legitimate kill, and
   * `/investigations/{id}/cancel` is the door to it.
   *
   * Sent WITHOUT the aborted signal — the whole point is that this request must
   * outlive the one that was just abandoned.
   */
  async function cancel(investigationId: string): Promise<void> {
    try {
      await fetchImpl(`${base}/investigations/${encodeURIComponent(investigationId)}/cancel`, {
        method: "POST",
        headers: { "content-type": "application/json", ...authHeaders },
      });
    } catch {
      // Best-effort: the run's own budget still bounds it, and there is no
      // longer a thread to report this into.
    }
  }

  // No shared cache between bot installations. Only the original sender can
  // confirm a reading, in that thread, once. Never retain full answer frames.
  type Pending = { subject: string; options: string[]; source: string; expires: number };
  const pending = new Map<string, Pending>();
  return async function* ask(question, { sessionId, signal, onTurn, principalRef }) {
    const key = sessionId && principalRef ? JSON.stringify([sessionId, principalRef]) : "";
    for (const [id, entry] of pending) if (entry.expires <= Date.now()) pending.delete(id);
    const previous = pending.get(key);
    const choice = /^choose\s+(\d+)$/i.exec(question.trim());
    let clarification = {};
    if (choice) {
      if (!previous) {
        yield "I can't find a current choice for you in this thread. Ask the original question again.";
        return;
      }
      const reading = previous.options[Number(choice[1]) - 1];
      if (!reading) {
        yield `Choose a number from 1 to ${previous.options.length}.`;
        return;
      }
      question = `${previous.subject} — ${reading}`;
      clarification = { skip_clarify: true, clarify_subject: previous.subject,
        clarify_reading: reading, clarify_source: previous.source };
    }
    pending.delete(key);
    const res = await fetchImpl(`${base}/ask`, {
      method: "POST",
      signal,
      headers: {
        "content-type": "application/json",
        accept: "text/event-stream",
        ...authHeaders,
      },
      body: JSON.stringify({
        question,
        connection_id: connection,
        depth: "auto",
        session_id: sessionId,
        ...clarification,
        ...(principalRef ? { principal_ref: principalRef } : {}),
        ...(agentId ? { agent_id: agentId } : {}),
      }),
    });
    if (!res.ok || !res.body) {
      yield `⚠️ Pramanyx did not answer (HTTP ${res.status}) — is the API running at ${base}?`;
      return;
    }

    // REPLACE, not append. The platform's text frames each say the whole text again, and a later one may say a
    // DIFFERENT text: the quick path opens with the TITLE of what it compiled ("Order count (from 2026-11-01 up to
    // 2026-12-01)"), streams a draft of the body, and only then settles the sentence that answers ("We had 7,581
    // orders last month.") and the body's final wording. A Slack message can only grow, so a transport that posted
    // text as it arrived posted the title and could never take it back — for every quick answer the title was the
    // reply, and for a one-figure answer the whole of it (seen live 2026-12-08). So the text is KEPT as it settles,
    // last one wins, and said once, at the turn's end — from the folded answer (the envelope) when the platform
    // sent one, which is what every other door reads. The progress cards still stream as the work happens.
    let headline = "";
    let narrative = "";
    let report = "";
    let clarify = "";
    let offer: Pending | undefined;
    let failure = "";
    let settled = false;
    const cards = createProgressCards();
    const artifacts: TurnArtifacts = {
      investigationId: "", question, sessionId,
      columns: [], rows: [], chartType: "", chartConfig: {},
    };
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    try {
      read: for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        // SSE frames are `data: {json}` blocks separated by a blank line.
        for (;;) {
          const cut = buffer.indexOf("\n\n");
          if (cut < 0) break;
          const block = buffer.slice(0, cut);
          buffer = buffer.slice(cut + 2);
          const line = block.split("\n").find((l) => l.startsWith("data: "));
          if (!line) continue;
          let frame: Record<string, unknown>;
          try {
            frame = JSON.parse(line.slice(6));
          } catch {
            continue; // a malformed frame must not kill the whole answer
          }

          // Progress frames become task cards; every other frame maps to none.
          for (const card of cards(frame)) yield card;

          switch (frame.type) {
            case "start":
              // The run's identity, and the only handle a cancel has.
              artifacts.investigationId = asText(frame.investigation_id);
              break;

            case "done":
              // A QUICK answer mints its turn id late and names it here as `inv_id`; its
              // start frame carries none. Without this a ✅ on every quick answer found no
              // turn and recorded nothing (receipt 2026-10-03, through the agent door).
              if (!artifacts.investigationId) {
                artifacts.investigationId = asText(frame.inv_id ?? frame.investigation_id);
              }
              // Not the last frame: the quick path streams its narrative, its follow-ups and
              // the envelope AFTER `done`. The stream's end is the turn's end; `settled` only
              // records that the platform said so. (Until 2026-12-08 this lived in a SECOND
              // `case "done"` below the first, which a switch never reaches: no turn was ever
              // marked settled, so a stopped run that had already finished was cancelled anyway.)
              settled = true;
              break;

            // The grid and its chart, kept for the artifacts post. Last-wins: a
            // conversational turn may run several queries, and the one the
            // closing prose is about is the one it finished on.
            case "columns":
              artifacts.columns = (frame.columns as string[]) ?? [];
              break;
            case "rows":
              artifacts.rows = (frame.rows as unknown[][]) ?? [];
              break;
            case "chart_type":
              artifacts.chartType = asText(frame.chart_type);
              break;
            case "chart_config":
              artifacts.chartConfig = (frame.chart_config as Record<string, unknown>) ?? {};
              break;

            case "headline_delta":
            case "headline":
            case "answer": {
              const full = asText(frame.headline) || asText(frame.text) || asText(frame.answer);
              if (full) headline = full;
              break;
            }
            case "narrative_delta":
            case "narrative": {
              const full = asText(frame.narrative);
              if (full) narrative = full;
              break;
            }
            case "answer_report":
            case "report":
            case "explore_report": {
              // A deep or wide turn lands as a report. The full artifact lives in
              // Pramanyx; the thread gets the report's own words, never a summary
              // this transport invented.
              const rep = (frame.answer_report ?? frame.report ?? frame.explore_report ?? {}) as Record<string, unknown>;
              const head = asText(rep.headline) || asText(rep.answer) || asText(rep.summary);
              // P6 — the figures the answer rests on and what it could not answer, as the canvas shows them.
              report = answerText({ headline: head, figures: rep.figures, body: rep.summary, gaps: rep.gaps })
                || "Deep analysis complete — open Pramanyx for the full report.";
              break;
            }
            case "clarify":
              // The platform asked back instead of answering. Before 2026-12-08 this frame was not read here at
              // all, so the thread got nothing. A question asked back is an answer of its own kind: it is posted.
              clarify = clarifyText(frame, !!key);
              offer = key && choices(frame).length ? { subject: question, options: choices(frame),
                source: asText(frame.source), expires: Date.now() + 10 * 60_000 } : undefined;
              break;
            case "error": {
              // The error frame carries R4's typed tail (reason/hint) AND the raw
              // provider text — which for a rate-limited chain is a wall of repeated
              // 429 JSON (seen live in a thread). A Slack surface gets ONE honest
              // sentence: the hint if the backend classified the error, else the
              // first attempt's text, bounded.
              const hint = asText(frame.hint);
              const first = (asText(frame.message) || asText(frame.error) || "the run failed")
                .split(" · ")[0]
                .trim();
              const short = first.length > 240 ? `${first.slice(0, 240)}…` : first;
              failure = hint || short;
              console.error(`[slack-bot] the run failed: ${short} (run ${artifacts.investigationId || "unknown"})`);
              // No more is read: a failed turn has no result to exhibit, and half a
              // grid posted under a failure reads as a partial answer.
              break read;
            }
            case "envelope":
              // CP-4 — the answer folded whole, emitted last. What the text below and
              // `postExhibits` select from: the sentence, the body, the grid once, the top caveats.
              artifacts.envelope = (frame.envelope as AnswerEnvelope) ?? null;
              break;
            default:
              break; // receipt/telemetry frames are web-surface concerns, not Slack text
          }
        }
      }

      // The turn ends when the stream does, and the thread is told ONE thing, whole.
      if (failure) {
        yield `⚠️ ${failure}`;
        return;
      }
      if (clarify) {
        if (offer && !signal?.aborted) {
          if (pending.size >= 256) pending.delete(pending.keys().next().value!);
          pending.set(key, offer);
        }
        yield clarify;       // a question asked back is not an answer: no exhibits follow it, nothing to ✅
        return;
      }
      const env = artifacts.envelope;
      const text = (env ? answerText(env) : "")
        // No envelope (an older platform, a stream cut short): what the frames themselves settled on.
        || report || answerText({ headline, body: narrative });
      if (text) {
        yield text;
        if (!settled && !env && !signal?.aborted) {
          console.error(`[slack-bot] a turn's stream ended before it finished (run ${artifacts.investigationId || "unknown"}, session ${sessionId})`);
          yield "\n\n⚠️ The run stopped before it finished, so this may be incomplete.";
        }
      } else if (env && asText(env.error)) {
        console.error(`[slack-bot] the run failed: ${asText(env.error).slice(0, 240)} (run ${artifacts.investigationId || "unknown"})`);
        yield `⚠️ ${asText(env.error).slice(0, 240)}`;
        return;
      } else if (!signal?.aborted) {
        // Nothing to post is itself said, and logged: silence in a thread reads as a bot that is down.
        console.error(`[slack-bot] a turn ended with no text to post (run ${artifacts.investigationId || "unknown"}, `
          + `session ${sessionId}, settled ${settled})`);
        yield settled ? NO_ANSWER_TEXT : CUT_OFF_TEXT;
      }
      // A settled answer that never got its terminal frame still earned its exhibits.
      if (settled || text) onTurn?.(artifacts);
    } finally {
      reader.releaseLock();
      // Abandoned, not finished: the platform's stop button (or any abort)
      // reached us mid-run, so kill the work rather than merely stop watching.
      if (!settled && signal?.aborted && artifacts.investigationId) {
        await cancel(artifacts.investigationId);
      }
    }
  };
}

/** HB-5 — one arrival: a thread reply filed as a note on the object the thread is
 *  about. The Python door does the customs (cap, control-strip, PII redaction) and
 *  the staging; this is transport only, like everything in this file. */
export interface ArrivalBody {
  channel: string;
  threadTs: string;
  text: string;
  author?: string;
  authorRef?: string;
}

export interface ArrivalResult {
  ok: boolean;
  status: number;
  /** The door's sentence — the staged note's why, or the honest refusal. */
  detail: string;
}

export type ArrivalPoster = (body: ArrivalBody) => Promise<ArrivalResult>;

/** TJ-4 — a reaction is a verdict. ✅ / ❌ on an answer the bot posted record accept /
 *  reject on the turn it came from, through the same door every other verdict uses
 *  (`POST /verify/verdict`). The message carries no receipt and the reaction needs none. */
export interface VerdictBody {
  investigationId: string;
  /** `correct`: the answer was wrong and the person said what is right — a lesson the
   *  planner and the agent's own loop read back, as they read a reject. */
  verdict: "accept" | "reject" | "correct";
  note?: string;
  headline?: string;
}
export interface VerdictResult { ok: boolean; status: number; detail: string }
export type VerdictPoster = (body: VerdictBody) => Promise<VerdictResult>;

export function createVerdictPoster(
  env: Env = process.env,
  fetchImpl: typeof fetch = fetch,
): VerdictPoster {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  const authHeaders: Record<string, string> =
    env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {};
  return async function postVerdict(body: VerdictBody): Promise<VerdictResult> {
    try {
      const res = await fetchImpl(`${base}/verify/verdict`, {
        method: "POST",
        headers: { "content-type": "application/json", ...authHeaders },
        body: JSON.stringify({
          // AO-7b — the same fallback the ask stream uses (it said "workspace", this said
          // ""), and the rest is left EMPTY on purpose: the verdict door reads the agent,
          // the headline and the SQL from the turn's own record, which is truer than
          // anything this process remembers.
          connection_id: env.PRAMANYX_CONNECTION_ID ?? "workspace",
          investigation_id: body.investigationId,
          verdict: body.verdict,
          note: body.note ?? "",
          headline: body.headline ?? "",
        }),
      });
      const payload = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      const detail = asText(payload.detail) || (res.ok ? "recorded" : `the verdict door said ${res.status}`);
      return { ok: res.ok, status: res.status, detail };
    } catch (err) {
      return { ok: false, status: 0, detail: `could not reach the verdict door: ${String(err)}` };
    }
  };
}

/** 2026-11-26 — "link": the bot asks Pramanyx to send the person who wrote it a one-time code, by direct message,
 *  through this bot's own token. The code is never returned here: only the Slack account it is sent to can read it,
 *  and the person enters it in Pramanyx, signed in (`pramanyx/identity/link_codes.py`). */
export interface LinkCodeBody { slackUserId: string; display?: string }
export interface LinkCodeResult { ok: boolean; status: number; detail: string }
export type LinkCodePoster = (body: LinkCodeBody) => Promise<LinkCodeResult>;

export function createLinkCodePoster(
  botId: string,
  env: Env & { PRAMANYX_RUNTIME_KEY?: string } = process.env,
  fetchImpl: typeof fetch = fetch,
): LinkCodePoster {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  // The deployment's own credentials, as the runtime's other doors take them: the door is shut to anyone else.
  const authHeaders: Record<string, string> = {
    ...(env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {}),
    ...(env.PRAMANYX_RUNTIME_KEY ? { "x-pramanyx-runtime-key": env.PRAMANYX_RUNTIME_KEY } : {}),
  };
  return async function postLinkCode(body: LinkCodeBody): Promise<LinkCodeResult> {
    try {
      const res = await fetchImpl(`${base}/slack-bots/${encodeURIComponent(botId)}/link-code`, {
        method: "POST",
        headers: { "content-type": "application/json", ...authHeaders },
        body: JSON.stringify({ slack_user_id: body.slackUserId, display: body.display ?? "" }),
      });
      const payload = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      const sent = res.ok && payload.sent === true;
      const detail = asText(payload.detail) || (res.ok ? "" : `the link door said ${res.status}`);
      return { ok: sent, status: res.status, detail };
    } catch (err) {
      return { ok: false, status: 0, detail: `could not reach Pramanyx: ${String(err)}` };
    }
  };
}

export function createArrivalPoster(
  env: Env = process.env,
  fetchImpl: typeof fetch = fetch,
): ArrivalPoster {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  const authHeaders: Record<string, string> =
    env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {};
  return async function postArrival(body: ArrivalBody): Promise<ArrivalResult> {
    try {
      const res = await fetchImpl(`${base}/arrivals/slack`, {
        method: "POST",
        headers: { "content-type": "application/json", ...authHeaders },
        body: JSON.stringify({
          channel: body.channel,
          thread_ts: body.threadTs,
          text: body.text,
          author: body.author ?? "",
          author_ref: body.authorRef ?? "",
        }),
      });
      const payload = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      const detail = asText(payload.why) || asText(payload.detail) ||
        (res.ok ? "noted" : `the arrivals door said ${res.status}`);
      return { ok: res.ok, status: res.status, detail };
    } catch (err) {
      return { ok: false, status: 0, detail: `could not reach the arrivals door: ${String(err)}` };
    }
  };
}

/** The decision-framework study §3.2 — "@bot decide: <what was decided>" books a decision in the Record from the
 *  thread, citing the answer the bot gave there; the people named after the verb are its approvers. The Python door
 *  does the customs and the booking; this is transport only. */
export interface DecisionBody {
  channel: string;
  threadTs: string;
  /** What was decided, as the person wrote it after `decide:`, mentions removed. */
  decided: string;
  /** What was being decided: the question the thread's answer was to, when the bot answered one. */
  question: string;
  /** The answer's run, when the bot answered in this thread — the door cites what it booked. */
  investigationId?: string;
  author?: string;
  authorRef?: string;
  /** The people named as approvers, as `slack:<id>`. */
  approverRefs?: string[];
}
export interface DecisionResult {
  ok: boolean;
  status: number;
  detail: string;
  decisionId?: string;
  reviewOn?: string;
  /** How many claims the decision cites. */
  cited?: number;
}
export type DecisionPoster = (body: DecisionBody) => Promise<DecisionResult>;

/** A ✅ (approve) or ❌ (dissent) on a decision card, by the person who reacted. */
export interface ApprovalBody { decisionId: string; verdict: "approve" | "dissent"; author?: string; authorRef?: string }
export interface ApprovalResult { ok: boolean; status: number; detail: string }
export type ApprovalPoster = (body: ApprovalBody) => Promise<ApprovalResult>;

export function createDecisionPoster(
  env: Env = process.env,
  fetchImpl: typeof fetch = fetch,
): DecisionPoster {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  const authHeaders: Record<string, string> =
    env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {};
  return async function postDecision(body: DecisionBody): Promise<DecisionResult> {
    try {
      const res = await fetchImpl(`${base}/arrivals/slack/decision`, {
        method: "POST",
        headers: { "content-type": "application/json", ...authHeaders },
        body: JSON.stringify({
          channel: body.channel, thread_ts: body.threadTs, text: body.decided, question: body.question,
          investigation_id: body.investigationId ?? "", connection_id: env.PRAMANYX_CONNECTION_ID ?? "",
          author: body.author ?? "", author_ref: body.authorRef ?? "", approver_refs: body.approverRefs ?? [],
        }),
      });
      const payload = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      if (!res.ok) {
        return { ok: false, status: res.status, detail: asText(payload.detail) || `the decision door said ${res.status}` };
      }
      return {
        ok: true, status: res.status, detail: asText(payload.why),
        decisionId: asText(payload.decision_id), reviewOn: asText(payload.review_on),
        cited: typeof payload.cited === "number" ? payload.cited : 0,
      };
    } catch (err) {
      return { ok: false, status: 0, detail: `could not reach the decision door: ${String(err)}` };
    }
  };
}

export function createApprovalPoster(
  env: Env = process.env,
  fetchImpl: typeof fetch = fetch,
): ApprovalPoster {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  const authHeaders: Record<string, string> =
    env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {};
  return async function postApproval(body: ApprovalBody): Promise<ApprovalResult> {
    try {
      const res = await fetchImpl(`${base}/arrivals/slack/decision/${encodeURIComponent(body.decisionId)}/approval`, {
        method: "POST",
        headers: { "content-type": "application/json", ...authHeaders },
        body: JSON.stringify({ verdict: body.verdict, author: body.author ?? "", author_ref: body.authorRef ?? "" }),
      });
      const payload = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      const detail = asText(payload.why) || asText(payload.detail) || (res.ok ? "recorded" : `the decision door said ${res.status}`);
      return { ok: res.ok, status: res.status, detail };
    } catch (err) {
      return { ok: false, status: 0, detail: `could not reach the decision door: ${String(err)}` };
    }
  };
}

/** Idea 7 — "@bot check: <memo>": every number in the text checked against the data.
 *  The door returns an answer envelope (Arc CP), so the thread renders it the way it
 *  renders any answer: the headline and body as prose, the verdict grid as the exhibit. */
export interface FactCheckResult {
  ok: boolean;
  status: number;
  /** The door's refusal, or "" when it checked. */
  detail: string;
  envelope: AnswerEnvelope | null;
}

export type FactChecker = (text: string) => Promise<FactCheckResult>;

export function createFactChecker(
  env: Env = process.env,
  fetchImpl: typeof fetch = fetch,
): FactChecker {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  const authHeaders: Record<string, string> =
    env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {};
  return async function factCheck(text: string): Promise<FactCheckResult> {
    try {
      const res = await fetchImpl(`${base}/factcheck`, {
        method: "POST",
        headers: { "content-type": "application/json", ...authHeaders },
        body: JSON.stringify({ text, connection_id: env.PRAMANYX_CONNECTION_ID ?? "" }),
      });
      const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      if (!res.ok) {
        return { ok: false, status: res.status, detail: asText(body.detail) || `HTTP ${res.status}`, envelope: null };
      }
      return { ok: true, status: res.status, detail: "", envelope: (body.envelope as AnswerEnvelope) ?? null };
    } catch (err) {
      return { ok: false, status: 0, detail: err instanceof Error ? err.message : String(err), envelope: null };
    }
  };
}

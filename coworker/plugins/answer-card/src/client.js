/**
 * The Pramanyx answer card — how the coworker shows what Pramanyx answered.
 *
 * The shell's model is quick, and it retells: a reader of its prose cannot tell a faithful retelling from an
 * invented one. On the first end-to-end run (2026-11-13) its reply described the SQL as counting distinct orders
 * and dropping null countries; there was no way to check that from the page, and it was doubted. With this card
 * the SQL is one click away, and the description turned out to be right. So the answer is not left to a
 * retelling: this view takes the `ask` tool's own result and draws it — the chart, the table, the SQL and how it
 * was answered — and the model writes around it.
 *
 * It registers a view per Pramanyx tool in the shell's `tool.call.toolview` slot: the card for a tool that answers,
 * and for every tool a named row in the list of steps, so the work reads down as what was done and what it came
 * to. Nothing here calls Pramanyx, a model or the network: it reads the result the tool already returned.
 */
// first, before the web app's modules: this page is the coworker's (`./hosted.js`)
import "./hosted.js";
import { Fragment, createElement as h, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { readAgainIn, statusWords, whatHappens } from "./runs.js";
import { deckOf } from "./deck.js";
import { driveFilesOf } from "./drive.js";
import { ABOUT_TO, DOES, PREFIX, STAGED, saidOf, stagedOf, turnedDown } from "./steps.js";
import { labelOf, numericColumns } from "./chart";
import { BriefBullets, BriefProse, BriefSection, CautionLine, WebAnswer, WebButton, WebFigure, readEnvelope } from "./web.js";
import { follow, isDeepRecord, reportFacts, reportOf, runningStages } from "./report.js";
import { envelopeOf, partsOf, sectionsOf } from "./envelope.js";
import { connectionOf } from "./connection.js";
import { assumptionWords, figureWords, resultWords, whatIfOf, workedAt } from "./whatif.js";
import { builtOf, testWords } from "./built.js";
import { appConversation, sessionOf } from "./handoff.js";
import { installKnowledgeIntent } from "./knowledge.js";
import { formatPreciseNumber } from "../../../../web/lib/format";
import { unstatedFigures } from "../../../../web/lib/statedFigures";
import { boldable, titleOf as answerTitleOf } from "../../../../web/lib/answerTitle";
import { WRAP_UP, WRAP_UP_TITLE, WRAPPING_UP } from "../../../../web/lib/wrapUp";
import {
  PANE, PANE_PATTERN, PaneBody, appOrigin, groundingOf, pageFor, PaneTitle, ResultGrid, button, code, faint, hasPane, idOf, line,
  primary, soft, surface, edge, inlineCode,
  openBeside, quiet, remember, rememberThing, setOpener, shown, unitsOf, sheetsByTable, thingId, useChosen,
} from "./exhibit";

const TOOL = "mcp__pramanyx__ask";
/**
 * The tools whose result is an answer: `ask`, and one `ask_<agent>` per custom agent, which answers through the
 * same door in the same shape. The agents are a person's own and change, so their names cannot be listed here.
 */
const ANSWERS = /^mcp__pramanyx__ask(_[a-z0-9_]+)?$/;

/** The tool result's text, whichever of the shell's two shapes carries it. */
function resultText(block) {
  if (!block) return "";
  if (typeof block.text === "string" && block.text) return block.text;
  const parts = Array.isArray(block.content) ? block.content : [];
  return parts.map((p) => (p && typeof p.text === "string" ? p.text : "")).join("");
}

/**
 * The answer as an object, or null. A long result reaches the page cut short, and the cut falls in the receipt,
 * which is the last and largest field — so a result that does not parse is tried again without it. A result cut
 * inside the rows is not guessed at: the card says it could not read it.
 */
export function readAnswer(text) {
  if (!text) return null;
  try {
    return { answer: inOneShape(JSON.parse(text)), whole: true };
  } catch {
    const at = text.indexOf('\n  "receipt":');
    if (at < 0) return null;
    try {
      return { answer: inOneShape(JSON.parse(text.slice(0, at).replace(/,\s*$/, "") + "\n}")), whole: false };
    } catch {
      return null;
    }
  }
}

/**
 * A custom agent's answer names two things differently from `ask`'s: its sentence is `headline`, and its receipt
 * is a `receipt_id`. Read as `ask`'s, the card was titled with the question and said no receipt was kept.
 */
function inOneShape(answer) {
  if (!answer || typeof answer !== "object") return answer;
  const out = { ...answer };
  if (out.answer == null && typeof out.headline === "string" && out.headline) out.answer = out.headline;
  if (out.has_receipt == null && out.receipt_id) out.has_receipt = true;
  // …and it names no `connection` at all, as an answer kept before the field existed does not. The foot's 👍 👎 and
  // "Schedule it / Keep on a dashboard / Make an agent from it" are drawn for an answer on a connection, so every
  // coworker answer from an agent went without them (the audit, 2026-12-08). The connection is read from wherever the
  // answer does say it.
  if (!out.connection) out.connection = connectionOf(out);
  return out;
}

function Sql({ answer }) {
  return h("pre", {
    style: { margin: 0, padding: 10, borderRadius: 6, background: code, border: edge, fontSize: 12,
             maxHeight: "40vh", overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere", lineHeight: 1.5 },
  }, answer.sql || "No SQL came back with this answer.");
}

function How({ answer, whole }) {
  const steps = answer.analysis?.steps ?? [];
  const trusted = Array.isArray(answer.trusted_metrics) ? answer.trusted_metrics : [];
  const cost = answer.receipt?.artifact?.payload?.cost;
  const row = (label, value) => h("div", { style: { display: "flex", gap: 12, padding: "5px 0" } },
    h("span", { style: { ...quiet, flex: "0 0 150px" } }, label), h("span", { style: { minWidth: 0 } }, value));
  return h("div", { style: { fontSize: 12 } },
    answer.analysis?.intent ? h("div", { style: { paddingBottom: 8 } }, answer.analysis.intent) : null,
    steps.length ? h("ol", { style: { margin: "0 0 8px", paddingLeft: 18 } }, steps.map((s, i) => h("li", { key: i }, s))) : null,
    row("Approved definitions", trusted.length
      ? trusted.map((t) => (typeof t === "string" ? t : t?.name || t?.label || JSON.stringify(t))).join(", ")
      : "None reported for this answer"),
    row("Tables read", (answer.tables_used ?? []).join(", ") || "Not reported"),
    row("Receipt", answer.has_receipt ? `Kept as ${answer.investigation_id || answer.receipt_id}` : "None kept"),
    cost ? row("Cost", `${cost.llm_calls} model calls, ${cost.total_tokens} tokens, ${cost.query_count} queries`) : null,
    whole ? null : row("Not shown", "The receipt was too long to show here whole."));
}

/**
 * A result in words, with nothing run: the question was declined ("X is not present in this data"), or it was
 * answered from the glossary. Such a result has no chart, table or SQL. It gets no card; in the work it is a row
 * that says "no query run" and opens to the words.
 */
const inWordsOnly = (answer) => !answer.sql && !(answer.rows ?? []).length;

/** Whether an answer envelope rests on rows or figures of its own, beside its words — or parts the conversation composed
 *  (fact rows, a status), which the platform's answer view draws as it does figures. */
const rests = (env) => Boolean((env.exhibits ?? []).length || (env.figures ?? []).length || (env.grid?.rows ?? []).length
  || partsOf(env.parts).length);

function Words({ answer, asked }) {
  const question = asked || answer.question || "";
  return h("div", { style: { display: "flex", flexDirection: "column", gap: 6 } },
    h("div", { style: { overflowWrap: "anywhere", whiteSpace: "pre-wrap", maxHeight: 220, overflow: "auto" } }, answer.answer || "Nothing came back."),
    question ? h("div", { style: { ...quiet, fontSize: 12 } }, `Asked: ${question}`) : null,
    h("div", { style: { ...quiet, fontSize: 12 } }, "No query was run for this, so there is no chart, table or SQL."));
}

const TAIL = "data-pramanyx-answers";

/**
 * Where a turn's answers are shown: an empty place at the end of the turn, which each answer card moves itself
 * into. The shell folds a finished turn's tool calls away twice over ("Completed", then "Called tools"), and an
 * answer nobody unfolds is an answer in name only.
 */
function AnswerTail(props) {
  // A view is registered per exact tool name, and an agent's tool is named after the agent. The end of a turn is
  // told the turn's calls, so it is where a name not yet seen gets its view.
  useEffect(() => {
    for (const step of props.turn?.steps ?? []) {
      const blocks = step?.data?.entries?.get?.("assistant-step")?.value?.blocks ?? [];
      for (const block of blocks) if (block?.kind === "tool-call") nameStepsOf(block.name);
    }
  });
  const helpers = helpersOf(props.turn);
  // The turn holding a question's one answer is told which question it is (`foldHelperReports` marks its tail), and
  // shows under the answer what the check of its figures found.
  const here = useRef(null);
  const [checkCall, setCheckCall] = useState("");
  useEffect(() => {
    const tail = here.current?.closest?.('[data-chat-flow-kind="turn-tail"]');
    if (!tail) return undefined;
    const read = () => setCheckCall(tail.getAttribute("data-pramanyx-check-call") || "");
    read();
    const watch = new MutationObserver(read);
    watch.observe(tail, { attributes: true, attributeFilter: ["data-pramanyx-check-call"] });
    return () => watch.disconnect();
  }, []);
  // A question worked by helpers has ONE output: the close the main agent writes once every helper has reported
  // (the user, 2026-11-16: "one main agent that orchestrates sub-agents … synthesises … and then gives one final
  // output"). Its turns' answers — the helpers' and the main agent's own checks — are the work behind that output:
  // not cards with their own follow-ups, what stands out and Right/Wrong (`data-pramanyx-gathered`, below).
  return h("div", { ref: here, ...(helpers.length ? { "data-pramanyx-gathered": "", "data-pramanyx-first-call": helpers[0].call } : {}) },
    checkCall ? h(AnswerCheck, { call: checkCall }) : null,
    h("div", { [TAIL]: "" }),
    helpers.length ? h("div", { "data-pramanyx-helpers": "" },
      h("div", { style: { ...quiet, fontSize: 12, padding: "6px 0 2px" } }, `Worked by ${helpers.length} helper${helpers.length === 1 ? "" : "s"}`),
      helpers.map((helper) => h(Helper, { key: helper.call, ...helper }))) : null);
}

/**
 * The helpers a turn started, in the order they were started: each call to the shell's spawn tool. The end of a turn
 * is told its calls but not their results, so a helper is found by the call that started it; the host half knows
 * which helper each call started (`/pramanyx-helper?call=`).
 */
const SPAWNED = /^subagent(_fork)?$/;

function helpersOf(turn) {
  const out = [];
  for (const step of turn?.steps ?? []) {
    const blocks = step?.data?.entries?.get?.("assistant-step")?.value?.blocks ?? [];
    for (const block of blocks) {
      if (block?.kind !== "tool-call" || !SPAWNED.test(String(block.name))) continue;
      const call = String(block.callId || "");
      if (/^[A-Za-z0-9_-]{1,80}$/.test(call) && !out.some((known) => known.call === call)) {
        out.push({ call, asked: String(argsOf(block).description || "") });
      }
    }
  }
  return out;
}

/**
 * ONE HELPER, AS A ROW OF THE WORK (2026-11-15, reshaped 2026-11-16). A helper works in a conversation of its own;
 * here it is one row — what it was asked, and whether it is still working — that opens to what it was answered:
 * each answer as the work list shows one (its headline, opening to the SQL and the rows), a deep analysis by its
 * report. Not as cards: a helper's answer is a part of the question, not an outcome of its own. Read from what the
 * host half kept (`/pramanyx-helper`), again while the helper works. A helper from before answers were kept shows
 * nothing.
 */
function Helper({ call, asked }) {
  const [found, setFound] = useState(null);
  useEffect(() => {
    let live = true;
    let timer = null;
    let unknown = 0;                 // a start not known after a minute is a helper from before answers were kept
    const look = () => {
      fetch(`/pramanyx-helper?call=${encodeURIComponent(call)}`, { headers: { accept: "application/json" } })
        .then((answer) => (answer.ok ? answer.json() : null))
        .then((got) => {
          if (!live) return;
          setFound(got);
          // Read again while the helper works — and while its start is not yet known here, for a turn still running.
          if (got && (got.known ? !got.done : got.pending && (unknown += 1) < 15)) timer = setTimeout(look, 4000);
        })
        .catch(() => { if (live) timer = setTimeout(look, 8000); });
    };
    look();
    return () => { live = false; if (timer !== null) clearTimeout(timer); };
  }, [call]);
  if (!found || !found.known) return null;
  const answers = found.answers ?? [];
  const note = !found.done ? "working" : answers.length ? `${answers.length} answer${answers.length === 1 ? "" : "s"}` : "no answer";
  return h(Step, { kind: "rows", busy: !found.done, title: found.description || asked || "A helper", note },
    answers.length ? answers.map((answer, i) => (/deep_analysis$/.test(String(answer.tool))
      ? h(Analysis, { key: i, text: answer.text })
      : h(AnswerStep, { key: i, phase: "result", toolName: answer.tool,
                        block: { kind: "tool-call", name: answer.tool, args: answer.args ?? {}, text: answer.text } })))
      : null);
}

/**
 * WHAT THE CHECK OF THE ONE ANSWER FOUND (2026-11-16). The platform held each figure the answer states against the
 * rows of the answers the question gathered — the helpers' and the main agent's own (`pramanyx/govern/gathered.py`).
 * Said in one line under the answer: every figure found, or which were not, each with the clause it is in. A figure
 * worked out from others is not in any answer, and is listed: the reader is told, not left to assume.
 */
function AnswerCheck({ call }) {
  const [said, setSaid] = useState(null);
  useEffect(() => {
    let live = true;
    let timer = null;
    let tries = 0;
    const look = () => {
      fetch(`/pramanyx-answer-check?call=${encodeURIComponent(call)}`, { headers: { accept: "application/json" } })
        .then((answer) => (answer.ok ? answer.json() : null))
        .then((got) => {
          if (!live) return;
          setSaid(got);
          if (got?.state === "pending" && (tries += 1) < 45) timer = setTimeout(look, 4000);
        })
        .catch(() => { if (live) setSaid({ state: "unchecked", detail: "Its check could not be read." }); });
    };
    look();
    return () => { live = false; if (timer !== null) clearTimeout(timer); };
  }, [call]);
  const box = { fontSize: 12, padding: "8px 0 2px", display: "flex", flexDirection: "column", gap: 4 };
  if (!said) return null;
  if (said.state === "pending") return h("div", { "data-pramanyx-check": "pending", style: { ...box, ...quiet } }, "Checking its figures against the answers it was gathered from…");
  if (said.state !== "checked") return h("div", { "data-pramanyx-check": "unchecked", style: { ...box, ...quiet } }, `Its figures were not checked. ${said.detail || ""}`.trim());
  const missing = Array.isArray(said.not_found) ? said.not_found : [];
  const checked = Number(said.checked) || 0;
  if (!checked) return h("div", { "data-pramanyx-check": "none", style: { ...box, ...quiet } }, "It states no figures to check.");
  if (!Number(said.answers)) {
    return h("div", { "data-pramanyx-check": "unread", style: { ...box, ...quiet } },
      "Its figures could not be checked: none of the answers it was gathered from could be read.");
  }
  if (!missing.length) {
    return h("div", { "data-pramanyx-check": "found", style: { ...box, ...quiet } },
      `✓ Every figure in this answer (${checked}) is in the answers it was gathered from.`);
  }
  return h("div", { "data-pramanyx-check": "missing", role: "note", style: box },
    h("div", { style: { color: "#c2410c" } },
      `${missing.length === 1 ? "1 figure" : `${missing.length} figures`} in this answer ${missing.length === 1 ? "is" : "are"} not in the answers it was gathered from — worked out, or not measured:`),
    missing.slice(0, 8).map((figure, i) => h("div", { key: i, style: { display: "flex", gap: 8 } },
      h("span", { style: { fontWeight: 600, whiteSpace: "nowrap" } }, figure.text),
      figure.clause ? h("span", { style: quiet }, `“${figure.clause}”`) : null)),
    missing.length > 8 ? h("div", { style: quiet }, `and ${missing.length - 8} more`) : null);
}

/** A deep analysis a helper ran, by the platform's own report. */
function Analysis({ text }) {
  let got = null;
  try { got = JSON.parse(text); } catch { got = null; }
  const report = typeof got?.report === "string" ? got.report : (typeof got?.report?.summary === "string" ? got.report.summary : "");
  const frame = { margin: "8px 0", fontSize: 13 };
  return h("div", { style: frame },
    h("div", { style: { ...quiet, fontSize: 12, paddingBottom: 6 } }, "Deep analysis"),
    h("div", { style: { whiteSpace: "pre-wrap", overflowWrap: "anywhere", lineHeight: 1.5, maxHeight: 420, overflow: "auto" } },
      report || (got?.status === "running" ? "Still running when the helper last looked." : "The report could not be read here.")),
    h(SkillDoor, { text }));
}

/**
 * SAVE AS A SKILL (punch list 88, 2026-11-18). A finished deep analysis can be kept as a skill — its method, to run
 * again on other values — on the app's own page beside the conversation (`/skills/new`), which shows what it runs and
 * the approved metrics it is held to; only the person's click there keeps it. A quick answer is not a method, so it is
 * offered under a deep analysis only.
 */
export function SkillDoor({ text }) {
  let got = null;
  try { got = JSON.parse(text); } catch { got = null; }
  const investigation = String(got?.investigation_id || "");
  const connection = String(got?.connection || got?.connection_id || "");
  if (!investigation || !connection || got?.status === "running" || got?.error || !hasPane()) return null;
  return h("div", { "data-pramanyx-skill-door": "", style: { display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", paddingTop: 6, fontSize: 13 } },
    h("span", { style: quiet }, "Its method can be kept, to run again on other values."),
    h("button", { type: "button", style: button(false), onClick: () => openBeside("page", pageFor.toSkill(investigation, connection)) },
      "Save as a skill"));
}

/**
 * WRAP UP AND ANSWER (punch list 89, 2026-11-18; the app's words since 2026-12-10). While a deep analysis runs, its row
 * offers to have it take no further step and answer from what it has found — cancelling answers nothing. The running
 * analysis is found among the person's own (`/investigations?mine=1`, the newest running one asking this question) and
 * asked through this coworker's door, as the person. Its report then says it was answered early. The words are the web
 * app's own (`web/lib/wrapUp.ts`): it was "Answer now" and, once pressed, "Answering now" here while the app under the
 * same run said "Wrap up and answer" — and the run does not answer now (the step under way finishes first).
 */
function AnswerNow({ question, investigation = "" }) {
  const [state, setState] = useState("");          // "" | "asking" | "asked" | <what went wrong>
  const ask = async () => {
    setState("asking");
    try {
      // the run itself when the card knows it (a run handed on to the platform: its report card), else found by question
      let id = String(investigation || "");
      if (!id) {
        const listed = await fetch("/pramanyx/investigations?mine=1&limit=20", { headers: { accept: "application/json" } });
        const rows = listed.ok ? await listed.json() : [];
        const running = (Array.isArray(rows) ? rows : []).find((r) => ["running", "pending", "started"].includes(String(r.status))
          && String(r.question || "").trim() === String(question || "").trim());
        id = running ? String(running.id) : "";
      }
      if (!id) { setState("This analysis could not be found running."); return; }
      const answer = await fetch("/pramanyx-answer-now", { method: "POST", headers: { "content-type": "application/json" },
                                                            body: JSON.stringify({ investigation: id }) });
      const got = await answer.json().catch(() => ({}));
      setState(answer.ok ? "asked" : (typeof got.detail === "string" ? got.detail : `Not asked (${answer.status})`));
    } catch (error) {
      setState(error instanceof Error ? error.message : String(error));
    }
  };
  if (state === "asked") return h("div", { "data-pramanyx-answer-now": "asked", style: { ...quiet, fontSize: 12, padding: "2px 0 6px" } },
    WRAPPING_UP);
  return h("div", { "data-pramanyx-answer-now": "", style: { display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", padding: "2px 0 6px", fontSize: 12 } },
    h("button", { type: "button", style: button(false), disabled: state === "asking", onClick: () => { void ask(); },
                  title: WRAP_UP_TITLE, "aria-label": WRAP_UP },
      state === "asking" ? "Asking…" : WRAP_UP),
    state && state !== "asking" ? h("span", { style: { color: "#c2410c" } }, state) : null);
}

/**
 * A DEEP RUN, WHILE IT RUNS (the deep-analysis audit, 2026-12-10). The coworker drew "Asking: <question>" for the whole of
 * a ten-minute run, and its "Wrap up and answer" sat with the work, folded under "Show the work". This is the run as the
 * Data Canvas shows one: how long it has run, each stage it has done in the platform's words, and the wrap-up — in the
 * conversation itself, under the running line, not in the work. The run is the person's own running analysis of this
 * question (or the one named), read every few seconds through this coworker's door until it lands; a question that was
 * not taken to a deep analysis finds none, and shows nothing.
 */
export function LiveDeep({ question, investigation = "" }) {
  const [run, setRun] = useState(null);
  useEffect(() => {
    let live = true;
    let timer = null;
    let id = String(investigation || "");
    const asked = String(question || "").trim();
    const tick = async () => {
      try {
        if (!id && asked) {
          const listed = await fetch("/pramanyx/investigations?mine=1&limit=20", { headers: { accept: "application/json" } });
          const rows = listed.ok ? await listed.json() : [];
          const found = (Array.isArray(rows) ? rows : []).find((r) => ["running", "pending", "started"].includes(String(r.status))
            && String(r.kind || "investigation") === "investigation" && String(r.question || "").trim() === asked);
          id = found ? String(found.id) : "";
        }
        if (id) {
          const read = await fetch(`/pramanyx/investigations/${encodeURIComponent(id)}`, { headers: { accept: "application/json" } });
          const got = read.ok ? runningStages(await read.json()) : null;
          if (!live) return;
          setRun(got);
          if (read.ok && !got) return;                 // it landed: its report is the card at the end of the turn
        }
      } catch { /* read again */ }
      if (live) timer = setTimeout(() => { void tick(); }, 4000);
    };
    void tick();
    return () => { live = false; if (timer !== null) clearTimeout(timer); };
  }, [question, investigation]);
  const place = useRunningPlace();
  const owns = useOwnsRun(run?.id || "");
  if (!run || !owns) return null;
  const panel = h("div", { "data-pramanyx-live-deep": "", style: { display: "flex", flexDirection: "column", gap: 6, padding: "8px 0 10px", fontSize: 13 } },
    h("div", { style: { fontWeight: 600 } }, run.queued ? "A deep analysis, waiting for a free slot" : "Running a deep analysis",
      run.ran ? h("span", { style: { ...quiet, fontWeight: 400 } }, ` · ${run.ran}`) : null),
    run.stages.length ? h("ol", { "aria-label": "Its stages so far", style: { margin: 0, paddingLeft: 20, display: "flex", flexDirection: "column", gap: 2 } },
      run.stages.map((stage, i) => h("li", { key: i, style: quiet }, stage))) : null,
    h("div", { style: { display: "flex", alignItems: "center", gap: 8, ...quiet } },
      h("span", { className: "pramanyx-step-busy", "aria-hidden": "true" }),
      run.queued ? "It starts by itself as a slot frees." : run.stages.length ? "Working on the next stage…" : "Reading the question…"),
    h(AnswerNow, { question, investigation: run.id }));
  // only there: with no running line the turn has ended, and the run's card at the end of the turn says it
  return place ? createPortal(panel, place) : null;
}

/** The place in the conversation under the shell's running line — outside the turn's work, which stays folded — kept
 *  for as long as the run is: put back if the shell draws the line again, taken away when it goes. ONE place, shared by
 *  every card that asks for it: a run's call and the reads that wait on it each draw a card, and two places each
 *  putting itself straight after the line moved each other for ever (2026-12-10, the coworker's page hung). */
let livePlace = null;
let livePlaceUsers = 0;
function useRunningPlace() {
  const [place, setPlace] = useState(null);
  useEffect(() => {
    livePlaceUsers += 1;
    const tend = () => {
      const running = document.querySelector("[data-chat-running]:not([data-holding])");
      if (!running) {
        if (livePlace) { livePlace.remove(); livePlace = null; }
        setPlace(null);
        return;
      }
      // already after the line, in its parent: left where it is, whatever the shell draws between
      const placed = livePlace && livePlace.isConnected && livePlace.parentElement === running.parentElement
        && (running.compareDocumentPosition(livePlace) & Node.DOCUMENT_POSITION_FOLLOWING);
      if (!placed) {
        livePlace = livePlace || document.createElement("div");
        livePlace.setAttribute("data-pramanyx-live-place", "");
        running.insertAdjacentElement("afterend", livePlace);
      }
      setPlace((was) => (was === livePlace ? was : livePlace));
    };
    let timer = null;
    const watch = new MutationObserver(() => { if (timer === null) timer = setTimeout(() => { timer = null; tend(); }, 150); });
    watch.observe(document.body, { childList: true, subtree: true });
    tend();
    return () => {
      watch.disconnect();
      if (timer !== null) clearTimeout(timer);
      livePlaceUsers -= 1;
      if (!livePlaceUsers && livePlace) { livePlace.remove(); livePlace = null; }
    };
  }, []);
  return place;
}

/** The one card that draws a run while it runs: the first to show it, so a run read by two cards is drawn once. */
const liveOwners = new Map();
function useOwnsRun(id) {
  const me = useRef({});
  const [owns, setOwns] = useState(false);
  useEffect(() => {
    if (!id) { setOwns(false); return undefined; }
    if (!liveOwners.has(id)) liveOwners.set(id, me.current);
    setOwns(liveOwners.get(id) === me.current);
    return () => { if (liveOwners.get(id) === me.current) liveOwners.delete(id); };
  }, [id]);
  return owns;
}

/** What an analysis answered early says, under it. */
function AnsweredEarly({ text }) {
  let got = null;
  try { got = JSON.parse(text); } catch { got = null; }
  return got?.answered_early ? h("div", { "data-pramanyx-answered-early": "", style: { ...quiet, fontSize: 12, paddingTop: 4 } },
    String(got.answered_early)) : null;
}

/** The run a deep analysis's result says is still going on in the platform (handed on after its call's time), or "". */
function stillGoing(block) {
  if (!block || block.isError) return "";
  const got = reportOf(resultText(block));
  const facts = got ? reportFacts(got) : null;
  return facts?.running && facts.id ? String(facts.id) : "";
}

const DeepAnalysisCard = inTail(
  // while the call runs, the run's stages and its wrap-up, in the conversation under the running line (`LiveDeep`); after
  // it, while the run it handed on goes on in the platform, its card at the end of the turn offers the wrap-up (2026-12-10:
  // past five minutes the row said "Read an earlier analysis" and nothing in the conversation could wrap the run up)
  (props) => h("div", null, h(ToolStep, props),
    props.phase !== "result" ? h(LiveDeep, { question: argsOf(props.block).question })
      : stillGoing(props.block) ? h(LiveDeep, { question: argsOf(props.block).question, investigation: stillGoing(props.block) })
      : null),
  (props) => (props.phase === "result" && !props.block?.isError
    ? h(DeepReport, { text: resultText(props.block), asked: argsOf(props.block).question, place: props.place })
    : null));

/** An earlier analysis read back (`get_investigation`) — the run a deep analysis handed over while it went on — drawn
 *  as its report once it is one, so a run that outlasted the call ends where every deep analysis ends. */
const EarlierAnalysisCard = inTail(
  // reading a run that goes on waits for it: its stages and wrap-up show while the read waits, as the run's own call's do
  (props) => h("div", null, h(ToolStep, props),
    props.phase !== "result" && argsOf(props.block).investigation_id
      ? h(LiveDeep, { question: "", investigation: argsOf(props.block).investigation_id }) : null),
  // …and a finished run read back whole but cut short on its way to the page is read again here, and drawn when it is a
  // deep analysis's (2026-12-10: a027165c read back complete, its record too long for the page, drew nothing)
  (props) => (props.phase === "result" && !props.block?.isError && readBackDeep(reportOf(resultText(props.block)))
    ? h(DeepReport, { text: resultText(props.block), asked: "", place: props.place, readBack: true })
    : null));

/** A run read back that its card may draw: a deep analysis's record, or one cut short that names its run. */
function readBackDeep(got) {
  return isDeepRecord(got) || Boolean(got?.cut && got.investigation_id);
}

/**
 * EVERY DEEP RUN IN A TURN ENDS DRAWN, ONCE (2026-12-10). A run is read by more than one card in a turn — the call that
 * started it, and each read that waited on it — and the turn ends with its report from whichever is the first to draw
 * it; if that card goes, the next one that reads the run draws it. Kept per end-of-turn place, so a run read again in a
 * later turn is drawn there too.
 */
const runDrawers = new WeakMap();                    // end-of-turn place → (run id → the card that draws it)
const drawerWaiters = new Set();
function useDrawsRun(place, id) {
  const me = useRef({});
  const [draws, setDraws] = useState(!id || !place);
  useEffect(() => {
    if (!id || !place) { setDraws(true); return undefined; }
    if (!runDrawers.has(place)) runDrawers.set(place, new Map());
    const drawers = runDrawers.get(place);
    const claim = () => {
      if (!drawers.has(id)) drawers.set(id, me.current);
      setDraws(drawers.get(id) === me.current);
    };
    drawerWaiters.add(claim);
    claim();
    return () => {
      drawerWaiters.delete(claim);
      if (drawers.get(id) === me.current) {
        drawers.delete(id);
        for (const wake of [...drawerWaiters]) wake();
      }
    };
  }, [place, id]);
  return draws;
}

/**
 * A deep analysis's result as its report reads (the user, 2026-11-23: one output format in the coworker, a Data Canvas
 * and the Ask panel). Until then the coworker drew it as a step whose result was raw JSON, while the platform drew the
 * report. The card says what the platform's report opens with — its headline, its summary, the period it measured — and
 * closes as it does, on its bottom line and its recommended actions; it ends on the foot every answer ends on, whose
 * sources open the whole report beside the conversation (`/report/<id>`, the platform's own report view, as
 * `/chart/<id>` is its chart editor). A result cut short on its way to the page still names its analysis, and opens it.
 */
function DeepReport({ text, asked, place = null, readBack = false }) {
  const [onward, setOnward] = useState(false);
  const [copied, setCopied] = useState(false);
  const [later, setLater] = useState(null);            // the run read again, once it has landed
  const first = reportOf(text);
  const following = first ? reportFacts(first) : null;
  const draws = useDrawsRun(place, following?.id || "");
  // A run still going when its card was drawn is read again until it lands — and read at once, so a run that landed
  // before its turn ended is drawn as the turn ends; the card then says what it found, or why it stopped — the turn
  // that drew it may have ended a minute before the run did. A result cut short on its way is read whole the same way.
  useEffect(() => {
    setLater(null);                                    // another run, or the same one drawn afresh: nothing landed yet
    if (!(following?.running || following?.cut) || !following.id) return undefined;
    return follow(following.id, {
      read: (id, signal) => fetch(`/pramanyx/investigations/${encodeURIComponent(id)}`,
                                  { headers: { accept: "application/json" }, signal }),
      onLanded: (record) => setLater({ ...record, question: record.question || first?.question }),
      firstIn: 0,
    });
  }, [following?.id, following?.running, following?.cut]);
  const got = later || first;
  if (!got || !draws) return null;
  // a record read back cut short is drawn once it has been read whole, and only when it is a deep analysis's
  if (readBack && first?.cut && (!later || !isDeepRecord(later))) return null;
  const { id, connection, running, stopped, handed, why, cut, head, summary, period, closing, recs, sources, message } = reportFacts(got);
  const ended = stopped || handed;                     // no answer of its own: nothing to save, export or copy but why
  const question = String(got.question || asked || "").trim();
  // A run that answered is drawn from its answer envelope, as every answer is (the plan of record, 2026-11-27): the
  // one card, with what only a deep report says — the change and period, the bottom line, the recommended actions —
  // in it. A run still going, stopped or handed on is said as it always was below, as is a result with no envelope.
  const env = !running && !ended ? envelopeOf(got) : null;
  if (env) {
    return h(Exhibit, { answer: { investigation_id: id, connection, answer: head || String(env.headline || ""), question, sql: "" },
                        whole: !cut, asked: question, env, deep: deepOf(reportFacts(got), text) });
  }
  const lead = headlineOf(head);
  const full = id && hasPane() ? () => openBeside("page", pageFor.report(id)) : null;
  const becomes = question && connection && hasPane() ? [
    ...(id && !running && !ended ? [["Save as a skill", pageFor.toSkill(id, connection), "Keep its method, to run again on other values"]] : []),
    ["Schedule it", pageFor.toSchedule(question, connection), "Set this question on a schedule — you choose when, and where the answer goes"],
    ["Keep on a dashboard", pageFor.toKeep(question, connection, id), "Keep it on the connection's dashboard, asked again on a rhythm you choose"],
    ["Make an agent from it", pageFor.toAgent(question, connection), "Draft an agent that answers questions like this one — you read it before it is made"],
  ] : [];
  const copy = () => {
    const words = [head, ended ? why : "", summary, ...period, closing ? `Bottom line: ${closing}` : "", ...recs.map((r) => `- ${r}`)].filter(Boolean).join("\n\n");
    navigator.clipboard?.writeText(words).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });
  };
  const label = { ...quiet, fontSize: 12, fontWeight: 600 };
  return h("div", { "data-pramanyx-deep-report": "", style: { display: "flex", flexDirection: "column", gap: 14, margin: "10px 0 6px", fontSize: 14, lineHeight: 1.6 } },
    h("div", { role: "heading", "aria-level": 3, style: replyStyle },
      head ? rich(lead.head || head) : running ? "The deep analysis is still running"
        : handed ? "The same analysis was already under way"
        : stopped ? "The deep analysis stopped before answering" : cut ? "The deep analysis finished" : "The deep analysis found no answer"),
    h(Caution, { said: lead.cautions }),
    // `reportFacts` keeps no summary that only repeats the headline. Compared here with a `said` this file never had,
    // every deep report with a summary threw, and the shell dropped its card (0faeced → 2026-11-25).
    summary ? prose(summary) : null,
    period.length ? h("div", { style: { ...quiet, fontSize: 12 } }, period.join(" · ")) : null,
    running ? h("div", { style: { ...quiet, fontSize: 13 } }, message || "It goes on in the platform; its report opens here when it is done.") : null,
    // …and it can still be wrapped up from here: the row that offered it is gone once the run is handed to the platform
    // (2026-12-10: a Lux run past five minutes had no "Wrap up and answer" anywhere in the conversation)
    running && id ? h(AnswerNow, { question, investigation: id }) : null,
    // why it stopped, in the platform's own sentence — withheld is said, never implied (2026-11-24)
    stopped ? h("div", { "data-pramanyx-stopped": "" }, why || "No reason was recorded for it.") : null,
    handed ? h("div", { "data-pramanyx-handed": "" }, why || "It was handed the analysis of this question already under way.") : null,
    cut && !head ? h("div", { style: { ...quiet, fontSize: 13 } }, "Its report was too long to read here whole; it opens in full beside the conversation.") : null,
    closing ? h("div", { style: { display: "flex", flexDirection: "column", gap: 6 } },
      h("div", { role: "heading", "aria-level": 4, style: label }, "Bottom line"), prose(closing)) : null,
    recs.length ? h("div", { style: { display: "flex", flexDirection: "column", gap: 6 } },
      h("div", { role: "heading", "aria-level": 4, style: label }, "Recommended actions"),
      h("ul", { style: { margin: 0, paddingLeft: 20, display: "flex", flexDirection: "column", gap: 2 } }, recs.map((r, i) => h("li", { key: i }, rich(r))))) : null,
    h(AnsweredEarly, { text }),
    becomes.length ? h("div", { "data-pramanyx-onward": "", style: { display: "flex", flexDirection: "column" } },
      h("button", { type: "button", className: "pramanyx-fold", "aria-expanded": onward, onClick: () => setOnward((was) => !was) },
        "Follow-ups", h(Fold, { open: onward })),
      onward ? h("div", { role: "group", "aria-label": "What this answer can become",
                          style: { display: "flex", flexWrap: "wrap", gap: 14, padding: "4px 0 2px", fontSize: 13 } },
        becomes.map(([name, path, hint]) => h("button", { key: name, type: "button", className: "pramanyx-link", title: hint,
          onClick: () => openBeside("page", path) }, name))) : null) : null,
    h(Feedback, { answer: { investigation_id: id, connection, answer: head, question }, extras: [
      h("button", { key: "copy", type: "button", className: "pramanyx-icon", "aria-label": copied ? "Copied" : "Copy the answer", title: copied ? "Copied" : "Copy the answer", onClick: copy }, h(Glyph, { d: GLYPH.copy })),
      id && !running && !ended ? h("a", { key: "pdf", className: "pramanyx-icon", download: "", "aria-label": "Download as PDF", title: "Download as PDF",
                                href: `/pramanyx/investigations/${encodeURIComponent(id)}/export?format=pdf` }, h(Glyph, { d: GLYPH.download })) : null,
      // still running, the report opens beside and says so until it lands; done, its sources are the queries it ran
      full ? h("button", { key: "source", type: "button", className: "pramanyx-source",
                           title: running ? "Its report, beside the conversation, once it lands" : "The whole report, each source with its rows and SQL",
                           onClick: full }, running ? "Open the report" : sources ? `${sources} ${sources === 1 ? "source" : "sources"}` : "Report") : null,
      h(OpenInApp, { key: "app", connection }),
    ] }));
}

/** What a deep report says beyond its answer envelope, for the one card (`Exhibit`): its sources, its change and
 *  period, its bottom line and its recommended actions — and the result's text, which says whether it was answered
 *  early. */
function deepOf(facts, text = "") {
  return { sources: facts.sources, period: facts.period, closing: facts.closing, recs: facts.recs, text };
}

/**
 * The turns a helpers question takes after its first: each starts with a helper's report (a helper under Agent mode
 * reports twice — a message, then that it finished). Of a run of them, the turn holding the close keeps its work
 * (folded, as any turn's) and its answers are work (`data-pramanyx-gathered`); every other report turn is
 * bookkeeping and is not shown. The close (`data-pramanyx-close`) is the run's fullest reply that says more than
 * "Waiting" or "Done": found live, 2026-11-16, the synthesis came one turn before the last, which said only that the
 * helpers were done and their figures were "in the reply above".
 */
function foldHelperReports() {
  // The shell draws a report's turn under its own label ("Subtask status updated", "Task message received"), not the
  // notice's words; both are matched, so a later shell that shows the words is still read.
  const REPORT = /(Subtask status updated|Task message received|Agent [A-Za-z0-9-]{8,64} sent a message|Background subagent [A-Za-z0-9-]{8,64} finished)/;
  const BOOKKEEPING = /^\s*(waiting|done)\W*$/i;
  let timer = null;
  const mark = (node, name, on) => { if (on !== node.hasAttribute(name)) { if (on) node.setAttribute(name, ""); else node.removeAttribute(name); } };
  const pass = () => {
    timer = null;
    const reports = new Set();
    for (const row of document.querySelectorAll('[data-chat-flow-kind="turn-trigger"][data-chat-turn]')) {
      if (REPORT.test(row.textContent || "")) {
        mark(row, "data-pramanyx-report", true);
        reports.add(Number(row.getAttribute("data-chat-turn")));
      }
    }
    // Runs of consecutive report turns, and in each the reply that closes it.
    const closeTurn = new Map();      // report turn → the turn holding its run's close (or none yet)
    const closes = new Set();
    for (const first of [...reports].sort((a, b) => a - b)) {
      if (reports.has(first - 1)) continue;
      const run = [];
      for (let t = first; reports.has(t); t += 1) run.push(t);
      const replies = run.flatMap((t) => [...document.querySelectorAll(
        `[data-chat-flow-kind="assistant-step"][data-chat-group-part="response"][data-chat-turn="${t}"]`)]);
      // The fullest reply that is not bookkeeping: the synthesis says more than any remark made after it, and the
      // agent is told to answer an interim report with "Waiting" and a late one with "Done". A later reply wins a tie.
      const said = (reply) => (reply.textContent || "").trim();
      const close = replies.filter((reply) => said(reply) && !BOOKKEEPING.test(said(reply)))
        .reduce((best, reply) => (!best || said(reply).length >= said(best).length ? reply : best), null);
      if (close) closes.add(close);
      const holder = close ? Number(close.getAttribute("data-chat-turn")) : run[run.length - 1];
      for (const t of run) closeTurn.set(t, holder);
      for (const reply of replies) mark(reply, "data-pramanyx-close", reply === close);
      // The question this run answers is the turn before it; its first helper's call is how its check is found.
      const call = document.querySelector(`[data-chat-flow-kind="turn-tail"][data-chat-turn="${first - 1}"] [data-pramanyx-first-call]`)
        ?.getAttribute("data-pramanyx-first-call") || "";
      for (const t of run) {
        const tail = document.querySelector(`[data-chat-flow-kind="turn-tail"][data-chat-turn="${t}"]`);
        if (!tail) continue;
        const wanted = close && t === holder ? call : "";
        if ((tail.getAttribute("data-pramanyx-check-call") || "") !== wanted) {
          if (wanted) tail.setAttribute("data-pramanyx-check-call", wanted); else tail.removeAttribute("data-pramanyx-check-call");
        }
      }
    }
    for (const item of document.querySelectorAll("[data-chat-flow-kind][data-chat-turn]")) {
      const turn = Number(item.getAttribute("data-chat-turn"));
      const kind = item.getAttribute("data-chat-flow-kind");
      if (!reports.has(turn)) continue;
      const holds = closeTurn.get(turn) === turn;
      const reply = kind === "assistant-step" && item.getAttribute("data-chat-group-part") === "response";
      mark(item, "data-pramanyx-waiting", kind !== "turn-trigger" && (!holds || (reply && !closes.has(item))));
      mark(item, "data-pramanyx-gathered", kind === "turn-tail");
    }
  };
  new MutationObserver(() => { if (timer === null) timer = setTimeout(pass, 250); })
    .observe(document.body, { childList: true, subtree: true });
  pass();
}

/**
 * The end-of-turn place for one tool row: the first one after it in the page. Found from the page itself, because
 * the tool row is told its call and the tail its turn, and nothing tells either which of the other it belongs to.
 */
function tailAfter(node) {
  for (const tail of document.querySelectorAll(`[${TAIL}]`)) {
    if (node.compareDocumentPosition(tail) & Node.DOCUMENT_POSITION_FOLLOWING) return tail;
  }
  return null;
}

/** A tool's row in the steps, and its card at the end of the turn: the place every answer and every draft is read.
 *  A function declaration, hoisted: cards built from it at the module's top (`DeepAnalysisCard`) may stand above it
 *  (2026-11-18: as a `const` it was undefined where that card was built, and the plugin failed to load). */
function inTail(Step, Whole) {
  return function TailCard(props) {
  const here = useRef(null);
  const [tail, setTail] = useState(null);
  useEffect(() => {
    // The end of a turn does not exist while the turn is still running, and a live answer arrives long before it:
    // a first version looked for three seconds and gave up, so every card of a live turn stayed folded away. The
    // page is watched instead, for as long as the row lives, and the place is found again if the shell redraws it.
    let timer = null;
    const look = () => {
      timer = null;
      const row = here.current;
      if (!row) return;
      setTail((now) => (now && now.isConnected ? now : tailAfter(row)));
    };
    const watch = new MutationObserver(() => { if (timer === null) timer = setTimeout(look, 200); });
    watch.observe(document.body, { childList: true, subtree: true });
    look();
    return () => { watch.disconnect(); if (timer !== null) clearTimeout(timer); };
  }, []);
  // In the list of steps: the answer as a named row that opens to its SQL and rows. At the end of the turn, once
  // that place exists: the whole card.
  return h("div", { ref: here },
    h(Step, props),
    tail ? createPortal(h(Whole, { ...props, place: tail }), tail) : null);
  };
}

// an `ask` the platform takes to a deep analysis runs as one: its stages and wrap-up show while it runs (`LiveDeep`; a
// question answered directly finds no deep run, and shows nothing more than its row)
const AnswerCard = inTail((props) => h("div", null, h(AnswerStep, props),
  props.phase !== "result" ? h(LiveDeep, { question: argsOf(props.block).question }) : null), (props) => h(Card, props));

/**
 * AN EMAIL, DRAFTED HERE AND SENT BY THE PERSON (2026-11-15). The agent's `draft_email` hands back words; this is
 * where a person reads them, changes them and presses Send. Only that click sends — through this page's own server
 * (`/pramanyx-email`, which presents the person the app handed over) to Pramanyx's `/email/send`, which refuses an
 * agent. What happened is said where it happened: sent to whom, or why not.
 */
/** What an analysis can be attached as: the platform's own exports, never a file the model wrote. */
const ATTACH = [["", "No attachment"], ["pdf", "The analysis as PDF"], ["xlsx", "The analysis as Excel, every row"],
  ["docx", "The analysis as Word"], ["pptx", "The analysis as PowerPoint"]];

/** A draft's own name, for the journal: the one Pramanyx minted when the agent drafted it, the answer's for an
 *  "Email this", and for a draft from before drafts were named, one made from its words — the same after a reload. */
export function draftName(draft) {
  if (draft?.name) return String(draft.name);
  if (draft?.id && /^[A-Za-z0-9_-]{6,40}$/.test(String(draft.id))) return `d-${draft.id}`;
  const text = `${draft?.subject || ""}\n${draft?.body || ""}`;
  let hash = 2166136261;
  for (let i = 0; i < text.length; i += 1) hash = Math.imul(hash ^ text.charCodeAt(i), 16777619);
  return `h-${(hash >>> 0).toString(36)}`;
}

const whenSent = (at) => {
  const d = new Date(at);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
};

export function Draft({ draft }) {
  const [to, setTo] = useState(String(draft?.to || ""));
  const [subject, setSubject] = useState(String(draft?.subject || ""));
  const [body, setBody] = useState(String(draft?.body || ""));
  // The answer whose analysis may ride along — named by the agent when the person asked for it, or the answer an
  // "Email this" was opened from. None known, no attachment is offered.
  const answerId = String(draft?.attach_answer || "");
  const [attach, setAttach] = useState(answerId ? String(draft?.attach_format || "") : "");
  const [state, setState] = useState({ busy: false, said: "" });
  // WHETHER IT WENT is a fact about the email, not about this page: it is read from Pramanyx's journal, under the
  // draft's own name, every time the draft is drawn. Kept in the page alone, a sent email showed as an open draft
  // again after a reload (2026-11-15). `null` until the journal has answered; a draft from before drafts were named
  // is found by its subject.
  const name = draftName(draft);
  const unnamed = !draft?.id && !draft?.name;
  const [sends, setSends] = useState(null);
  const [unread, setUnread] = useState(false);
  const [again, setAgain] = useState(false);
  useEffect(() => {
    let live = true;
    const asked = new URLSearchParams({ draft: name, ...(unnamed && draft?.subject ? { subject: String(draft.subject) } : {}) });
    fetch(`/pramanyx/email/sent?${asked}`, { headers: { accept: "application/json" } })
      .then((answer) => (answer.ok ? answer.json() : Promise.reject(new Error(String(answer.status)))))
      .then((got) => { if (live) setSends(Array.isArray(got?.sends) ? got.sends : []); })
      .catch(() => { if (live) { setSends([]); setUnread(true); } });
    return () => { live = false; };
  }, [name]);
  const field = { width: "100%", boxSizing: "border-box", font: "inherit", fontSize: 13, padding: "6px 8px",
                  border: 0, borderRadius: 6, background: soft, color: "inherit" };
  const frame = { margin: "12px 0", display: "flex", flexDirection: "column", gap: 8, fontSize: 13 };
  const send = async () => {
    setState({ busy: true, said: "" });
    try {
      const answer = await fetch("/pramanyx-email", { method: "POST", headers: { "content-type": "application/json" },
                                                      body: JSON.stringify({ to, subject, body, draft: name,
                                                        ...(attach && answerId ? { attach_answer: answerId, attach_format: attach } : {}) }) });
      const said = await answer.json().catch(() => ({}));
      if (!answer.ok) return setState({ busy: false, said: String(said.detail || `The email was refused (${answer.status}).`) });
      if (!said.sent) return setState({ busy: false, said: String(said.said || "Not sent.") });
      const attached = /, with (.+) attached$/.exec(String(said.said || ""));
      setSends((was) => [{ to: to.trim(), subject, at: new Date().toISOString(), attached: attached ? attached[1] : "" }, ...(was || [])]);
      setAgain(false);
      setState({ busy: false, said: "" });
    } catch {
      setState({ busy: false, said: "The platform is not answering; nothing was sent." });
    }
  };
  if (sends === null) {
    return h("div", { "data-pramanyx-draft": "checking", style: frame },
      h("div", { role: "heading", "aria-level": 4, style: { fontWeight: 600 } }, "Email draft"),
      h("div", { style: quiet }, "Checking whether this was sent…"));
  }
  if (sends.length && !again) {
    // Sent: said as that, with to whom and when — and not as a form that reads as still waiting to be sent.
    return h("div", { "data-pramanyx-draft": "sent", style: frame },
      h("div", { role: "heading", "aria-level": 4, style: { fontWeight: 600 } }, "Email sent"),
      sends.slice(0, 5).map((sent, i) => h("div", { key: `${sent.at}-${i}`, role: i ? undefined : "status" },
        `✓ To ${sent.to}`, whenSent(sent.at) ? ` · ${whenSent(sent.at)}` : "", sent.attached ? ` · with ${sent.attached} attached` : "")),
      sends.length > 5 ? h("div", { style: quiet }, `and ${sends.length - 5} more`) : null,
      h("div", { style: quiet }, `Subject: ${sends[0].subject || subject}`),
      h("div", { style: quiet }, "The email as it went is in the sending account's Sent mail."),
      h("div", null, h("button", { type: "button", className: "pramanyx-link",
        onClick: () => { setTo(""); setState({ busy: false, said: "" }); setAgain(true); } }, "Send to someone else")));
  }
  const ready = /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(to.trim()) && body.trim() && !state.busy;
  return h("div", { "data-pramanyx-draft": "", style: frame },
    h("div", { role: "heading", "aria-level": 4, style: { fontWeight: 600 } }, "Email draft"),
    sends.length ? h("div", { style: quiet }, `Already sent to ${sends.map((sent) => sent.to).slice(0, 3).join(", ")}${sends.length > 3 ? " and others" : ""}.`) : null,
    unread ? h("div", { style: quiet }, "Whether this draft was already sent could not be checked.") : null,
    h("label", { style: { display: "flex", flexDirection: "column", gap: 3 } },
      h("span", { style: quiet }, "To"),
      h("input", { type: "email", value: to, placeholder: "name@example.com", style: field,
                   onChange: (e) => setTo(e.target.value) })),
    h("label", { style: { display: "flex", flexDirection: "column", gap: 3 } },
      h("span", { style: quiet }, "Subject"),
      h("input", { type: "text", value: subject, style: field, onChange: (e) => setSubject(e.target.value) })),
    h("label", { style: { display: "flex", flexDirection: "column", gap: 3 } },
      h("span", { style: quiet }, "Message"),
      h("textarea", { rows: 8, value: body, style: { ...field, resize: "vertical", lineHeight: 1.5 },
                      onChange: (e) => setBody(e.target.value) })),
    answerId ? h("label", { style: { display: "flex", flexDirection: "column", gap: 3 } },
      h("span", { style: quiet }, "Attach"),
      h("select", { value: attach, style: field, onChange: (e) => setAttach(e.target.value) },
        ATTACH.map(([value, label]) => h("option", { key: value || "none", value }, label)))) : null,
    h("div", { style: { display: "flex", alignItems: "center", gap: 10 } },
      h("button", { type: "button", style: primary(!ready), disabled: !ready, onClick: send }, state.busy ? "Sending…" : "Send"),
      state.said ? h("span", { role: "status", style: { color: "#c2410c" } }, `Not sent: ${state.said}`)
        : h("span", { style: quiet }, "Nothing is sent until you press Send.")));
}

/** The draft a `draft_email` call returned, or null. */
function draftOf(block) {
  try {
    const got = JSON.parse(resultText(block) || "{}");
    return got && typeof got.draft === "object" ? got.draft : null;
  } catch {
    return null;
  }
}

const DraftCard = inTail((props) => h(ToolStep, props),
  (props) => (props.phase === "result" && draftOf(props.block) ? h(Draft, { draft: draftOf(props.block) }) : null));

/**
 * A SCHEDULE, SET HERE AND KEPT BY THE PLATFORM (2026-11-15). There is one scheduler, the platform's, and a schedule
 * made in a conversation is one of its automations — so this card draws no copy of it. It names what was set and
 * asks the platform where it stands every time it is drawn (`GET /automations/<id>/schedule`, through the relay):
 * when it runs, in the platform's own words; when next; and whether it is on, waiting for its first run, switched
 * off, ended or gone. The card (below) opens the app's own page of schedules beside the conversation, on this one,
 * where a person changes it, mutes it, runs it now and reads what each run did.
 */
const whenNext = (at) => {
  const d = new Date(at);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
};

/**
 * THE SCHEDULE CARD (2026-11-18; the user: "Design a decent schedule card that deliver good UX … take inspiration … of
 * Genie One", and "the harness should have this element/component already"). It is the harness's own card for a
 * task — the shell's `ScheduleCreateCard`: a soft filled card with a hairline edge, a clock tile, the name and when it
 * runs, the whole card opening the schedule — drawn in the shell's own tokens and with its own buttons and icons, so it
 * reads as the coworker's own. The shell's card cannot be used as it is: it is its own scheduler's, which is off, and
 * there is one scheduler, the platform's. As Genie One's card does, it carries Run now and a menu (Open the schedule,
 * Switch off or on), each the person's own click through this coworker's door, as the person (`/pramanyx-schedule`).
 * Under it, with no frame: what each run does, and the latest run's answer whole, the earlier ones a line each.
 */
let primitivesRead;
/** The shell's own buttons and icons, as its plugins use them; null when this shell has none to lend. */
function primitives() {
  if (primitivesRead === undefined) {
    try { primitivesRead = require("@deepseek-ai/dsh-client-ui-primitives"); } catch { primitivesRead = null; }
  }
  return primitivesRead;
}

function shellIcon(name, size) {
  const Icon = primitives()?.[name];
  return typeof Icon === "function" ? h(Icon, { size }) : null;
}

/** A clock, for a shell that lends no icon. */
const CLOCK = h("svg", { width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.6, "aria-hidden": true },
  h("circle", { cx: 12, cy: 12, r: 9 }), h("path", { d: "M12 7v5l3 2", strokeLinecap: "round" }));

function ShellButton({ children, onClick, disabled, label, title }) {
  const Button = primitives()?.Button;
  const stop = (event) => { event.stopPropagation(); onClick?.(event); };
  if (typeof Button === "function") {
    return h(Button, { variant: "outline", size: "sm", disabled, onClick: stop, "aria-label": label, title }, children);
  }
  return h("button", { type: "button", disabled, onClick: stop, "aria-label": label, title,
                       style: { ...button(false), display: "inline-flex", alignItems: "center", gap: 6, height: 28 } }, children);
}

const SCHEDULE_LOOK = `
.pramanyx-sched { display: flex; flex-direction: column; gap: 8px; margin: 12px 0; font-size: 13px; }
.pramanyx-sched-card {
  --card-fill: var(--dsw-static-neutral-50, color-mix(in srgb, currentColor 4%, transparent));
  --card-hover: var(--dsw-static-neutral-100, color-mix(in srgb, currentColor 7%, transparent));
  box-sizing: border-box; position: relative; width: 100%; padding: 8px 10px; background: var(--card-fill); border: 0;
  border-radius: var(--dsw-radius-lg, 12px); transition: background-color .12s;
}
body[data-ds-dark-theme] .pramanyx-sched-card {
  --card-fill: var(--dsw-alias-bg-layer-1, color-mix(in srgb, currentColor 5%, transparent));
  --card-hover: var(--dsw-alias-bg-layer-2, color-mix(in srgb, currentColor 8%, transparent));
}
@media (hover: hover) { .pramanyx-sched-card:has(.pramanyx-sched-open):hover { background: var(--card-hover); } }
.pramanyx-sched-open { position: absolute; inset: 0; z-index: 1; padding: 0; border: 0; border-radius: inherit;
  background: transparent; cursor: pointer; }
.pramanyx-sched-open:focus-visible { outline: none;
  box-shadow: inset 0 0 0 2px var(--dsw-focus-ring-color, var(--dsw-alias-state-business-primary, currentColor)); }
.pramanyx-sched-row { position: relative; z-index: 2; pointer-events: none; display: flex; align-items: center; gap: 10px;
  min-width: 0; min-height: 44px; }
.pramanyx-sched-leading { box-sizing: border-box; flex: none; width: 40px; height: 40px; display: grid; place-items: center;
  border-radius: 10px; border: 0;
  background: color-mix(in srgb, var(--dsw-static-neutral-00, #fff) 50%, transparent);
  color: var(--dsw-alias-label-secondary, currentColor); }
body[data-ds-dark-theme] .pramanyx-sched-leading { background: color-mix(in srgb, var(--dsw-static-neutral-00, #fff) 5%, transparent); }
.pramanyx-sched-body { flex: auto; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.pramanyx-sched-title { font-size: 13px; font-weight: 500; line-height: 20px; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; }
.pramanyx-sched-when, .pramanyx-sched-status { font-size: 12px; line-height: 18px; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; color: var(--dsw-alias-label-tertiary, currentColor); }
.pramanyx-sched-status[data-tone="due"] { color: var(--dsw-alias-label-secondary, currentColor); }
.pramanyx-sched-status[data-tone="problem"] { color: var(--dsw-alias-state-error-primary, #c2410c); }
.pramanyx-sched-actions { pointer-events: auto; flex: none; position: relative; display: flex; align-items: center; gap: 6px; }
.pramanyx-sched-menu { position: absolute; right: 0; top: calc(100% + 6px); z-index: 5; min-width: 190px; padding: 4px;
  display: flex; flex-direction: column; border-radius: var(--dsw-radius-lg, 10px);
  border: 0; background: var(--dsw-alias-bg-layer-2, Canvas); box-shadow: 0 8px 24px rgba(0, 0, 0, .28); }
.pramanyx-sched-menu button { font: inherit; font-size: 13px; text-align: left; padding: 6px 10px; border: 0;
  border-radius: 6px; background: transparent; color: inherit; cursor: pointer; }
.pramanyx-sched-menu button:hover, .pramanyx-sched-menu button:focus-visible { outline: none;
  background: var(--dsw-alias-interactive-bg-hover, color-mix(in srgb, currentColor 8%, transparent)); }
.pramanyx-sched-what { font-size: 13px; line-height: 1.5; color: var(--dsw-alias-label-secondary, currentColor); }
.pramanyx-sched-earlier { font: inherit; font-size: 12px; text-align: left; padding: 4px 0; border: 0; background: transparent;
  color: var(--dsw-alias-label-tertiary, currentColor); cursor: pointer; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; }
.pramanyx-sched-earlier:hover { color: var(--dsw-alias-label-secondary, currentColor); }
`;

function wearScheduleLook() {
  let style = document.getElementById("pramanyx-schedule-look");
  if (!style) {
    style = document.createElement("style");
    style.id = "pramanyx-schedule-look";
    document.head.appendChild(style);
  }
  style.textContent = SCHEDULE_LOOK;
}

/** A clock that ticks every half minute, so "next run in 28 min" stays true while the card is on the page. */
function useTicking() {
  const [at, setAt] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setAt(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);
  return at;
}

export function Scheduled({ made }) {
  const [now, setNow] = useState(undefined);        // undefined while it is read; null when the schedule is gone
  const [unread, setUnread] = useState(false);
  const [asked, setAsked] = useState(0);             // read again: a run was due, the coworker saw one land, or it was acted on
  const [acting, setActing] = useState("");          // "run" | "on" | "off" while the person's click is answered
  const [problem, setProblem] = useState("");
  const [menu, setMenu] = useState(false);
  const [earlier, setEarlier] = useState(-1);        // which earlier run is open
  const menuAt = useRef(null);
  const at = useTicking();
  useEffect(() => { wearScheduleLook(); }, []);
  useEffect(() => {
    let live = true;
    fetch(`/pramanyx/automations/${encodeURIComponent(made.id)}/schedule`, { headers: { accept: "application/json" } })
      .then((answer) => {
        if (answer.status === 404) return null;
        if (!answer.ok) throw new Error(String(answer.status));
        return answer.json();
      })
      .then((got) => { if (live) { setNow(got); setUnread(false); } })
      .catch(() => { if (live) setUnread(true); });
    return () => { live = false; };
  }, [made.id, asked]);
  useEffect(() => {
    const wait = readAgainIn(now);
    if (wait === null) return undefined;
    const timer = setTimeout(() => setAsked((n) => n + 1), wait);
    return () => clearTimeout(timer);
  }, [now]);
  useEffect(() => {
    // The coworker's own reading of the runs (`plugins/home`, `RunLanded`) says when one landed in a schedule.
    const landed = (event) => { if (!event?.detail?.automation || event.detail.automation === made.id) setAsked((n) => n + 1); };
    window.addEventListener("pramanyx:run-landed", landed);
    return () => window.removeEventListener("pramanyx:run-landed", landed);
  }, [made.id]);
  useEffect(() => {
    if (!menu) return undefined;
    const away = (event) => { if (!menuAt.current?.contains(event.target)) setMenu(false); };
    const escape = (event) => { if (event.key === "Escape") setMenu(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", escape); };
  }, [menu]);

  const act = async (action) => {
    setMenu(false); setActing(action); setProblem("");
    try {
      const answer = await fetch("/pramanyx-schedule", { method: "POST", headers: { "content-type": "application/json" },
                                                         body: JSON.stringify({ automation: made.id, action }) });
      const got = await answer.json().catch(() => ({}));
      if (!answer.ok) throw new Error(typeof got.detail === "string" ? got.detail : String(answer.status));
      if (action === "run" && got.outcome && got.outcome !== "fired") setProblem(got.reason || `It did not run (${got.outcome}).`);
    } catch (error) {
      setProblem(`Not done: ${error instanceof Error ? error.message : String(error)}`);
    } finally {
      setActing("");
      setAsked((n) => n + 1);
    }
  };

  const name = String(now?.name || made.name || "A schedule");
  const when = now && Array.isArray(now.said) && now.said.length ? now.said.join("; ") : String(made.when || "");
  const status = acting === "run" ? "Running now — its answer shows here when it is done"
    : acting ? (acting === "off" ? "Switching off…" : "Switching on…")
    : unread ? "Where it stands could not be read just now"
    : now === undefined ? "Reading where it stands…" : statusWords(now, at);
  const tone = problem || unread ? "problem" : acting || (now && now.state === "on") ? "due" : "";
  const gone = now === null;
  const ended = now?.state === "ended";
  const opens = !gone && hasPane();
  const open = () => openBeside("page", pageFor.schedule(made.id, String(now?.conn_id || made.connection || "")));
  const runs = now && Array.isArray(now.runs) ? now.runs : [];
  const [latest, ...older] = runs;
  const what = whatHappens(now);

  return h("div", { className: "pramanyx-sched", "data-pramanyx-schedule": gone ? "gone" : now?.state || "reading" },
    h("div", { className: "pramanyx-sched-card" },
      opens ? h("button", { type: "button", className: "pramanyx-sched-open", "aria-label": `Open the schedule ${name}`, onClick: open }) : null,
      h("div", { className: "pramanyx-sched-row" },
        h("span", { className: "pramanyx-sched-leading" }, shellIcon("IconClockOutlineRegular", 18) ?? CLOCK),
        h("span", { className: "pramanyx-sched-body" },
          h("span", { className: "pramanyx-sched-title" }, name),
          when ? h("span", { className: "pramanyx-sched-when", title: when }, when) : null,
          h("span", { className: "pramanyx-sched-status", role: "status", "data-tone": tone }, problem || status)),
        gone ? null : h("span", { className: "pramanyx-sched-actions", ref: menuAt },
          h(ShellButton, { onClick: () => { void act("run"); }, disabled: Boolean(acting) || now === undefined,
                           title: "Run it now, once — it spends what a run spends" },
            shellIcon("IconPlayOutlineRegular", 14), acting === "run" ? "Running…" : "Run now"),
          h(ShellButton, { onClick: () => setMenu((was) => !was), disabled: Boolean(acting), label: "More: open the schedule, switch it off or on" },
            shellIcon("IconEllipsisOutlineRegular", 16) ?? "⋯"),
          menu ? h("div", { className: "pramanyx-sched-menu", role: "menu" },
            opens ? h("button", { type: "button", role: "menuitem", onClick: () => { setMenu(false); open(); } }, "Open the schedule") : null,
            ended ? null : now?.state === "off"
              ? h("button", { type: "button", role: "menuitem", onClick: () => { void act("on"); } }, "Switch on")
              : h("button", { type: "button", role: "menuitem", onClick: () => { void act("off"); } }, "Switch off")) : null))),
    what ? h("div", { className: "pramanyx-sched-what" }, what) : null,
    // WHAT EACH RUN FOUND, HERE (2026-11-16: "deliver it here"): the latest whole, the earlier ones a line each.
    latest ? h("div", { "data-pramanyx-runs": "", style: { display: "flex", flexDirection: "column", gap: 4 } },
      h(RunFound, { run: latest, provisional: String(now?.provisional || "") }),
      older.map((run, i) => (earlier === i
        ? h(RunFound, { key: `${run.at}-${i}`, run, provisional: String(now?.provisional || "") })
        : h("button", { key: `${run.at}-${i}`, type: "button", className: "pramanyx-sched-earlier", onClick: () => setEarlier(i) },
            `Ran ${whenNext(run.at)} · ${earlierWords(run)}`)))) : null);
}

/** An earlier run, in a line: its headline, or what it said, or how it went. */
function earlierWords(run) {
  const step = (run.steps ?? []).find((s) => s.answer?.headline || s.said);
  if (step?.answer?.headline) return step.answer.headline;
  if (step?.said) return String(step.said).split("\n")[0].slice(0, 140);
  return run.outcome === "error" ? "did not run" : "open to read";
}

/** The tools that set up a schedule: `schedule` (a sentence, 2026-11-16) and the question-only one it replaced, whose
 *  cards in earlier conversations still draw. */
const SCHEDULES = /^mcp__pramanyx__schedule(_question)?$/;

/**
 * A run's answer, shown as an answer is (2026-11-16, the user: "why is the result not chart or table?"): the headline,
 * then its rows as the chart they chose — one row as figures — with the table a click away, and under it the
 * platform's one line on whether the figures may still change. How it was answered is the analysis's own page.
 */
function RunAnswer({ answer, provisional }) {
  const one = (answer.rows ?? []).length === 1;
  const unsaid = one ? unsaidOf(answer, [answer.headline]) : [];
  return h("div", { "data-pramanyx-run-answer": "", style: { display: "flex", flexDirection: "column", gap: 6 } },
    answer.headline ? h("div", { style: replyStyle }, answer.headline) : null,
    // the rows as the app draws them, the table a click away under "Source data" (`Figure`)
    one ? (unsaid.length ? h(Figures, { answer, only: unsaid }) : null) : h(Figure, { answer }),
    provisional ? h("div", { style: { ...quiet, fontSize: 12 } }, provisional) : null);
}

/** One run of a schedule: when, and what its steps found — an answer as an answer, a write-up as its text, with the
 *  analysis a click away. */
function RunFound({ run, provisional = "" }) {
  const found = (run.steps ?? []).filter((step) => step.answer || step.said);
  const failed = (run.steps ?? []).filter((step) => !["executed", "skipped"].includes(String(step.status)));
  const analysis = (run.steps ?? []).map((step) => step.investigation_id).find(Boolean);
  // A step that handed its analysis to the platform's queue: the run is recorded before the answer exists.
  const answering = (run.steps ?? []).some((step) => step.answering);
  return h("div", { style: { borderTop: `1px solid ${line}`, paddingTop: 6, display: "flex", flexDirection: "column", gap: 6 } },
    h("div", { style: { ...quiet, fontSize: 12 } },
      `Ran ${whenNext(run.at)}`, run.outcome === "paused" ? " · waiting for a person" : run.outcome === "error" ? " · did not run" : ""),
    found.length ? found.map((step, i) => (step.answer ? h(RunAnswer, { key: i, answer: step.answer, provisional })
      : h("div", { key: i, style: { whiteSpace: "pre-wrap", overflowWrap: "anywhere", lineHeight: 1.5 } }, step.said)))
      : h("div", { style: quiet }, run.outcome === "error" ? (run.reason || "It broke before it found anything.")
        : failed.length ? (failed[0].message || "A step did not finish.")
          : answering ? "Still being answered. The answer shows here when it is done." : "It found nothing to say."),
    analysis && hasPane() ? h("div", null, h("button", { type: "button", className: "pramanyx-link",
      onClick: () => openBeside("page", pageFor.receipt(analysis)) }, "How it was answered")) : null);
}

/** The schedule a call made, or null — a call that asked instead (`needs`) or could not (`reason`) made none. */
function scheduleOf(block) {
  try {
    const got = JSON.parse(resultText(block) || "{}");
    return got && got.scheduled !== false && typeof got.id === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(got.id) ? got : null;
  } catch {
    return null;
  }
}

const ScheduleCard = inTail((props) => h(ToolStep, props),
  (props) => (props.phase === "result" && !props.block?.isError && scheduleOf(props.block) ? h(Scheduled, { made: scheduleOf(props.block) }) : null));

/** What a call was given, whichever of the shell's shapes carries it. Nothing readable is an empty object. */
function argsOf(block) {
  const parsed = (raw) => {
    try {
      // The shell hands a call's arguments as the pieces they streamed in as (`chunks`, with `object` once they are
      // whole), as a reader to be called, as a plain object, or as the text they arrived in.
      let given = typeof raw === "function" ? raw() : raw;
      if (given && typeof given === "object" && Array.isArray(given.chunks)) {
        if (given.object && typeof given.object === "object") return given.object;
        given = given.chunks.join("");
      }
      if (given && typeof given === "object") return given;
      const value = JSON.parse(given);
      return value && typeof value === "object" ? value : {};
    } catch {
      return {};
    }
  };
  for (const raw of [block?.args, block?.argsRaw, block?.call?.args, block?.call?.argsRaw]) {
    const found = parsed(raw);
    if (Object.keys(found).length) return found;
  }
  return {};
}

const replyStyle = { fontSize: 14, fontWeight: 400, lineHeight: 1.6, maxWidth: "84ch", overflowWrap: "anywhere" };

const ICONS = {
  // A grid: something was read off the data.
  rows: [["rect", { x: 2, y: 2.5, width: 12, height: 11, rx: 1.5 }], ["path", { d: "M2 6.5h12M6.5 6.5v7" }]],
  // A page: something was read that a person or the platform wrote.
  read: [["path", { d: "M4 2h6l3 3v9H4z" }], ["path", { d: "M6.5 8h4M6.5 10.5h4" }]],
};

function Icon({ kind, busy }) {
  if (busy) return h("span", { className: "pramanyx-step-busy", "aria-hidden": "true" });
  return h("svg", { width: 14, height: 14, viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", strokeWidth: 1.2,
                    strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true", style: { flex: "none", opacity: 0.7 } },
    (ICONS[kind] ?? ICONS.read).map(([tag, attrs], i) => h(tag, { key: i, ...attrs })));
}

/**
 * One step of the work, as a row a person can read down: what was done, in words, and what it came to. It opens
 * when there is something behind it. A row looks pressable before the pointer reaches it.
 */
function Step({ kind, title, note, busy, failed, children }) {
  const [open, setOpen] = useState(false);
  const opens = Boolean(children);
  return h("div", { className: "pramanyx-step", style: { borderRadius: 6, margin: "1px 0", fontSize: 13, background: open && opens ? faint : undefined } },
    h("button", {
      type: "button", disabled: !opens, "aria-expanded": opens ? open : undefined, onClick: () => setOpen((was) => !was),
      style: { display: "flex", gap: 8, alignItems: "center", width: "100%", textAlign: "left", font: "inherit", color: "inherit",
               background: "transparent", border: 0, padding: "7px 10px", cursor: opens ? "pointer" : "default" },
    },
      h(Icon, { kind, busy }),
      h("span", { style: { flex: "1 1 auto", minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", ...(busy ? quiet : {}) } }, title),
      failed ? h("span", { style: { flex: "none", fontSize: 12 } }, "did not work") : note ? h("span", { style: { ...quiet, flex: "none", fontSize: 12 } }, note) : null),
    open && opens ? h("div", { style: { padding: "2px 10px 10px", display: "flex", flexDirection: "column", gap: 10 } }, children) : null);
}

/** An answer in the list of steps: named by what Pramanyx found, opening to the SQL and the rows. */
function AnswerStep(props) {
  const asked = String(argsOf(props.block).question || "");
  if (props.phase !== "result") return h(Step, { kind: "rows", busy: true, title: asked ? `Asking: ${asked}` : "Asking" });
  const refused = props.block?.isError ? turnedDown(resultText(props.block)) : null;
  if (refused) return h(Step, { kind: "rows", title: asked || "Run the automation", note: refused });
  const read = readAnswer(resultText(props.block));
  if (!read || props.block?.isError) {
    return h(Step, { kind: "rows", failed: true, title: asked || "A question" },
      h("pre", { style: { margin: 0, fontSize: 12, whiteSpace: "pre-wrap", overflowWrap: "anywhere" } }, resultText(props.block).slice(0, 2000) || "Nothing came back."));
  }
  const { answer } = read;
  if (answer?.status === "needs_clarification") {
    return h(Step, { kind: "read", title: answer.clarification?.question || asked, note: "needs clarification" });
  }
  const env = envelopeOf(answer);
  if (inWordsOnly(answer) && env && (answer.report || rests(env))) {
    // the platform took it to the analyst, or it rests on results it cites: its card is at the end of the turn
    return h(Step, { kind: "rows", title: headlineOf(env.headline).head || asked || "An answer", note: answer.report ? "deep analysis" : "answered" });
  }
  if (inWordsOnly(answer)) {
    return h(Step, { kind: "rows", title: asked || answer.answer || "A question", note: "no query run" }, h(Words, { answer }));
  }
  const count = typeof answer.row_count === "number" ? answer.row_count : (answer.rows ?? []).length;
  return h(Step, { kind: "rows", title: headlineOf(answer.answer).head || asked || "An answer", note: `${count} ${count === 1 ? "row" : "rows"}` },
    h(Sql, { answer }), h(ResultGrid, { answer, compact: true }));
}

/**
 * Any other Pramanyx tool in the list of steps: named by what it does, opening to what came back. What came back
 * — a metric's definition, an object of the ontology, the Briefing, earlier findings — can be opened beside the
 * conversation, laid out to be read, as a tab that stays while the conversation goes on.
 */
function ToolStep(props) {
  const args = argsOf(props.block);
  const done = props.phase === "result";
  const text = done ? resultText(props.block) : "";
  const id = thingId(props.toolName || "", args);
  let value = null;
  if (done && !props.block?.isError && text) { try { value = JSON.parse(text); } catch { value = null; } }
  const blocked = props.toolName === PREFIX + "get_metric" && (value?.grouped_error || value?.value_error);
  const failed = Boolean(props.block?.isError || blocked);
  const title = blocked ? "Could not verify " + (value.definition?.label || args.name || "the metric")
    : saidOf(props.toolName || "", args, done && !failed);
  const opens = value !== null && typeof value === "object" && hasPane();
  useEffect(() => { if (opens) rememberThing(id, title, value); }, [opens, id, title, text]);
  if (!done) return h(Step, { kind: "read", busy: true, title });
  const refused = failed ? turnedDown(text) : null;
  if (refused) return h(Step, { kind: "read", title, note: refused });
  return h(Step, { kind: "read", title, failed },
    opens ? h("div", null, h("button", { type: "button", style: button(false), onClick: () => openBeside("thing", id) }, "Open beside the conversation")) : null,
    text ? h("pre", { style: { margin: 0, fontSize: 12, whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 320, overflow: "auto" } },
      text.length > 6000 ? `${text.slice(0, 6000)}\n… and ${text.length - 6000} more characters, not shown` : text) : null);
}

/**
 * The steps as one line to read down. The shell lays a turn's work out as a column: the model's own sentence
 * (`assistant-step`), then a group holding the calls it made for it (`data-step-process`), then the next sentence.
 * A rule is drawn down the left of each sentence that is followed by a group, and of each group, with a dot at the
 * sentence — so the sentences read as the plan and the rows under each as what was done for it. The reply itself
 * is a sentence followed by no group, and is left as it is. Matched by the shell's own data attributes; if those
 * change, the column is drawn as the shell draws it.
 */
const STEPS_LOOK = `
/* The model's thinking is not drawn in the conversation (2026-11-18; the user, opening a turn's work: "the thinking part
   … its too verbose" — "Yes, hide them"). Opened, a turn's work is what was done, a line each, and what the agent said;
   every word of its thinking stays in the conversation's Trajectory. The shell marks a thinking part
   \`data-chat-group-part="reasoning"\` and what is said to the person "response". */
[data-chat-flow-kind="assistant-step"][data-chat-group-part="reasoning"] { display: none; }
[data-chat-flow-kind="assistant-step"]:has(+ [data-step-process]),
[data-step-process] {
  position: relative; margin-left: 7px; padding-left: 16px;
  border-left: 1px solid color-mix(in srgb, currentColor 22%, transparent);
}
/* The rule carries on across the gap the shell leaves between one row of the column and the next. */
[data-chat-flow-kind="assistant-step"]:has(+ [data-step-process])::after,
[data-step-process]:has(+ [data-chat-flow-kind="assistant-step"] + [data-step-process])::after {
  content: ""; position: absolute; left: -1px; top: 100%; height: var(--dsh-chat-flow-gap, 12px);
  border-left: 1px solid color-mix(in srgb, currentColor 22%, transparent);
}
[data-chat-flow-kind="assistant-step"]:has(+ [data-step-process])::before {
  content: ""; position: absolute; left: -4px; top: 0.72em; width: 7px; height: 7px; border-radius: 50%;
  background: color-mix(in srgb, currentColor 55%, var(--dsw-alias-bg-base, #111113));
}
/*
 * A group of calls is shown open, without its own "Called tools" fold. The turn already has one fold ("Completed
 * in …"); a second inside it, per group, meant a click for every row before any of the work could be read.
 */
[data-step-process]:has(> div > button[data-process-activity="tools"]) > [data-step-process-body] {
  content-visibility: visible !important; display: block !important; height: auto !important; overflow: visible !important;
}
[data-step-process] > div > button[data-process-activity="tools"] { display: none; }
/*
 * Folding the turn folds all of the work. The shell hides only the calls and leaves what was said between them
 * standing, so a "folded" turn was still a screen of working notes above the answer. A note that leads into
 * hidden calls is part of the work and goes with it; the last thing said — the answer — is followed by no calls
 * and stays.
 */
[data-chat-flow-kind="assistant-step"]:has(+ [data-step-process][hidden]) { display: none; }
/*
 * While a turn runs, its work is folded to one row: the latest call, or what is being said now. The shell keeps a
 * running turn wide open, so a long one pushed the question off the screen before there was an answer to read.
 * A running turn is the one whose fold has no button yet. "Show the work" on the running line opens it all.
 */
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-chat-flow-kind="assistant-step"]:has(+ [data-step-process]),
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-step-process]:has(~ [data-step-process]),
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-step-process] [data-step-process-content] > :not(:last-child):not(:has(.pramanyx-step-busy)),
/* Calls made together finish in any order: the row shown is the last one still running, and the last row only when none is. */
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-step-process] [data-step-process-content] > :has(.pramanyx-step-busy):has(~ * .pramanyx-step-busy),
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-step-process] [data-step-process-content]:has(.pramanyx-step-busy) > :last-child:not(:has(.pramanyx-step-busy)) {
  display: none;
}
.pramanyx-live-work {
  position: absolute; right: 0; top: 2px; font: inherit; font-size: 12px; padding: 2px 10px; border-radius: 4px;
  cursor: pointer; color: inherit; border: 1px solid color-mix(in srgb, currentColor 22%, transparent);
  background: transparent;
}
/*
 * A verified comparison is the explanation. A generated close can invent
 * attribution even after the replay explicitly withheld it.
 */
[data-step-process]:has([data-comparison-result]) + [data-chat-flow-kind="assistant-step"],
[data-chat-flow-kind="assistant-step"][data-repeated-clarification],
[data-chat-flow-kind="assistant-step"]:has(+ [data-chat-flow-kind="turn-tail"] [data-verified-comparison]) { display: none; }
/*
 * In ordinary answers the agent's own closing reply is shown, an answer card or not (the owner, 2026-12-10). Until then a turn
 * with an answer drawn hid the reply as a "closing remark" — and a follow-up whose reply WAS the answer ("Sep, Oct and
 * Nov are not complete … the best complete cohort is August, 20.9%") showed only the card of the one figure it had
 * asked along the way (the deep-analysis audit, 2b). A question worked by helpers keeps its own rule: its output is
 * the close their reports end on (below), and the turn that started them says only that it did.
 */
[data-chat-flow-kind="assistant-step"]:not([data-pramanyx-close]):has(+ [data-chat-flow-kind="turn-tail"] [data-pramanyx-helpers] > *) { display: none; }
/*
 * A QUESTION WORKED BY HELPERS HAS ONE OUTPUT (2026-11-16). Its helpers are rows of the work under the question; the
 * answers drawn in its turns — the main agent's own checks among them — are not shown as cards, since each card is an
 * outcome of its own (its follow-ups, what stands out, Right and Wrong); the reports' turns are bookkeeping and are
 * not shown; and the main agent's close, once every helper has reported, is the output.
 */
[data-pramanyx-gathered] [data-pramanyx-answers] { display: none; }
[data-pramanyx-report], [data-pramanyx-waiting] { display: none; }
/* The close is the output wherever in its turn it was said — before more steps, too — so the work's fold and its
 * column line do not take it in. */
[data-chat-flow-kind="assistant-step"][data-pramanyx-close] {
  display: block !important; margin-left: 0 !important; padding-left: 0 !important; border-left: 0 !important;
}
[data-chat-flow-kind="assistant-step"][data-pramanyx-close]::before,
[data-chat-flow-kind="assistant-step"][data-pramanyx-close]::after { content: none !important; }
/*
 * An answer's own controls. An icon is plain until pointed at; a mark after a sentence is a small edged chip that
 * opens what the sentence stood on; a quiet link opens something behind the answer.
 */
.pramanyx-icon {
  width: 30px; height: 30px; border-radius: 4px; cursor: pointer; padding: 0; border: 0; background: transparent;
  display: inline-flex; align-items: center; justify-content: center; color: inherit; opacity: 0.62;
}
.pramanyx-icon:hover, .pramanyx-icon:focus-visible, .pramanyx-icon[aria-pressed="true"], .pramanyx-icon[aria-expanded="true"] {
  opacity: 1; background: color-mix(in srgb, currentColor 8%, transparent);
}
.pramanyx-icon:disabled { cursor: default; opacity: 0.3; }
/* the PDF is a link: inside the app's answer view, the app's own link colour would turn it blue */
a.pramanyx-icon { color: inherit; }
.pramanyx-mark {
  font: inherit; font-size: 12px; line-height: 18px; height: 20px; padding: 0 6px; margin: 0 0 0 4px; border-radius: 4px;
  cursor: pointer; color: inherit; vertical-align: 1px; white-space: nowrap;
  background: color-mix(in srgb, currentColor 9%, transparent); border: 0;
}
.pramanyx-mark:hover, .pramanyx-mark:focus-visible { background: color-mix(in srgb, currentColor 16%, transparent); }
.pramanyx-ask {
  font: inherit; font-size: 13px; color: inherit; text-align: left; background: transparent; border: 0; cursor: pointer;
  border-radius: 6px; padding: 8px 10px; margin: 0 -10px; opacity: 0.86;
}
.pramanyx-ask:hover, .pramanyx-ask:focus-visible { opacity: 1; background: color-mix(in srgb, currentColor 5%, transparent); }
.pramanyx-link {
  font: inherit; font-size: 12px; color: inherit; opacity: 0.68; background: transparent; border: 0; padding: 4px 0; cursor: pointer;
  text-decoration: underline dotted color-mix(in srgb, currentColor 45%, transparent); text-underline-offset: 3px;
}
.pramanyx-link:hover, .pramanyx-link:focus-visible, .pramanyx-link[aria-expanded="true"] { opacity: 1; }
.pramanyx-fold {
  align-self: flex-start; display: inline-flex; align-items: center; gap: 6px; font: inherit; font-size: 12px; color: inherit;
  opacity: 0.68; background: transparent; border: 0; padding: 4px 0; cursor: pointer;
}
.pramanyx-fold:hover, .pramanyx-fold:focus-visible, .pramanyx-fold[aria-expanded="true"] { opacity: 1; }
.pramanyx-source {
  font: inherit; font-size: 13px; color: inherit; height: 30px; padding: 0 8px; margin-left: 4px; border: 0; border-radius: 4px;
  background: transparent; cursor: pointer; opacity: 0.8;
}
.pramanyx-source:hover, .pramanyx-source:focus-visible, .pramanyx-source[aria-expanded="true"] { opacity: 1; background: color-mix(in srgb, currentColor 8%, transparent); }
.pramanyx-receipt, .pramanyx-difference {
  --edge: color-mix(in srgb, currentColor 16%, transparent);
  --subtle: var(--dsw-alias-label-secondary);
  --action: var(--dsw-alias-link);
  font-size: 14px; line-height: 1.45; overflow-wrap: anywhere; font-variant-numeric: tabular-nums;
  min-width: 0; max-width: 100%;
}
.pramanyx-receipt { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; }
.pramanyx-receipt small, .pramanyx-difference small { color: var(--subtle); font-size: 13px; }
.pramanyx-receipt button, .pramanyx-difference button {
  font: inherit; cursor: pointer; background: transparent; border: 0; border-radius: 6px;
  padding: 5px 8px; min-height: 32px; text-align: left; color: inherit;
}
.pramanyx-receipt button { color: var(--action); font-size: 13px; padding-inline: 4px; }
.pramanyx-receipt button:hover, .pramanyx-difference button:hover {
  background: color-mix(in srgb, currentColor 7%, transparent);
}
.pramanyx-receipt button:focus-visible, .pramanyx-difference :focus-visible { outline: 2px solid var(--action); }
.pramanyx-difference { display: grid; grid-template-columns: minmax(0,1fr); gap: 8px; }
.pramanyx-difference header, .pramanyx-difference button, .pramanyx-difference summary {
  display: flex; align-items: center; gap: 10px; justify-content: space-between;
}
.pramanyx-difference header { flex-wrap: wrap; font-weight: 600; }
.pramanyx-difference header strong { font-size: 15px; }
.pramanyx-difference button { width: 100%; border-radius: 0; border-bottom: 1px solid var(--edge); min-height: 42px; }
.pramanyx-difference button small { flex: 0 0 45px; text-align: left; }
.pramanyx-difference button span { flex: 1; min-width: 0; }
.pramanyx-difference button strong { max-width: 46%; }
.pramanyx-difference button::after { content: "›"; color: var(--action); font-size: 18px; }
.pramanyx-difference summary { cursor: pointer; font-size: 13px; justify-content: flex-start; }
.pramanyx-difference summary::-webkit-details-marker { display: none; }
.pramanyx-difference summary::after { content: "⌄"; margin-inline-start: auto; }
.pramanyx-difference details[open] summary::after { transform: rotate(180deg); }
.pramanyx-difference details > div { margin-top: 8px; color: var(--subtle); font-size: 13px; }
.pramanyx-difference [role="note"] { font-size: 13px; border-left: 2px solid var(--subtle); padding-left: 10px; }
@media (pointer: coarse) { .pramanyx-receipt button, .pramanyx-difference summary { min-height: 44px; } }
.pramanyx-step-busy {
  flex: none; width: 12px; height: 12px; border-radius: 50%; box-sizing: border-box;
  border: 1.5px solid currentColor; border-right-color: transparent; opacity: 0.7;
  animation: pramanyx-step-turn 0.9s linear infinite;
}
@keyframes pramanyx-step-turn { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { /*
 * While a turn runs, its work is folded to one row: the latest call, or what is being said now. The shell keeps a
 * running turn wide open, so a long one pushed the question off the screen before there was an answer to read.
 * A running turn is the one whose fold has no button yet. "Show the work" on the running line opens it all.
 */
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-chat-flow-kind="assistant-step"]:has(+ [data-step-process]),
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-step-process]:has(~ [data-step-process]),
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-step-process] [data-step-process-content] > :not(:last-child):not(:has(.pramanyx-step-busy)),
/* Calls made together finish in any order: the row shown is the last one still running, and the last row only when none is. */
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-step-process] [data-step-process-content] > :has(.pramanyx-step-busy):has(~ * .pramanyx-step-busy),
:root:not([data-pramanyx-live-work="open"]) [data-chat-flow-kind="turn-process"]:not(:has(button[data-turn-process])) ~ [data-step-process] [data-step-process-content]:has(.pramanyx-step-busy) > :last-child:not(:has(.pramanyx-step-busy)) {
  display: none;
}
.pramanyx-live-work {
  position: absolute; right: 0; top: 2px; font: inherit; font-size: 12px; padding: 2px 10px; border-radius: 4px;
  cursor: pointer; color: inherit; border: 1px solid color-mix(in srgb, currentColor 22%, transparent);
  background: transparent;
}
.pramanyx-step-busy { animation: none; } }
`;

function wearStepsLook() {
  let style = document.getElementById("pramanyx-steps-look");
  if (!style) {
    style = document.createElement("style");
    style.id = "pramanyx-steps-look";
    document.head.appendChild(style);
  }
  style.textContent = STEPS_LOOK;
}

/**
 * The control that opens a running turn's work, on the shell's own running line. The line is the shell's and has
 * no place for a plugin, so the button is put there by hand and put back if the shell redraws the line. Whether
 * the work is open is kept on the page's root and forgotten when the run ends: the next run starts folded.
 */
function foldRunningWork() {
  const root = document.documentElement;
  const KEY = "data-pramanyx-live-work";
  const words = () => (root.getAttribute(KEY) === "open" ? "Hide the work" : "Show the work");
  const tend = () => {
    const running = document.querySelector("[data-chat-running]:not([data-holding])");
    if (!running) { if (root.hasAttribute(KEY)) root.removeAttribute(KEY); return; }
    let control = running.querySelector(":scope > .pramanyx-live-work");
    if (!control) {
      control = document.createElement("button");
      control.type = "button";
      control.className = "pramanyx-live-work";
      control.addEventListener("click", () => {
        if (root.getAttribute(KEY) === "open") root.removeAttribute(KEY); else root.setAttribute(KEY, "open");
        control.textContent = words();
      });
      running.appendChild(control);
    }
    if (control.textContent !== words()) control.textContent = words();
  };
  new MutationObserver(tend).observe(document.body, { childList: true, subtree: true });
  tend();
}

/**
 * THE SHELL'S BOOKKEEPING IS NOT A STEP (audit R10, 2026-12-09: "Tools updated · 9 added" and "Reached for more tools" read
 * as work). The shell writes a row each time the list of tools it holds changes — a group the platform lists once a
 * conversation needs it (`pramanyx/mcp/server.py`, `more_tools`). It is the shell's record of its own list, and stays in
 * the conversation's Trajectory; in the conversation it is not drawn. Found by the shell's own words for it, in the
 * English it is drawn in; a row whose words change is drawn as before.
 */
export const TOOL_LIST_ROW = /^(Tools updated|Tool added: |Tool removed: )/;

function hideToolListRows() {
  const MARK = "data-pramanyx-tool-list";
  const tend = () => {
    // the row is the innermost element of the shell's row class whose words begin with the shell's words for it
    const rows = [...document.querySelectorAll('[class*="_root"]:not([' + MARK + '])')]
      .filter((el) => TOOL_LIST_ROW.test((el.textContent || "").trim()));
    for (const row of rows) if (!rows.some((other) => other !== row && row.contains(other))) row.setAttribute(MARK, "");
  };
  let timer = null;
  new MutationObserver(() => { if (timer === null) timer = setTimeout(() => { timer = null; tend(); }, 150); })
    .observe(document.body, { childList: true, subtree: true, characterData: true });
  if (!document.getElementById("pramanyx-tool-list-rows")) {
    const style = document.createElement("style");
    style.id = "pramanyx-tool-list-rows";
    style.textContent = `[${MARK}] { display: none !important; }`;
    document.head.appendChild(style);
  }
  tend();
}

/** A step that is bookkeeping, not work: drawn as nothing (`hideToolListRows`). */
const NoStep = () => null;

const SAID = "pramanyx.coworker.said.";

async function say(path, body) {
  const answer = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  if (!answer.ok) throw new Error(String(answer.status));
  return answer.json().catch(() => ({}));
}

/**
 * Was this right? The one thing a card writes. It goes to Pramanyx as the app's own control sends it: the
 * judgement to the answer's record, and — when a person says what was wrong, or gives the SQL that would have
 * been right — a verdict that later answers on the connection are given. What was said is remembered in this
 * browser by the answer's id, so a card reopened later says what was said and does not ask again. It is drawn as
 * two icons at the foot of the answer; `extras` are the answer's other controls, which share that one row.
 */
function Feedback({ answer, extras = null }) {
  const id = String(answer.investigation_id || "");
  const connection = String(answer.connection || "");
  const kept = () => { try { return localStorage.getItem(SAID + id) || ""; } catch { return ""; } };
  const [said, setSaid] = useState(kept);
  const [asking, setAsking] = useState(false);
  const [note, setNote] = useState("");
  const [fix, setFix] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const settle = (what) => { try { localStorage.setItem(SAID + id, what); } catch { /* said for this visit */ } setSaid(what); };
  const judge = async (verdict) => {
    setBusy(true); setFailed(false);
    try {
      const got = await say("/pramanyx-feedback", { connection, answer: id, verdict });
      if (verdict === "helpful") settle(got.accepted ? "right-kept" : "right");
      else { settle("wrong"); setAsking(true); }
    } catch { setFailed(true); } finally { setBusy(false); }
  };
  const explain = async () => {
    setBusy(true); setFailed(false);
    try {
      await say("/pramanyx-verdict", {
        connection, answer: id, verdict: fix.trim() ? "correct" : "reject", note: note.trim(),
        headline: answer.answer || "", sql: answer.sql || "", corrected_sql: fix.trim(),
      });
      settle(fix.trim() ? "corrected" : "explained"); setAsking(false);
    } catch { setFailed(true); } finally { setBusy(false); }
  };

  const SAYS = {
    "right": "You said this was right. Recorded.",
    "right-kept": "You said this was right. It is kept as an accepted answer.",
    "wrong": "You said this was wrong. Recorded.",
    "explained": "You said this was wrong, and why. Later answers on this connection are given it.",
    "corrected": "You gave the SQL that would have been right. Later answers on this connection are given it.",
  };
  const field = { font: "inherit", fontSize: 12, color: "inherit", background: soft, border: 0,
                  borderRadius: 4, padding: "6px 8px", width: "100%", boxSizing: "border-box", resize: "vertical" };
  const canJudge = Boolean(id && connection);
  return h("div", { style: { fontSize: 12, display: "flex", flexDirection: "column", gap: 8 } },
    h("div", { style: { display: "flex", flexWrap: "wrap", gap: 2, alignItems: "center" } },
      canJudge && !said ? h("button", { type: "button", className: "pramanyx-icon", disabled: busy, "aria-label": "This was right", title: "This was right", onClick: () => judge("helpful") }, h(Glyph, { d: GLYPH.right })) : null,
      canJudge && !said ? h("button", { type: "button", className: "pramanyx-icon", disabled: busy, "aria-label": "This was wrong", title: "This was wrong", onClick: () => judge("unhelpful") }, h(Glyph, { d: GLYPH.wrong })) : null,
      extras),
    canJudge && said && !asking ? h("div", { style: quiet }, SAYS[said] ?? SAYS.right) : null,
    asking ? h("div", { style: { display: "flex", flexDirection: "column", gap: 8 } },
      h("div", { style: quiet }, SAYS.wrong),
      h("label", { htmlFor: `why-${id}` }, "What was wrong?"),
      h("textarea", { id: `why-${id}`, rows: 2, value: note, onChange: (e) => setNote(e.target.value), style: field }),
      h("label", { htmlFor: `fix-${id}` }, "The SQL that would have been right, if you have it"),
      h("textarea", { id: `fix-${id}`, rows: 3, value: fix, onChange: (e) => setFix(e.target.value), style: { ...field, fontFamily: "ui-monospace, monospace" } }),
      h("div", { style: { display: "flex", gap: 8 } },
        h("button", { type: "button", disabled: busy || !(note.trim() || fix.trim()), style: button(false), onClick: explain }, "Record it"),
        h("button", { type: "button", disabled: busy, style: button(false), onClick: () => setAsking(false) }, "Leave it at wrong"))) : null,
    failed ? h("div", null, "That was not recorded. Try again.") : null);
}

const OBJECTS_SHOWN = 3;

const GLYPH = {
  edit: ["M11.2 2.6l2.2 2.2-7.6 7.6-3 .8.8-3z", "M9.8 4l2.2 2.2"],
  table: ["M2.5 3.5h11v9h-11z", "M2.5 6.5h11M2.5 9.5h11M6.5 3.5v9"],
  download: ["M8 2.5v7.5M5 7.5l3 3 3-3", "M3 13.5h10"],
  copy: ["M5.5 5.5h8v8h-8z", "M10.5 5.5V3a.5.5 0 00-.5-.5H3a.5.5 0 00-.5.5v7a.5.5 0 00.5.5h2.5"],
  right: ["M5 7.2v6.3H2.8V7.2z", "M5 7.2l2.6-4.7c1 0 1.7.7 1.7 1.7v2.2h3a1 1 0 011 1.2l-.9 4.4a1.3 1.3 0 01-1.3 1.1H5"],
  wrong: ["M11 8.8V2.5h2.2v6.3z", "M11 8.8l-2.6 4.7c-1 0-1.7-.7-1.7-1.7V9.6h-3a1 1 0 01-1-1.2l.9-4.4A1.3 1.3 0 014.9 2.9H11"],
  // a box with an arrow leaving it: open this in the app
  open: ["M9.5 2.5h4v4", "M13.5 2.5L7.5 8.5", "M12 9.5v3.5a.5.5 0 01-.5.5h-8a.5.5 0 01-.5-.5v-8a.5.5 0 01.5-.5H7"],
};
const Glyph = ({ d }) => h("svg", { width: 15, height: 15, viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", strokeWidth: 1.3, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true" },
  d.map((path, i) => h("path", { key: i, d: path })));

/**
 * "Open in Pramanyx" (audit R10, 2026-12-09): the same conversation in the app, from the foot of every answer here
 * (`./handoff.js`). It opens where the nine dots open the app, in this tab, and the app's nine dots lead back.
 */
function OpenInApp({ connection }) {
  const here = useRef(null);
  const [href, setHref] = useState("");
  useEffect(() => { setHref(appConversation(appOrigin(), sessionOf(here.current), connection)); }, [connection]);
  return h("a", { ref: here, className: "pramanyx-icon", href: href || undefined, target: "_top", rel: "noopener noreferrer",
                  "data-pramanyx-open-in-app": "", "aria-label": "Open in Pramanyx", title: "Open this conversation in Pramanyx",
                  style: href ? undefined : { visibility: "hidden" } }, h(Glyph, { d: GLYPH.open }));
}

/**
 * Write a question into the question box, for the person to send or change. The shell hands the box's own setter
 * only to what it mounts above the box on the first screen, so here the box is found in the page and typed into as
 * a person would. False when there is no box to find; the caller then leaves the question on the clipboard.
 */
function draft(question) {
  const seat = document.querySelector("[data-composer-seat]") ?? document;
  const box = seat.querySelector("textarea");
  if (box) {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(box, question);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    box.focus();
    return true;
  }
  const field = seat.querySelector('[contenteditable="true"], [contenteditable=""], [role="textbox"]');
  if (!field) return false;
  field.focus();
  document.execCommand("selectAll");
  return document.execCommand("insertText", false, question);
}

/** Words the platform wrote, with what it marked `**decisive**` set bold. Nothing else in them is read as markup. */
/** Text written as markdown, as blocks: a run of "- " lines is a list, a blank line ends a paragraph; bold inside both. */
function prose(text) {
  const blocks = [];
  let para = [], items = [];
  const flush = () => {
    if (para.length) blocks.push(h("p", { key: blocks.length, style: { margin: 0 } }, rich(para.join(" "))));
    if (items.length) blocks.push(h("ul", { key: blocks.length, style: { margin: 0, paddingLeft: 20, display: "flex", flexDirection: "column", gap: 2 } },
      items.map((item, i) => h("li", { key: i }, rich(item)))));
    para = []; items = [];
  };
  for (const raw of String(text || "").split("\n")) {
    const line = raw.trim();
    const bullet = /^[-*•]\s+(.*)$/.exec(line);
    if (!line) { flush(); continue; }
    if (bullet) { if (para.length) flush(); items.push(bullet[1]); continue; }
    if (items.length) flush();
    para.push(line);
  }
  flush();
  return h("div", { style: { display: "flex", flexDirection: "column", gap: 8 } }, blocks);
}

/** Words with what was marked `**bold**` set bold — a figure or a name, never a whole sentence — and text in backticks
 *  set as code, not shown with its marks (the platform's one rule, `web/lib/answerTitle.ts`). */
function rich(text) {
  return String(text || "").split(/(\*\*[^*]+\*\*|`[^`\n]+`)/g).filter(Boolean).map((piece, i) => {
    if (piece.startsWith("**") && piece.endsWith("**") && piece.length > 4) {
      return boldable(piece.slice(2, -2)) ? h("strong", { key: i, style: { fontWeight: 600 } }, piece.slice(2, -2)) : piece.slice(2, -2);
    }
    if (piece.startsWith("`") && piece.endsWith("`") && piece.length > 2) {
      return h("code", { key: i, style: { fontFamily: "var(--dsw-font-mono, ui-monospace, monospace)", fontSize: "0.9em", background: inlineCode, borderRadius: 4, padding: "0 4px" } }, piece.slice(1, -1));
    }
    return piece;
  });
}

/**
 * One row of numbers is a figure, not a chart and not a one-line table: each number set large under its name, and
 * what is not a number said beside it. The Data Canvas shows a single-row answer this way. Set out plainly, never in
 * a box, and only the figures the answer's words leave out (`only`): one its headline states is not said twice.
 */
function Figures({ answer, only = null }) {
  const columns = answer.columns ?? [], row = (answer.rows ?? [])[0] ?? [];
  const numeric = numericColumns(columns, answer.rows ?? []);
  const units = unitsOf(answer);
  return h("div", { style: { display: "flex", flexWrap: "wrap", gap: "14px 36px", padding: "2px 0 4px" } },
    columns.map((c, i) => (only && !only.includes(i) ? null : h("div", { key: c, style: { minWidth: 0 } },
      h("div", { style: { ...quiet, fontSize: 12 } }, labelOf(c)),
      // The short form to read, the whole figure on hover: €56.93m, and 56,931,850.61 behind it.
      h("div", { title: numeric[i] ? shown(row[i], true, units[c]) : undefined,
                 style: { fontSize: numeric[i] ? 22 : 15, fontWeight: 600, lineHeight: 1.3, fontVariantNumeric: "tabular-nums", overflowWrap: "anywhere" } },
        shown(row[i], numeric[i], units[c], true))))));
}

/**
 * The figures of a one-row answer its words do not already state (the user, 2026-11-20, of "Netflix titles sheet
 * contains 8,807 rows" over a box saying 8,807 again: "Do you think its neccessary to have a block for a single
 * figure? We must some logic here.."). The platform's own rule (`web/lib/statedFigures.ts`): none when the words
 * state every measure.
 */
function unsaidOf(answer, words) {
  return unstatedFigures(answer.columns ?? [], (answer.rows ?? [])[0] ?? [], words.filter(Boolean).join(" "));
}

/**
 * An answer, laid out to be read: what was found, said in a headline and a few sentences the platform wrote from
 * the rows; then the exhibit — a title, the chart, and three icons in its corner (take the rows away, see them as
 * a table, change how they are drawn); then what stands out. What a sentence stood on is a small mark at its end,
 * and opens the app's own page for it beside the conversation. Everything else an answer can show is one quiet
 * row at its foot. Nothing here is a second telling: every word is the platform's, and every number is from the rows.
 */
export function headlineOf(text) {
  // The platform's one rule (`web/lib/answerTitle.ts`, 2026-11-23): the answer's first line, or its first sentence when
  // that is long, without the marks a heading has no use for; a caution written onto it ("— caution: …") said apart,
  // in the amber line; a lead-in, a list or a table no title at all. The rest is drawn as paragraphs and a list (`prose`).
  const { title, cautions, rest } = answerTitleOf(String(text || ""));
  return { head: title, cautions, rest };
}

/** The amber line under an answer's headline: what the platform cautioned about it, or found wrong with it. */
function Caution({ said }) {
  const text = said.filter(Boolean).join(" ");
  return text ? h("div", { role: "alert", style: { display: "flex", gap: 8, alignItems: "baseline", padding: "8px 10px", borderRadius: 6,
                                                   background: "color-mix(in srgb, #e5a50a 14%, transparent)" } },
    h("span", { "aria-hidden": "true", style: { fontWeight: 600 } }, "!"),
    h("span", null, text)) : null;
}

/**
 * An answer's rows as the app draws them (`./web.js` → `web/components/answer/ResultFigure`): its caption and source
 * line, the chart — or the table, when the rows want one, or as the person set it up in the app's chart editor (`viz`) —
 * with the chart card's own hover pencil, which opens that editor beside the conversation for a stored answer (`edit`;
 * an answer never stored, or a result cited inside one, offers no editor). Its "Source data" opens the rows in place, in
 * the app's own table (2026-11-30: the card's own box, corners, title row and labels were a copy, and drifted).
 */
function Figure({ answer, viz = null, edit = "", asked = "" }) {
  const [table, setTable] = useState(false);
  return h("div", { "data-pramanyx-figure": "", style: { display: "flex", flexDirection: "column", gap: 8, minWidth: 0 } },
    h(WebFigure, {
      question: String(answer.question || asked || ""), columns: answer.columns ?? [], rows: answer.rows ?? [], sql: answer.sql || null,
      chartType: answer.chart_type ?? null, chartConfig: { ...(answer.chart_config ?? {}), column_units: unitsOf(answer) },
      onShowSource: () => setTable((was) => !was),
      onEdit: hasPane() && edit ? () => openBeside("page", `/chart/${encodeURIComponent(edit)}`) : null,
      settings: viz, connection: String(answer.connection || answer.receipt?.artifact?.conn_id || ""),
    }),
    table ? h(ResultGrid, { answer }) : null);
}

/** A section's label, on the platform's scale (12). */
const Label = ({ children }) => h("div", { role: "heading", "aria-level": 4, style: { ...quiet, fontSize: 12, fontWeight: 600 } }, children);

/**
 * AN ANSWER, LAID OUT TO BE READ — one card for a quick answer and a deep one alike (the plan of record, 2026-11-27: one
 * answer object, drawn the same way everywhere). Drawn from the answer envelope (`env`, `envelope.js`) when the result
 * carries one, in its order: the headline; the body; the figures; the exhibits, each its claim over its chart; the
 * answer's own chart when it cites none; the caveats; how it was answered; the follow-ups; the foot, whose sources are
 * the query it ran (a quick answer) or the whole report beside the conversation (a deep one, `deep`). What the tool's
 * result says beside the envelope — what the platform found wrong, what stands out, the approved metrics, definitions
 * and objects it stood on, its receipt — is drawn where it always was. A result with no envelope (a platform from before
 * it) is drawn as it was: the headline, the words, the exhibit, what stands out.
 */
function Exhibit({ answer, whole, asked, env = null, deep = null }) {
  const id = idOf(answer, asked);
  // The chart as the person set it up in the platform's editor (by the answer's stored id), or as answered.
  const viz = useChosen(answer.investigation_id ? String(answer.investigation_id) : "");
  const [open, setOpen] = useState("");
  const [allObjects, setAllObjects] = useState(false);
  const [sheets, setSheets] = useState(null);
  const [copied, setCopied] = useState(false);
  // Follow-ups are folded until opened (the user, 2026-11-20); the fold holds the next questions and the next steps.
  const [onward, setOnward] = useState(false);
  const [emailing, setEmailing] = useState(false);
  const [how, setHow] = useState(false);
  // the rows a chart's "Source data" opened, in place (the app opens them in its side panel)
  const [seenRows, setSeenRows] = useState(null);
  // An answer over the Sheets connection read spreadsheets: each opens as itself, beside the conversation.
  const overSheets = String(answer.connection || answer.receipt?.artifact?.conn_id || "") === "sheets";
  useEffect(() => { if (overSheets) sheetsByTable().then(setSheets); }, [overSheets]);
  // A quick answer is kept for the pane beside the conversation, which opens its SQL and rows by its id; a deep one's
  // whole report opens there instead.
  useEffect(() => { if (!deep) remember(id, answer, asked); }, [id, answer, asked, deep]);
  const toggle = (what) => setOpen((was) => (was === what ? "" : what));
  const ground = groundingOf(answer);
  const metrics = ground ? ground.metrics : [];
  // The ontology's objects the receipt names, then any table read that is not one of them under another spelling
  // (`orders` is the object `Order`).
  const same = (a, b) => a.toLowerCase().replace(/s$/, "") === b.toLowerCase().replace(/s$/, "");
  const objects = ground ? ground.objects : [];
  const read = answer.tables_used ?? (env ? sectionsOf(env).tablesUsed : []);
  const tables = [...objects, ...read.filter((t) => !objects.some((o) => same(o, t)))];
  const stored = answer.investigation_id ? String(answer.investigation_id) : "";
  // What this answer can become (2026-11-17): each the app's own flow, opened beside the conversation from the
  // answer's question and connection, and finished there by the person — nothing is made by the click alone. Saving
  // the method as a skill is a deep analysis's, and is not offered for a quick answer.
  const askedAs = String(answer.question || asked || "").trim();
  const onConnection = String(answer.connection || "");
  const becomes = askedAs && onConnection && hasPane() ? [
    ...(deep && stored ? [["Save as a skill", pageFor.toSkill(stored, onConnection), "Keep its method, to run again on other values"]] : []),
    ["Schedule it", pageFor.toSchedule(askedAs, onConnection), "Set this question on a schedule — you choose when, and where the answer goes"],
    ["Keep on a dashboard", pageFor.toKeep(askedAs, onConnection, stored),
     "Keep it on the connection's dashboard, asked again on a rhythm you choose"],
    ["Make an agent from it", pageFor.toAgent(askedAs, onConnection), "Draft an agent that answers questions like this one — you read it before it is made"],
  ] : [];
  const connection = String(answer.connection || answer.receipt?.artifact?.conn_id || "");
  const told = answer.narrative && typeof answer.narrative === "object" ? answer.narrative : null;
  const words = told && typeof told.narrative === "string" ? told.narrative.trim() : "";
  // A headline is a line. An answer written as a paragraph (an agent's prose) keeps its first sentence as the
  // headline and the rest as text: drawn whole at headline size, a long answer filled the screen in bold.
  const lead = headlineOf((env ? env.headline || env.error : answer.answer) || answer.question || "Answer");
  const standsOut = told && Array.isArray(told.anomalies) ? told.anomalies.filter((x) => typeof x === "string" && x.trim()) : [];
  const wrong = Array.isArray(answer.warning?.issues) ? answer.warning.issues.filter((x) => typeof x === "string" && x.trim()) : [];
  const checked = answer.warning?.kind === "not_what_was_asked";
  // What the platform itself says is wrong with this answer — what it cautioned, and what its check found — said under
  // the headline where a finding would be, and never as part of it; a caveat it says there is not said again below.
  // what the platform found, said as what it found — never a doubt over the answer (the user, 2026-11-30); the platform's
  // check now repairs before it answers, and an answer filed before that still carries its note, said plainly
  const cautions = [...lead.cautions, wrong.length ? wrong.join(checked ? " " : "; ") : ""];
  const S = env ? sectionsOf(env, { said: cautions, extra: { column_units: unitsOf(answer), ...(stored ? { investigation_id: stored } : {}) } }) : null;
  // The rows the answer itself drew: the envelope's grid; else — no envelope, or a query that found no rows, which the
  // envelope carries no grid for — the tool's own, so an empty result still says "0 rows" in its box.
  const main = S ? S.grid || (!S.exhibits.length && answer.sql && (answer.columns ?? []).length ? answer : null) : answer;
  const rows = main?.rows ?? [];
  const asks = (S && S.followUps.length ? S.followUps : Array.isArray(answer.followups) ? answer.followups : [])
    .filter((x) => typeof x === "string" && x.trim()).slice(0, 3);
  const figure = rows.length === 1;
  // An answer's source is the query it ran: the rows it read and the SQL that read them. A deep one's are the queries
  // its report ran, each opened beside the conversation with the whole report.
  const sql = answer.sql || (S ? S.sql.join(";\n\n") : "");
  const sources = deep ? deep.sources : sql || rows.length ? 1 : 0;
  const report = deep && stored && hasPane() ? () => openBeside("page", pageFor.report(stored)) : null;
  // A one-row answer is no exhibit: no box, only the figures its words leave out; its SQL and download join the
  // links at its foot.
  const unsaid = figure ? unsaidOf(main, S ? [S.headline, S.body] : [answer.answer, words]) : [];
  const marks = hasPane() && connection;
  const plan = answer.semantic_plan ?? answer.receipt?.artifact?.payload?.semantic_plan;
  const scope = plan?.connection_id === connection && plan.dialect !== "sqlite" && plan.schema && plan.schema !== "*"
    ? `&schema=${encodeURIComponent(plan.schema)}` : "";
  const sheetsRead = (overSheets && sheets ? read : []).map((t) => sheets.get(String(t).split(".").pop().toLowerCase())).filter(Boolean);
  const receipt = answer.receipt?.artifact?.id || answer.receipt_id || S?.receiptId || "";
  const [chatEvidence, viewChatEvidence] = useState(false);
  const original = useRef(null);
  const citation = useRef(null);
  const documents = new Map();
  for (const edge of Array.isArray(answer.receipt?.lineage) ? answer.receipt.lineage : []) {
    if (edge?.relation !== "document_cited" || !edge.ref?.startsWith?.("document:")) continue;
    const id = edge.ref.slice("document:".length);
    if (/^[a-zA-Z0-9_-]{1,160}$/.test(id)) documents.set(id, String(edge.detail || "Source document"));
  }
  useEffect(() => {
    const inspect = event => {
      if (!receipt || event.detail?.receipt !== receipt || event.detail.connection !== connection) return;
      if (!citation.current?.getClientRects().length) return;
      if (event.detail.text) {
        const text = event.detail.text;
        const input = document.querySelector('[data-composer-seat] textarea, [data-composer-seat] [contenteditable="true"]');
        if (input && !(input.value || input.textContent || "").trim()) draft(text);
        else {
          // Keep any unsent draft, and offer the new text in the original card.
          viewChatEvidence(text);
        }
      } else viewChatEvidence(true);
    };
    window.addEventListener("pramanyx:chat-evidence", inspect);
    return () => window.removeEventListener("pramanyx:chat-evidence", inspect);
  }, [connection, receipt]);
  useEffect(() => {
    if (!chatEvidence || !original.current) return;
    const dialog = original.current;
    dialog.showModal();
    return () => dialog.close();
  }, [chatEvidence]);
  const copy = () => {
    const grid = main ? [main.columns ?? [], ...rows].map((r) => r.join("\t")).join("\n") : "";
    const text = S
      ? [S.headline, S.body.replace(/\*\*/g, ""), S.figures.map((f) => `${f.label} ${f.value}${f.note ? ` (${f.note})` : ""}`.trim()).join(" · "),
         ...(deep ? deep.period : []), deep?.closing ? `Bottom line: ${deep.closing}` : "", ...(deep ? deep.recs.map((r) => `- ${r}`) : []),
         ...S.exhibits.map((x) => x.claim), ...S.caveats, grid].filter(Boolean).join("\n\n")
      : [answer.answer, words.replace(/\*\*/g, ""), "", grid].filter((x) => x !== null && x !== undefined).join("\n");
    navigator.clipboard?.writeText(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });
  };
  // What the answer was held to and what it read: a mark each, at the end of what was said.
  const objectPage = (table) => {
    const parts = table.split(".");
    const name = parts.pop();
    const dataset = parts.pop();
    return pageFor.type(name, connection) + (dataset ? `&schema=${encodeURIComponent(dataset)}` : scope);
  };
  const stoodOn = marks ? [
    ...Array.from(documents, ([id, name]) => h(WebButton, {
      key: "doc-" + id, size: "xs", variant: "outline", title: "Open the cited document",
      onClick: () => openBeside("page", pageFor.document(id, name)),
    }, name)),
    ...metrics.map((m) => h(WebButton, { size: "xs", variant: "outline", style: { maxWidth: 220 },
      key: `m-${m.name}`,
      title: m.departed ? "The answer did not use this metric as approved. Opens its definition." : "The approved metric this answer was held to. Opens its definition.",
      onClick: () => openBeside("page", pageFor.metric(m.name, connection) + scope),
    }, m.departed ? `${m.name} · not used as approved` : m.name)),
    ...(ground ? ground.definitions : []).map((term) => h(WebButton, { size: "xs", variant: "outline", style: { maxWidth: 220 },
      key: `d-${term}`, title: "A definition a person wrote, which this answer was given. Opens it.",
      onClick: () => openBeside("page", pageFor.definition(term, connection)),
    }, term)),
    ...sheetsRead.map((sheet) => h(WebButton, { size: "xs", variant: "outline", style: { maxWidth: 220 }, key: `s-${sheet.id}`, title: "A spreadsheet this answer read. Opens it.",
      onClick: () => openBeside("page", pageFor.sheet(sheet.id, sheet.name)) }, sheet.name)),
    // The first few objects, and the rest behind one mark: an answer grounded in eight would otherwise trail a
    // line of them.
    ...(allObjects ? tables : tables.slice(0, OBJECTS_SHOWN)).map((t) => h(WebButton, { size: "xs", variant: "outline", style: { maxWidth: 220 },
      key: `t-${t}`, title: "An object of the ontology this answer read. Opens it.",
      onClick: () => openBeside("page", objectPage(t)),
    }, t)),
    tables.length > OBJECTS_SHOWN ? h(WebButton, { size: "xs", variant: "outline", style: { maxWidth: 220 }, key: "more", "aria-expanded": allObjects, onClick: () => setAllObjects((was) => !was) },
      allObjects ? "fewer" : `+${tables.length - OBJECTS_SHOWN}`) : null,
  ] : [];
  const sourceLinks = stoodOn.some(Boolean) ? h("div", { role: "group", "aria-label": "Source links",
    "data-pramanyx-marks": "", style: { display: "flex", flexWrap: "wrap", gap: 6 } }, stoodOn) : null;
  // What this answer can become, opened beside the conversation; and the draft that "Email this" opens.
  const doors = [
    h("button", { key: "email", type: "button", className: "pramanyx-link", "aria-expanded": emailing, onClick: () => setEmailing((was) => !was) }, "Email this"),
    ...becomes.map(([label, path, hint]) => h("button", { key: label, type: "button", className: "pramanyx-link", title: hint,
      onClick: () => openBeside("page", path) }, label)),
  ];
  const emailDraft = emailing ? h(Draft, { key: "email-draft", draft: emailOf(answer, S) }) : null;
  const ask = (question) => { if (!draft(question)) navigator.clipboard?.writeText(question); };
  // The answer's foot (the user, 2026-11-20: "except thumbs up/down and copy, I dont [want] anything here. Keep the
  // download option as PDF.. Let Source show both data + SQL.."): right, wrong, copy, the PDF, and its source.
  const foot = [
    h(Feedback, { key: "feedback", answer, extras: [
      h("button", { key: "copy", type: "button", className: "pramanyx-icon", "aria-label": copied ? "Copied" : "Copy the answer", title: copied ? "Copied" : "Copy the answer", onClick: copy }, h(Glyph, { d: GLYPH.copy })),
      stored ? h("a", { key: "pdf", className: "pramanyx-icon", download: "", "aria-label": "Download as PDF", title: "Download as PDF",
                        href: `/pramanyx/investigations/${encodeURIComponent(stored)}/export?format=pdf` }, h(Glyph, { d: GLYPH.download }))
        : h("button", { key: "pdf", type: "button", className: "pramanyx-icon", "aria-label": "Download as PDF", title: "Download as PDF",
                        "aria-expanded": open === "nopdf", onClick: () => toggle("nopdf") }, h(Glyph, { d: GLYPH.download })),
      sources || sourceLinks ? h("button", { key: "source", type: "button", className: "pramanyx-source",
        "aria-expanded": open === "source", onClick: () => toggle("source") },
        sources ? `${sources} ${sources === 1 ? "source" : "sources"}` : "Sources")
        : deep && report ? h("button", { key: "report", type: "button", className: "pramanyx-source", onClick: report }, "Report") : null,
      receipt ? h("button", { key: "inspect", ref: citation, type: "button", className: "pramanyx-source",
        onClick: () => {
          if (!connection || !openBeside("page", pageFor.evidence(receipt, connection))) viewChatEvidence(true);
        } }, "Inspect answer") : null,
      chatEvidence ? createPortal(h("dialog", {
        ref: original, "aria-label": "Chat evidence", onClose: () => viewChatEvidence(false),
        style: { width: "min(880px,92vw)", maxHeight: "84vh", margin: "auto", overflow: "auto",
          padding: 22, color: "var(--dsw-alias-label-primary, CanvasText)", background: "var(--dsw-alias-bg-base, Canvas)", border: edge, borderRadius: 10 }
      }, h("div", { style: { display: "flex", flexDirection: "column", gap: 14 } },
        h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between" } },
          h("strong", null, "Chat evidence"),
          h("button", { type: "button", className: "pramanyx-link", onClick: () => viewChatEvidence(false) }, "Close evidence")),
        typeof chatEvidence === "string" ? h("div", null,
          h("p", null, "Your draft is unchanged. Copy this follow-up when ready."),
          h("p", null, chatEvidence),
          h("button", { type: "button", className: "pramanyx-link", onClick: () => navigator.clipboard.writeText(chatEvidence) }, "Copy follow-up")
        ) : h("span", null, askedAs),
        h("small", null, "From the original conversation"),
        tables.length ? h("span", null, "Sources · " + tables.join(", ")) : null,
        sql ? h("pre", { style: { whiteSpace: "pre-wrap", overflowWrap: "anywhere", fontSize: 13, lineHeight: 1.5, padding: 12, background: code, border: edge, borderRadius: 6 } }, sql) : null,
        rows.length ? h(ResultGrid, {answer: main}) : null,
        h("small", null, "Receipt reference · " + receipt)
      )), document.body, "chat-evidence") : null,
      h(OpenInApp, { key: "app", connection: onConnection }),
    ] }),
    S && (S.period || S.answeredBy) ? h("div", { key: "said", "data-pramanyx-said": "", style: { ...quiet, fontSize: 11 } },
      S.period ? h("span", { key: "period" }, S.period, S.answeredBy ? " " : "") : null,
      S.answeredBy ? h("span", { key: "model", style: S.fallback ? { color: "var(--amber-11, #f59e0b)" } : undefined }, S.answeredBy) : null) : null,
    open === "nopdf" ? h("div", { key: "nopdf", style: { ...quiet, fontSize: 12 } },
      "This answer was not stored, so there is no PDF of it. Its rows download as CSV under its source.") : null,
    open === "source" ? h("div", { key: "source", "data-pramanyx-source": "", style: { display: "flex", flexDirection: "column", gap: 10, paddingBottom: 4 } },
      sourceLinks,
      deep && report ? h("button", { type: "button", className: "pramanyx-link", onClick: report }, "Open report with rows and SQL") : null,
      !report && rows.length ? h(ResultGrid, { answer: main }) : null,
      !report && sql ? h(Sql, { answer: { sql } }) : null,
      h("div", { style: { display: "flex", flexWrap: "wrap", gap: 14 } },
        receipt && hasPane() ? h("button", { type: "button", className: "pramanyx-link", title: "The app's own page for how this number was produced",
          onClick: () => openBeside("page", pageFor.receipt(receipt)) }, "Why this number") : null,
        h("button", { type: "button", className: "pramanyx-link", "aria-expanded": how, onClick: () => setHow((was) => !was) }, "How it was answered")),
      how ? h(How, { answer, whole }) : null) : null,
  ];

  if (S) {
    // THE APP'S OWN ANSWER VIEW (the owner, 2026-11-30: "why do we have to repeat things here.."): the envelope, drawn by
    // `web/components/answer/AnswerView` in its one order, and what only the coworker has handed in by its place in it —
    // what the platform found wrong (`alert`), the marks that open what the answer stood on (`bodyNote`), a deep
    // analysis's period, bottom line and actions (`meta`, `evidence`), its doors beside the conversation (`onward`), and
    // its foot. A chart's "Source data" opens its rows in place, under the results (`evidence`).
    const units = unitsOf(answer);
    const chart = env.chart && typeof env.chart === "object" ? env.chart : { chart_type: answer.chart_type || "auto", chart_config: answer.chart_config ?? {} };
    const told = readEnvelope({
      ...env,
      headline: env.headline || env.error || answer.answer || answer.question || "Answer",
      // a query that found no rows carries no grid in its envelope: its result still says "0 rows"
      grid: env.grid ?? (!S.exhibits.length && answer.sql && (answer.columns ?? []).length ? { columns: answer.columns, rows: answer.rows ?? [] } : null),
      chart: { ...chart, chart_config: { ...(chart.chart_config ?? {}), column_units: { ...units, ...(chart.chart_config?.column_units ?? {}) } } },
      follow_ups: S.followUps,
      // an exhibit's own caveats are the answer's too, as the card always said them: the app's view draws the envelope's
      // alone, so they are handed in with them (none twice, none the amber line already said)
      caveats: S.caveats,
    });
    const closing = deep && (deep.closing || deep.recs.length) ? [
      deep.closing ? h(BriefSection, { key: "closing", label: "Bottom line" }, h(BriefProse, { text: deep.closing })) : null,
      deep.recs.length ? h(BriefSection, { key: "recs", label: "Recommended actions" }, h(BriefBullets, { items: deep.recs })) : null,
    ] : [];
    const evidence = [
      seenRows ? h("div", { key: "rows", "data-pramanyx-shown-source": "" }, h(ResultGrid, { answer: { columns: seenRows.columns, rows: seenRows.rows } })) : null,
      ...closing,
    ].filter(Boolean);
    return h("div", { "data-pramanyx-envelope": "", ...(deep ? { "data-pramanyx-deep-report": "" } : {}), style: { margin: "10px 0 6px" } },
      h(WebAnswer, {
        answer: told, standsOut,
        alert: wrong.length ? h(CautionLine, null, wrong.join(checked ? " " : "; ")) : undefined,
        meta: deep?.period.length ? h("div", { className: "aug-fs-xs", style: { color: "var(--t3)" } }, deep.period.join(" · ")) : undefined,
        evidence: evidence.length ? h(Fragment, null, evidence) : undefined,
        how: deep ? h(AnsweredEarly, { text: deep.text }) : undefined,
        onward: h(Fragment, null, h("div", { style: { display: "flex", flexWrap: "wrap", gap: 14, fontSize: 13 } }, doors), emailDraft),
        foot: h("div", { style: { display: "flex", flexDirection: "column", gap: 6 } }, foot),
        onFollowUp: ask,
        onShowSource: (data) => setSeenRows((was) => (was && was.title === data.title ? null : data)),
        chartEdit: hasPane() && stored ? () => openBeside("page", `/chart/${encodeURIComponent(stored)}`) : null,
        chartSettings: viz, connection,
      }));
  }

  const theRows = main && !figure ? h(Figure, { answer: main, viz, edit: stored, asked }) : null;
  const theFigures = figure && unsaid.length ? h(Figures, { answer: main, only: unsaid }) : null;
  // A result with no envelope — from a platform older than it — is drawn as it was: the headline, the words, the rows,
  // what stands out. Older answers use the same reading size as current chat turns.
  return h("div", { ...(deep ? { "data-pramanyx-deep-report": "" } : {}),
                    style: { display: "flex", flexDirection: "column", gap: 14, margin: "10px 0 6px", fontSize: 14, lineHeight: 1.6 } },
    lead.head ? h("div", { role: "heading", "aria-level": 3, style: replyStyle }, rich(lead.head)) : null,
    h(Caution, { said: cautions }),
    // no "Narrative" label over the answer, as the platform's answer has none (the user, 2026-11-30: "Who needs to read
    // this when the whole point is an investigation?") — who wrote what is on the receipt
    lead.rest ? prose(lead.rest) : null,
    words ? h("div", null, rich(words)) : null,
    deep?.period.length ? h("div", { style: { ...quiet, fontSize: 12 } }, deep.period.join(" · ")) : null,
    // a one-row answer's figures its words leave out
    theFigures,
    theRows,
    // no "Computed" label under the rows, as the platform's answer has none (the user, 2026-11-30)
    standsOut.length ? h("div", { style: { display: "flex", flexDirection: "column", gap: 6 } },
      h(Label, null, "What stands out"),
      standsOut.map((point, i) => h("div", { key: i }, rich(point)))) : null,
    deep?.closing ? h("div", { style: { display: "flex", flexDirection: "column", gap: 6 } },
      h(Label, null, "Bottom line"), prose(deep.closing)) : null,
    deep?.recs.length ? h("div", { style: { display: "flex", flexDirection: "column", gap: 6 } },
      h(Label, null, "Recommended actions"),
      h("ul", { style: { margin: 0, paddingLeft: 20, display: "flex", flexDirection: "column", gap: 2 } }, deep.recs.map((r, i) => h("li", { key: i }, rich(r))))) : null,
    deep ? h(AnsweredEarly, { text: deep.text }) : null,
    // Follow-ups, folded: the questions to ask next, and under them what this answer can become.
    h("div", { "data-pramanyx-onward": "", style: { display: "flex", flexDirection: "column" } },
      h("button", { type: "button", className: "pramanyx-fold", "aria-expanded": onward, onClick: () => setOnward((was) => !was) },
        asks.length ? `Follow-ups · ${asks.length}` : "Follow-ups", h(Fold, { open: onward })),
      onward ? [
        ...asks.map((question, i) => h("button", {
          key: `q-${i}`, type: "button", className: "pramanyx-ask", title: "Writes this question into the box. Nothing is asked until you send it.",
          onClick: () => ask(question),
        }, question)),
        h("div", { key: "next", role: "group", "aria-label": "What this answer can become",
                   style: { display: "flex", flexWrap: "wrap", gap: 14, padding: asks.length ? "8px 0 2px" : "4px 0 2px", fontSize: 13 } }, doors),
        emailDraft,
      ] : null),
    ...foot);
}


/** The fold's mark: pointing right while folded, down while open. */
const Fold = ({ open }) => h("svg", { width: 12, height: 12, viewBox: "0 0 12 12", fill: "none", stroke: "currentColor", strokeWidth: 1.4,
  strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true", style: { transform: open ? "rotate(90deg)" : "none", transition: "transform .12s" } },
  h("path", { d: "M4.5 2.5 8 6l-3.5 3.5" }));

/** "Email this": the answer as a draft, its analysis attachable — under the answer's follow-ups. Drawn from the answer
 *  envelope's sections (`S`) when the answer has one: its headline, body and the rows it drew. */
function emailOf(answer, S = null) {
  const told = S ? S.body.replace(/\*\*/g, "")
    : answer.narrative && typeof answer.narrative === "object" ? String(answer.narrative.narrative || "").replace(/\*\*/g, "") : "";
  const grid = S ? S.grid || S.exhibits[0]?.answer || null : answer;
  const rows = (grid?.rows ?? []).slice(0, 20).map((r) => r.join(" · "));
  const said = S ? S.headline : answer.answer;
  return { to: "", subject: String(said || answer.question || "From Pramanyx").slice(0, 150),
           body: [said, told, rows.length ? [(grid.columns ?? []).join(" · "), ...rows].join("\n") : ""].filter(Boolean).join("\n\n"),
           // "Email this" knows its answer, so the analysis can be attached — and the draft is named for the answer,
           // so an answer that was emailed says so whenever it is opened.
           attach_answer: answer.investigation_id ? String(answer.investigation_id) : "", attach_format: "",
           ...(answer.investigation_id ? { name: `a-${answer.investigation_id}` } : {}) };
}

/**
 * A file the person attached, brought into Pramanyx as theirs (2026-11-17): what it became, by name, and its own page
 * beside the conversation — a sheet opens as the sheet. Never a summary of the file drawn here.
 */
function BroughtInCard(props) {
  const args = argsOf(props.block);
  const named = String(args.name || "a file");
  if (props.phase !== "result") return h(Step, { kind: "read", busy: true, title: `Bringing in ${named}` });
  let got = null;
  try { got = JSON.parse(resultText(props.block)); } catch { got = null; }
  if (!got || props.block?.isError || got.brought_in !== true) {
    return h(Step, { kind: "read", failed: true, title: `${named} was not brought in` },
      h("div", { style: quiet }, String(got?.why || "The platform did not take it.")));
  }
  if (got.kind === "sheet") {
    const sheets = Array.isArray(got.sheets) ? got.sheets : [];
    return h(Step, { kind: "read", title: `Brought in ${got.file || named} as your sheet${sheets.length > 1 ? "s" : ""} ${sheets.map((x) => x.name).join(", ")}` },
      h("div", { style: { display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" } },
        h("span", { style: quiet }, "Only you can see it until you share it."),
        ...sheets.map((x) => h("button", { key: x.id, type: "button", style: button(false),
          onClick: () => openBeside("page", pageFor.sheet(x.id, x.name)) }, sheets.length > 1 ? `Open ${x.name}` : "Open the sheet"))));
  }
  const doc = got.document || {};
  return h(Step, { kind: "read", title: `Brought in ${got.file || named} as your document ${doc.title || ""}`.trim() },
    h("div", { style: quiet }, `Only you can see it until you share it. ${doc.chunks ? `Read in ${doc.chunks} passages, which now reach answers.` : ""}`));
}

/**
 * A deck of this conversation's answers (punch list 92, 2026-11-18): what it holds, in order, and the download. Pramanyx
 * built it from the answers' stored reports; this page only passes the file through.
 */
function DeckCard(props) {
  const ids = argsOf(props.block).investigation_ids;
  const n = Array.isArray(ids) ? ids.length : 0;
  if (props.phase !== "result") {
    return h(Step, { kind: "read", busy: true, title: n ? `Making a deck of ${n} answer${n === 1 ? "" : "s"}` : "Making a deck" });
  }
  const deck = deckOf(resultText(props.block));
  if (deck.failed || props.block?.isError) {
    return h(Step, { kind: "read", failed: true, title: "The deck was not made" },
      h("div", { style: quiet }, deck.failed || "The platform did not make it."));
  }
  const count = deck.answers.length;
  return h(Step, { kind: "read", title: `A deck of ${count} answer${count === 1 ? "" : "s"}${deck.title ? `: ${deck.title}` : ""}` },
    h("div", { style: { display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" } },
      h("a", { href: deck.href, download: "", style: { ...button(false), textDecoration: "none" } }, "Download the deck (PowerPoint)"),
      deck.missing.length
        ? h("span", { style: quiet }, `${deck.missing.length} answer${deck.missing.length === 1 ? "" : "s"} could not be read and ${deck.missing.length === 1 ? "is" : "are"} not in it.`)
        : null),
    h("ol", { style: { ...quiet, margin: "8px 0 0", paddingLeft: 20 } },
      deck.answers.map((a) => h("li", { key: a.id }, a.question || a.id))));
}

/** The person's own Drive, searched (punch list 91, 2026-11-18): each file by name, linked to Google's own page. */
function DriveCard(props) {
  const words = String(argsOf(props.block).words || "");
  if (props.phase !== "result") return h(Step, { kind: "read", busy: true, title: words ? `Searching your Drive: ${words}` : "Searching your Drive" });
  const got = driveFilesOf(resultText(props.block));
  if (got.failed || props.block?.isError) {
    return h(Step, { kind: "read", failed: true, title: "Your Drive was not searched" },
      h("div", { style: quiet }, got.failed || "Drive was not searched."));
  }
  const n = got.files.length;
  return h(Step, { kind: "read", title: n ? `Found ${n} file${n === 1 ? "" : "s"} in your Drive${words ? `: ${words}` : ""}` : `Nothing in your Drive is named ${words || "that"}` },
    n ? h("ul", { style: { margin: "4px 0 0", paddingLeft: 20, fontSize: 13 } },
      got.files.map((f, i) => h("li", { key: `${f.link || f.name}-${i}` },
        f.link ? h("a", { href: f.link, target: "_blank", rel: "noopener noreferrer", className: "pramanyx-link" }, f.name) : f.name,
        h("span", { style: quiet }, [f.type, f.modified].filter(Boolean).map((x) => ` · ${x}`).join(""))))) : null);
}

/** What the coworker drafted for the person, and the Definition's own page to read and publish it (2026-11-17). */
function DraftedDefinitionCard(props) {
  const args = argsOf(props.block);
  const term = String(args.term || "a word");
  if (props.phase !== "result") return h(Step, { kind: "read", busy: true, title: `Draft what “${term}” means` });
  const refused = props.block?.isError ? turnedDown(resultText(props.block)) : null;
  if (refused) return h(Step, { kind: "read", title: `Draft what “${term}” means`, note: refused });
  let got = null;
  try { got = JSON.parse(resultText(props.block)); } catch { got = null; }
  if (!got || props.block?.isError || !got.made) {
    return h(Step, { kind: "read", failed: true, title: `“${term}” was not drafted` },
      h("div", { style: quiet }, String(got?.detail || got?.why || "The platform did not take it.")));
  }
  const page = pageFor.definition(String(got.term || term), String(args.connection || "")) + (got.area ? `&area=${encodeURIComponent(got.area)}` : "");
  const title = got.made === "draft" ? `Drafted what “${got.term || term}” means — yours to publish`
    : `Suggested an edit to “${got.term || term}” for its owner`;
  return h(Step, { kind: "read", title },
    h("div", { style: { display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" } },
      h("span", { style: quiet }, got.made === "draft" ? "No answer uses it until it is published." : "The published wording stands until its owner accepts."),
      h("button", { type: "button", style: button(false), onClick: () => openBeside("page", page) },
        got.made === "draft" ? "Open to publish" : "Open the definition")));
}

/**
 * A CHANGE THE PLATFORM STAGED, ALLOWED ONCE ON ITS CARD (2026-11-20; the user's choice for the coworker: "Staged card in
 * chat", as the Ask panel draws one). A new monitor, automation, agent or brief, an agent's limit or access: the coworker
 * does not ask before staging it, since staging changes nothing; the card asks, under the step, after the person has read
 * what Allow would do, line by line, in the platform's own words (`GET /kinetic-actions/inbox/<id>/said`). Allow and
 * Reject are the person's own clicks, through this page's door (`/pramanyx-staged`), recorded as theirs. Where it stands
 * is read every time the card is drawn, so a change decided elsewhere says how it ended here too.
 */
const ENDED = {
  executed: "Allowed, and done", accepted: "Allowed, and done", rejected: "Rejected. Nothing changed.",
  superseded: "Replaced by a later change. Nothing changed by this one.", expired: "It lapsed. Nothing changed.",
  failed: "It could not be applied. Nothing changed.", approval_required: "It waits for someone who may approve it.",
};

function StagedDecision({ id, title }) {
  const [said, setSaid] = useState(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const read = () => fetch(`/pramanyx/kinetic-actions/inbox/${encodeURIComponent(id)}/said`, { headers: { accept: "application/json" } })
    .then((answer) => (answer.ok ? answer.json() : null)).then((got) => setSaid(got || { gone: true }))
    .catch(() => setSaid({ gone: true }));
  useEffect(() => { read(); }, [id]);
  const decide = async (action) => {
    setBusy(true);
    setProblem("");
    try {
      const answer = await fetch("/pramanyx-staged", { method: "POST", headers: { "content-type": "application/json" },
                                                       body: JSON.stringify({ proposal: id, action }) });
      const got = await answer.json().catch(() => ({}));
      if (!answer.ok) setProblem(String(got?.detail || "It could not be done."));
      await read();
    } catch {
      setProblem("The platform is not answering.");
    } finally {
      setBusy(false);
    }
  };
  if (!said) return h(Step, { kind: "read", busy: true, title });
  if (said.gone) return h(Step, { kind: "read", title, note: "this change could not be read" });
  if (said.status !== "pending") return h(Step, { kind: "read", title, note: ENDED[said.status] || String(said.status || "") });
  const lines = Array.isArray(said.lines) ? said.lines : [];
  return h("div", { "data-pramanyx-staged": id, style: { margin: "6px 0", background: surface, border: edge, borderRadius: 10, fontSize: 13 } },
    h("div", { style: { padding: "10px 12px 4px", fontWeight: 600 } }, String(said.asks || "Allow this change?")),
    lines.length ? h("ul", { style: { margin: 0, padding: "2px 12px 8px 30px", display: "flex", flexDirection: "column", gap: 4 } },
      lines.map((l, i) => h("li", { key: `${i}-${l}`, style: { overflowWrap: "anywhere" } }, String(l)))) : null,
    said.why ? h("div", { style: { ...quiet, padding: "0 12px 8px" } }, `Why: ${said.why}`) : null,
    said.needs_choices ? h("div", { style: { ...quiet, padding: "0 12px 8px" } },
      "A choice is still open, such as where it posts. Make it on the full card, in Automations under Inbox.") : null,
    problem ? h("div", { role: "alert", style: { padding: "0 12px 8px" } }, problem) : null,
    h("div", { style: { display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8, padding: "6px 12px 10px" } },
      h("span", { style: { ...quiet, flex: "1 1 200px", fontSize: 12 } }, "Nothing changes until you allow it."),
      said.needs_choices && said.connection_id
        ? h("button", { type: "button", style: button(false), onClick: () => openBeside("page", `/automations?conn=${encodeURIComponent(said.connection_id)}`) }, "Open Automations")
        : null,
      h("button", { type: "button", style: button(false), disabled: busy, onClick: () => decide("reject") }, "Reject"),
      said.needs_choices ? null
        : h("button", { type: "button", style: primary(busy), disabled: busy, onClick: () => decide("allow") },
          busy ? "Applying…" : "Allow")));
}

function StagedCard(props) {
  const short = String(props.toolName || "").slice(PREFIX.length);
  const args = argsOf(props.block);
  const done = props.phase === "result";
  const title = saidOf(props.toolName || "", args, done && !props.block?.isError);
  if (!done) return h(Step, { kind: "read", busy: true, title });
  const text = resultText(props.block);
  const refused = props.block?.isError ? turnedDown(text) : null;
  if (refused) return h(Step, { kind: "read", title, note: refused });
  const got = stagedOf(text);
  if (props.block?.isError || !got.staged) {
    return h(Step, { kind: "read", failed: true, title: `${ABOUT_TO[short] || title}: nothing was staged` },
      h("div", { style: quiet }, got.said));
  }
  return h(StagedDecision, { id: got.id, title });
}

/**
 * AN APP BUILT HERE, SHOWN HERE (audit R10, 2026-12-09; `./built.js`). The step says what was built; at the end of the turn,
 * a card with its name, what it does, how its test went and the app's own page to open it, where the nine dots open the app.
 */
function AppBuiltStep(props) {
  const args = argsOf(props.block);
  if (props.phase !== "result") return h(Step, { kind: "read", busy: true, title: saidOf(props.toolName || "", args, false) });
  const refused = props.block?.isError ? turnedDown(resultText(props.block)) : null;
  if (refused) return h(Step, { kind: "read", title: saidOf(props.toolName || "", args, false), note: refused });
  const got = builtOf(resultText(props.block), appOrigin(), String(argsOf(props.block).connection || ""));
  if (got.failed || props.block?.isError) {
    return h(Step, { kind: "read", failed: true, title: "The app was not built" }, h("div", { style: quiet }, got.failed || resultText(props.block).slice(0, 600)));
  }
  return h(Step, { kind: "read", title: `Built the app: ${got.name}`, note: got.test === "passed" ? "tested" : got.test || "draft" });
}

function AppBuiltWhole(props) {
  if (props.phase !== "result" || props.block?.isError) return null;
  const got = builtOf(resultText(props.block), appOrigin(), String(argsOf(props.block).connection || ""));
  if (got.failed) return null;
  return h("section", { "data-pramanyx-app-built": got.id, style: { margin: "10px 0", padding: "12px 14px", border: edge, borderRadius: 8, fontSize: 13,
                                                                     display: "flex", flexDirection: "column", gap: 6 } },
    h("div", { style: { ...quiet, fontSize: 11 } }, "App · your draft until you publish it"),
    h("div", { style: { fontSize: 15, fontWeight: 600 } }, got.name),
    got.said ? h("div", { style: { lineHeight: 1.5 } }, got.said) : null,
    h("div", { style: { ...quiet, fontSize: 12 } }, testWords(got.test)),
    got.findings.length ? h("ul", { style: { ...quiet, margin: 0, paddingLeft: 18, fontSize: 12 } }, got.findings.map((f, i) => h("li", { key: i }, f))) : null,
    h("div", { style: { paddingTop: 4 } },
      h("a", { href: got.href, target: "_top", rel: "noopener noreferrer", "data-pramanyx-open-app": "", style: { ...button(false), textDecoration: "none", display: "inline-block" } },
        "Open in Pramanyx")));
}

const AppBuiltCard = inTail(AppBuiltStep, AppBuiltWhole);

/**
 * A WHAT-IF THE PERSON MOVES (audit R10, 2026-12-09; `./whatif.js`). The control is the assumption; the figure is worked
 * from the what-if's own formula and figures as it moves, here, with no model call. What it holds fixed, where each
 * figure came from, and that the assumption is not data are said under it.
 */
function WhatIfStep(props) {
  const args = argsOf(props.block);
  if (props.phase !== "result") return h(Step, { kind: "read", busy: true, title: "Drawing a what-if you can adjust" });
  const refused = props.block?.isError ? turnedDown(resultText(props.block)) : null;
  if (refused) return h(Step, { kind: "read", title: "Draw a what-if", note: refused });
  const w = whatIfOf(resultText(props.block));
  if (w.failed || props.block?.isError) {
    return h(Step, { kind: "read", failed: true, title: `A what-if was not drawn${args.label ? `: ${args.label}` : ""}` },
      h("div", { style: quiet }, w.failed || resultText(props.block).slice(0, 600)));
  }
  return h(Step, { kind: "read", title: `Drew a what-if you can adjust: ${w.label || w.assumption.label}` });
}

function WhatIfWhole(props) {
  const w = props.phase === "result" && !props.block?.isError ? whatIfOf(resultText(props.block)) : { failed: "not yet" };
  const [at, setAt] = useState(w.failed ? 0 : w.assumption.value);
  if (w.failed) return null;
  const a = w.assumption;
  const now = workedAt(w, at);
  const asIs = workedAt(w, a.asIs);
  const change = now !== null && asIs !== null ? now - asIs : null;
  const span = a.max - a.min;
  return h("section", { "data-pramanyx-what-if": "", style: { margin: "10px 0", padding: "12px 14px", border: edge, borderRadius: 8, fontSize: 13,
                                                                display: "flex", flexDirection: "column", gap: 10 } },
    h("div", { style: { ...quiet, fontSize: 11 } }, "What-if · an assumption, not data"),
    h("div", { style: { display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: "4px 14px" } },
      h("span", { "data-pramanyx-what-if-value": "", style: { fontSize: 22, fontWeight: 600, fontVariantNumeric: "tabular-nums" } }, resultWords(now, w.unit)),
      h("span", { style: quiet }, w.label),
      change !== null ? h("span", { style: { ...quiet, fontSize: 12, fontVariantNumeric: "tabular-nums" } },
        change === 0 ? "as it was" : `${change > 0 ? "+" : "−"}${resultWords(Math.abs(change), w.unit)} against ${resultWords(asIs, w.unit)} as it was`) : null),
    h("label", { style: { display: "flex", flexDirection: "column", gap: 4 } },
      h("span", { style: { display: "flex", justifyContent: "space-between", gap: 10 } },
        h("span", null, a.label),
        h("span", { "data-pramanyx-what-if-assumption": "", style: { fontWeight: 600, fontVariantNumeric: "tabular-nums" } }, assumptionWords(at, a.unit))),
      h("input", { type: "range", "aria-label": a.label, min: a.min, max: a.max, step: a.step, value: at,
                   onChange: (e) => setAt(Number(e.target.value)),
                   style: { width: "100%", accentColor: "var(--dsw-alias-state-business-primary, #46a0c4)",
                            background: `linear-gradient(to right, var(--dsw-alias-state-business-primary, #46a0c4) ${((at - a.min) / span) * 100}%, transparent 0)` } }),
      h("span", { style: { ...quiet, display: "flex", justifyContent: "space-between", fontSize: 11 } },
        h("span", null, assumptionWords(a.min, a.unit)), h("span", null, assumptionWords(a.max, a.unit)))),
    h("div", { style: { display: "flex", gap: 8, flexWrap: "wrap" } },
      h("button", { type: "button", style: button(at === a.value), onClick: () => setAt(a.value) }, `Your what-if: ${assumptionWords(a.value, a.unit)}`),
      h("button", { type: "button", style: button(at === a.asIs), onClick: () => setAt(a.asIs) }, `As it was: ${assumptionWords(a.asIs, a.unit)}`)),
    h("div", { style: { ...quiet, fontSize: 12, display: "flex", flexDirection: "column", gap: 3 } },
      h("div", null, "Worked as ", h("code", { style: { fontSize: 12 } }, w.formula), ", from:"),
      w.inputs.map((i) => h("div", { key: i.name }, `${i.label} — ${figureWords(i.value)}`,
        i.answer ? h("span", null, " · from answer ", h("code", { style: { fontSize: 11 } }, i.answer.slice(0, 8))) : null)),
      w.mustSay.slice(1).map((m) => h("div", { key: m }, m))));
}

const WhatIfCard = inTail(WhatIfStep, WhatIfWhole);

// A follow-up belongs to the turn that ran it. Never recover evidence by looking
// up the latest metric of that name, which may have a different cut or revision.
function metricNumber(value) {
  const n = Number(value);
  return Number.isFinite(n) && String(n) === String(value)
    ? formatPreciseNumber(n, { maximumSignificantDigits: 17 }) : String(value ?? "—");
}

function metricScope(cut) {
  return [...(Array.isArray(cut?.filters) ? cut.filters : []).map(f => [f?.path, f?.op, f?.value].join(" ")),
    Array.isArray(cut?.by) && cut.by.length ? "By " + cut.by.join(", ") : "", cut?.grain,
    cut?.window?.kind && [cut.window.kind, cut.window.n].join(" "), cut?.start && "From " + cut.start,
    cut?.end && "Before " + cut.end].filter(Boolean).join(" · ");
}

// Keep the answer when the model omitted the value. Otherwise the receipt
// adds the scope and source action without repeating the model's sentence.
function MetricValue({ place, value, unit, label }) {
  const [spoken, setSpoken] = useState(false);
  useEffect(() => {
    const tail = place?.closest('[data-chat-flow-kind="turn-tail"]');
    if (!tail || value == null) return;
    const read = () => {
      const step = tail.previousElementSibling;
      const text = step?.matches('[data-chat-flow-kind="assistant-step"]') ? step.innerText : "";
      const amounts = text.match(/[-+]?\d[\d,.\u00a0\u202f]*/g) || [];
      setSpoken(amounts.some(n => [String(value), metricNumber(value)].includes(n.replace(/[.,]$/, ""))));
    };
    const watch = new MutationObserver(read);
    watch.observe(tail.parentNode, { childList: true, characterData: true, subtree: true });
    read();
    return () => watch.disconnect();
  }, [place, value]);
  return spoken ? null : h("strong", null, label, " · ", value == null ? "No value" : metricNumber(value), unit && " " + unit);
}

function inspectMetric(id, connection, label, content) {
  return h("button", { type: "button", "aria-label": label, title: label,
    onClick: () => openBeside("page", pageFor.evidence(id, connection)) }, content || label);
}

function MetricFollowUp({ id, connection }) {
  const [pending, setPending] = useState("");
  useEffect(() => {
    const follow = ({ detail }) => {
      if (!detail?.text || detail.receipt !== id || detail.connection !== connection) return;
      const input = document.querySelector('[data-composer-input="true"]');
      if (!input || (input.value || input.textContent || "").trim() || !draft(detail.text)) setPending(detail.text);
      else setPending("");
    };
    window.addEventListener("pramanyx:chat-evidence", follow);
    return () => window.removeEventListener("pramanyx:chat-evidence", follow);
  }, [id, connection]);
  return pending ? h("div", { role: "status" }, "Your draft was kept. ", pending,
    h(WebButton, { size: "xs", variant: "outline", onClick: () => {
      if (draft(pending)) setPending("");
    } }, "Replace draft")) : null;
}

// A comparison already links both original receipts. Collapse only those exact
// duplicates in this turn, retaining the listeners for evidence-pane follow-ups.
function MetricReceipt({ place, id, connection, children }) {
  const [included, setIncluded] = useState(false);
  useEffect(() => {
    const read = () => setIncluded(Array.from(place.querySelectorAll("[data-compared-receipt]"))
      .some(node => node.dataset.comparedReceipt === id && node.dataset.comparedConnection === connection));
    const watch = new MutationObserver(read);
    watch.observe(place, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-compared-receipt"] });
    read();
    return () => watch.disconnect();
  }, [place, id, connection]);
  return h(Fragment, null, !included && h("section", { className: "pramanyx-receipt" }, children,
    inspectMetric(id, connection, "Inspect answer")), h(MetricFollowUp, { id, connection }));
}

// A choice prepares a follow-up. Sending it, or changing an existing draft, belongs to the person.
function DraftChoice({ label, question }) {
  const [notice, setNotice] = useState("");
  const choose = () => {
    const field = document.querySelector('[data-composer-input="true"]');
    if (!field || (field.value || field.textContent || "").trim()) {
      setNotice("Your draft was kept. Clear it first to use this suggestion.");
      return;
    }
    setNotice(draft(question) ? "" : "Type your choice in the question box.");
  };
  return h(Fragment, null, h("button", { type: "button", onClick: choose }, label),
    notice && h("small", { role: "status" }, notice));
}

const scopeInput = { border: edge, background: inlineCode, borderRadius: 6, boxSizing: "border-box",
  font: "inherit", color: "inherit", maxWidth: "100%", padding: 8 };

function MetricFields({ metric }) {
  const [search, setSearch] = useState("");
  const paths = Array.isArray(metric.dimension_paths) ? metric.dimension_paths : [];
  if (!paths.length) return h("small", null, metric.dimension_note || "No grouping fields were returned.");
  const matches = paths.filter(path => path.toLowerCase().includes(search.trim().toLowerCase()));
  return h("details", { style: { width: "100%" } },
    h("summary", { style: { cursor: "pointer" } }, "Available grouping fields · ",
      metric.more_dimensions ? "first " : "", paths.length),
    h("input", { type: "search", "aria-label": "Find a grouping field", placeholder: "Find a grouping field",
      style: { ...scopeInput, width: "100%", marginBlock: 6 },
      value: search, onChange: e => setSearch(e.target.value) }),
    h("div", { style: { overflowY: "auto", maxHeight: 200 } },
      matches.length ? matches.map(path => h("div", { key: path }, path)) : "No matching field in this list."),
    metric.dimension_note && h("small", null, metric.dimension_note));
}

function MetricFailure({ metric, args }) {
  const error = String(metric.grouped_error || metric.value_error);
  let reason = "";
  // Earlier saved chats carry the compiler's explanation inside an HTTP error.
  try {
    const detail = JSON.parse(error.slice(error.indexOf("{")));
    if (detail.code === "METRIC_NOT_COMPILED" && typeof detail.why === "string") reason = detail.why;
  } catch { /* Keep transport details in the expandable work step. */ }
  const scope = metricScope(args);
  return h("section", { className: "pramanyx-receipt", role: "note" },
    h("strong", null, metric.definition?.label || metric.name, " · No verified result"),
    scope && h("small", null, scope),
    h("div", { style: { width: "100%" } }, reason || "Open the work step to review the failed check."),
    reason && scope && h(DraftChoice, { label: "Check available fields",
      question: "Check the approved fields for " + metric.name + (args.schema ? " in " + args.schema : "") +
        " on this dataset. Keep these conditions in view (" + scope + "). " +
        "Which fields could satisfy them? Ask me about ambiguous matches before running any values." }),
    (metric.dimension_paths || metric.dimension_note) && h(MetricFields, { metric }));
}

const MetricCard = inTail(ToolStep, function MetricEvidence(props) {
  if (props.phase !== "result" || props.block?.isError) return null;
  const metric = readAnswer(resultText(props.block))?.answer;
  if (metric?.status === "dimensions_only") {
    return h("section", { className: "pramanyx-receipt" },
      h("strong", null, metric.definition?.label || metric.name),
      h("small", null, "Fields only · No values queried"),
      h(MetricFields, { metric }));
  }
  if (metric?.grouped_error || metric?.value_error) {
    return h(MetricFailure, { metric, args: argsOf(props.block) });
  }
  const plan = metric?.semantic_plan;
  if (!metric?.receipt_id || !plan?.id || !plan.connection_id || !metric.sql || plan.sql !== metric.sql ||
      !plan.definition_digest || metric.definition?.definition_digest !== plan.definition_digest ||
      metric.name !== plan.metric) return null;
  const scalar = Object.hasOwn(metric, "value");
  const rows = metric.rows || [];
  return h(MetricReceipt, { place: props.place, id: metric.receipt_id, connection: plan.connection_id },
    scalar ? h(MetricValue, { place: props.place, value: metric.value, unit: metric.unit, label: plan.label || metric.name })
      : h("strong", null, plan.label || metric.name),
    metricScope(plan.cut) ? h("small", null, metricScope(plan.cut)) : null,
    !scalar && h("div", { style: { overflow: "auto", maxWidth: "100%", width: "100%", maxHeight: 260 } },
        h("table", null,
          h("thead", null, h("tr", null, ...(metric.columns || []).map((c,i) => h("th", { key: i }, String(c))))),
          h("tbody", null, ...rows.slice(0, 25).map((r,i) => h("tr", { key: i },
            ...r.map((v,j) => h("td", { key: j, style: { paddingInlineEnd: 12 } }, String(v ?? "—"))))))),
        rows.length > 25 ? "First 25 of " + rows.length + " rows" : !rows.length ? "No rows" : null),
    metric.coverage_note ? h("small", { role: "note" }, metric.coverage_note) : null);
});

function comparisonResult(props) {
  if (props.phase !== "result" || props.block?.isError) return null;
  const result = readAnswer(resultText(props.block))?.answer;
  return result?.left?.id && result.right?.id && result.left.id !== result.right.id && result.connection
    && result.left.metric && result.left.metric === result.right.metric && result.left.unit === result.right.unit
    && result.left.value != null && result.right.value != null && result.delta != null ? result : null;
}

const ComparisonCard = inTail(props => h("div", {
  "data-comparison-result": comparisonResult(props) ? "" : undefined,
}, h(ToolStep, props)), function ComparisonEvidence(props) {
  const result = comparisonResult(props);
  if (!result) return null;
  const { left, right } = result;
  // Replay returns exact strings, including fractions when decimals would round.
  const effects = result.attribution_status === "verified" && ["definition", "filters", "data"].every(key =>
    /^-?\d+(?:\.\d+|\/[1-9]\d*)?$/.test(String(result.effects?.[key]))) ? result.effects : null;
  const factors = [["Definition", effects?.definition], ["Filters", effects?.filters], ["Data", effects?.data]];
  const changed = factors.filter(([, amount]) => Number(amount) !== 0);
  const headline = changed.length === 1 ? { Definition: "Definition change", Filters: "Filter change", Data: "Data change" }[changed[0][0]]
    : changed.length ? "Multiple changes" : "No measured effect";
  return h("section", { "data-verified-comparison": "", className: "pramanyx-difference" },
    h("header", null, left.metric.replaceAll("_", " ").replace(/^./, c => c.toUpperCase()),
      h("strong", null, "Change ", Number(result.delta) > 0 ? "+" : "", metricNumber(result.delta), left.unit && " " + left.unit)),
    h("div", null, ...[left, right].map((side,i) => h(Fragment, { key: side.id },
      inspectMetric(side.id, result.connection, i ? "Inspect latest answer" : "Inspect earlier answer",
        h(Fragment, null, h("small", { "data-compared-receipt": side.id, "data-compared-connection": result.connection },
          i ? "Latest" : "Earlier"),
          h("span", null, metricScope(side.cut) || "All rows"),
          h("strong", null, metricNumber(side.value), side.unit && " " + side.unit)))))),
    effects && result.replay_order ? h("details", { open: true },
      h("summary", null, "Ordered replay", h("small", null, result.replay_order.map(key =>
        (key === "filters" ? "Filters " : "Data ") + metricNumber(effects[key])).join(" → "))),
      h("div", null, result.note))
    : effects ? h("details", null,
      h("summary", null, headline, h("small", null, "Verified by replay")),
      h("div", null, "Snapshot replay · Definition ", metricNumber(effects.definition),
        " · Filters ", metricNumber(effects.filters), " · Data ", metricNumber(effects.data)))
      : h("div", { role: "note" }, h("strong", null, "Cause unverified. "),
        result.note || "No complete snapshot replay is available."));
});

function Clarification({ answer, place }) {
  const { question, options, source } = answer.clarification;
  const choices = (Array.isArray(options) ? options : []).filter(option => typeof option === "string");
  const [metric, setMetric] = useState("");
  const prompt = [question, ...choices].join(" ");
  // Keep any additional explanation. Only fold a verbatim repeat of the interactive question.
  useEffect(() => {
    const tail = place?.closest('[data-chat-flow-kind="turn-tail"]');
    if (!tail) return;
    const normalize = text => text.toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
    const repeated = normalize(prompt);
    let prior;
    const check = () => {
      const reply = tail.previousElementSibling;
      if (prior !== reply) prior?.removeAttribute("data-repeated-clarification");
      prior = reply;
      if (reply?.matches('[data-chat-flow-kind="assistant-step"][data-chat-group-part="response"]')) {
        reply.toggleAttribute("data-repeated-clarification", !!repeated && normalize(reply.textContent) === repeated);
      }
    };
    const watch = new MutationObserver(check);
    watch.observe(tail.parentNode, { childList: true, characterData: true, subtree: true });
    check();
    return () => { watch.disconnect(); prior?.removeAttribute("data-repeated-clarification"); };
  }, [place, prompt]);
  return h("section", { className: "pramanyx-receipt", "aria-label": "Clarification" },
    h("strong", { style: { width: "100%" } }, question),
    source === "underspecified" && h("input", { "aria-label": "Metric to investigate", placeholder: "Metric to investigate",
      value: metric, onChange: e => setMetric(e.target.value), maxLength: 160,
      style: scopeInput }),
    ...choices.map((option, i) => h(DraftChoice, { key: i, label: option,
      question: answer.question.trim() + " I mean " + (metric.trim() ? metric.trim() + " for " : "") + option + "." })));
}

function Card(props) {
  const frame = { margin: "8px 0", fontSize: 13 };
  const asked = String(argsOf(props.block).question || "");

  if (props.phase !== "result") {
    return h("div", { style: frame }, h("div", { style: quiet }, asked ? `Asking: ${asked}` : "Asking"));
  }

  // Turned down, nothing was asked of the data: the row in the work says so, and there is no answer to be missing.
  if (props.block?.isError && turnedDown(resultText(props.block))) return null;
  const read = readAnswer(resultText(props.block));
  if (!read || props.block?.isError) {
    return h("div", { style: frame },
      h("div", null, props.block?.isError ? "This could not be answered." : "An answer came back, but this page could not read it."),
      props.inspect ? h("div", { style: { paddingTop: 8 } },
        h("button", { type: "button", style: button(false), onClick: props.inspect }, "Open the raw result")) : null);
  }

  // The answer envelope, when the result carries one: the card draws from it (the plan of record, 2026-11-27). A question
  // the platform took to the analyst comes back with its report, and is drawn as a deep answer is, its sources the
  // report's.
  if (read.answer?.status === "needs_clarification" && read.answer.clarification?.question) {
    return h(Clarification, { answer: read.answer, place: props.place });
  }
  const env = envelopeOf(read.answer);
  const report = read.answer.report && typeof read.answer.report === "object" ? read.answer.report : null;
  // Nothing was run, so there is nothing to draw. It is a row in the work ("no query run"), not a card among the
  // answers: a card of words under the reply read as a finding, and a long one buried the real answers. An answer the
  // analyst reached, or one resting on results it cites, is a card whether or not a query of its own came back.
  if (inWordsOnly(read.answer) && !(env && (report || rests(env)))) return null;
  return h(Exhibit, { answer: read.answer, whole: read.whole, asked, env,
                      deep: env && report ? deepOf(reportFacts({ report })) : null });
}

/**
 * ALLOW ONCE, IN THE CONVERSATION (2026-11-18; the user: "this 'Allow Once' card should appear inside the conversation
 * panel right? Why does it pop-out like Windows 98 info tab?"). Something the coworker asks before doing — a schedule,
 * a draft of what a word means — was put to the person by the shell's own card, which takes the question box's place
 * at the foot of the page, under a strip of its own. It is asked here instead: under the step that waits on it, in the
 * conversation, in the conversation's own type, with Reject and Allow once. The box at the foot says where the
 * question is. The answer goes to the same request the shell's card would answer (`answer("allowed-once")`), so what
 * is recorded is unchanged: the person's own click.
 */
function waitingApprovalOf(props) {
  const pick = (all) => {
    for (const status of all?.values?.() ?? []) {
      const waiting = status?.pendingInteraction;
      if (waiting && waiting.kind === "approval" && waiting.callId === props.callId && waiting.answerable !== false) return waiting;
    }
    return null;
  };
  return typeof props.useSessionStatus === "function" ? props.useSessionStatus(pick) : null;
}

function reasonOf(approval) {
  if (typeof approval?.reason === "string" && approval.reason) return approval.reason;
  const said = approval?.displayReason;
  return (said && typeof said.en === "string" && said.en) || "Go ahead with this?";
}

export function Decision({ approval }) {
  const [busy, setBusy] = useState(false);
  const answer = (outcome) => {
    setBusy(true);
    Promise.resolve(approval.answer(outcome)).catch(() => setBusy(false));
  };
  return h("div", { "data-pramanyx-decision": String(approval.callId || ""),
                    style: { display: "flex", flexWrap: "wrap", alignItems: "center", gap: "8px 12px", padding: "6px 0 10px", fontSize: 13 } },
    h("span", { style: { flex: "1 1 260px", minWidth: 0, lineHeight: 1.45 } }, reasonOf(approval)),
    h("span", { style: { display: "flex", gap: 8, flex: "none" } },
      h("button", { type: "button", disabled: busy, style: button(false), onClick: () => answer("rejected") }, "Reject"),
      h("button", { type: "button", disabled: busy, style: primary(busy), onClick: () => answer("allowed-once") }, "Allow once")));
}

/** A Pramanyx step, with the question it waits on under it while it waits. */
const decided = (View) => function DecidedStep(props) {
  const approval = waitingApprovalOf(props);
  return h("div", null, h(View, props), approval ? h(Decision, { approval }) : null);
};

/** The foot of the page while a Pramanyx step waits: where the question is. Should the step not be drawn — a
 *  conversation scrolled away from it — the question is asked here, the same way. */
function WaitingAbove(props) {
  const approval = props.matched;
  const [inPlace, setInPlace] = useState(true);
  useEffect(() => {
    const look = () => setInPlace(Boolean(document.querySelector(`[data-pramanyx-decision="${CSS.escape(String(approval?.callId || ""))}"]`)));
    look();
    const timer = setInterval(look, 1000);
    return () => clearInterval(timer);
  }, [approval?.callId]);
  if (!approval) return null;
  return h("div", { "data-pramanyx-waiting-above": "", style: { padding: "10px 16px" } },
    inPlace
      ? h("div", { style: { display: "flex", alignItems: "center", gap: 10, fontSize: 13 } },
          h("span", { style: quiet }, "Waiting for your answer in the conversation: Allow once or Reject."),
          h("button", { type: "button", className: "pramanyx-link",
            onClick: () => document.querySelector(`[data-pramanyx-decision="${CSS.escape(String(approval.callId || ""))}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" }) }, "Show it"))
      : h(Decision, { approval }));
}

export const inject = ["slots"];

/**
 * Give one Pramanyx tool its row in the list of steps, once: the answer card for a tool that answers, a named
 * step for any other. Set by `apply`. A tool that is not Pramanyx's keeps the shell's own row.
 */
let nameStepsOf = () => {};

export function apply(ctx) {
  ctx.inject(["uiWorkspace"], at => {
    at.effect(() => installKnowledgeIntent(at.uiWorkspace, appOrigin), "pramanyx-answer-card: private knowledge");
  });
  const named = new Set();
  nameStepsOf = (name) => {
    if (typeof name !== "string" || named.has(name) || !name.startsWith(PREFIX)) return;
    named.add(name);
    ctx.slots.inject("tool.call.toolview", () =>
      ctx.slots.register({ name: "tool.call.toolview", key: name },
        decided(ANSWERS.test(name) ? AnswerCard : name === PREFIX + "get_metric" ? MetricCard
          : name === PREFIX + "compare_metric_answers" ? ComparisonCard : name === PREFIX + "draft_email" ? DraftCard
          : name === PREFIX + "bring_in_file" ? BroughtInCard
          : name === PREFIX + "draft_definition" ? DraftedDefinitionCard
          : name === PREFIX + "deep_analysis" ? DeepAnalysisCard
          : name === PREFIX + "get_investigation" ? EarlierAnalysisCard
          : name === PREFIX + "deck_of_answers" ? DeckCard
          : name === PREFIX + "search_my_drive" ? DriveCard
          : name === PREFIX + "app_build" ? AppBuiltCard
          : name === PREFIX + "what_if" ? WhatIfCard
          : name === PREFIX + "more_tools" ? NoStep
          : SCHEDULES.test(name) ? ScheduleCard
          : STAGED.has(name.slice(PREFIX.length)) ? StagedCard : ToolStep)));
  };
  // What a Pramanyx step waits on is asked in the conversation, under the step; the foot of the page says where. The
  // composer's occupants are tried lowest priority first, and the shell's approval card is 1 (its question card 0, a
  // read-only helper's view -10): this one, -1, answers only Pramanyx's approvals and passes everything else on.
  ctx.slots.inject("conversation.composer", () => ctx.slots.register({
    name: "conversation.composer",
    priority: -1,
    select: ({ pendingInteraction: waiting }) =>
      (waiting && waiting.kind === "approval" && String(waiting.toolName || "").startsWith(PREFIX) ? waiting : null),
  }, WaitingAbove));
  // The tools known when this was written are named from the first call. A view is keyed by exact tool name, so
  // one added to Pramanyx since — and each custom agent's — gets its view at the end of the first turn that calls it.
  nameStepsOf(TOOL);
  for (const short of Object.keys(DOES)) nameStepsOf(PREFIX + short);
  wearStepsLook();
  foldRunningWork();
  hideToolListRows();
  foldHelperReports();
  // The shell's right-hand pane, when it has one: one kind of tab, for an answer's SQL and rows and for its chart's
  // editor. Without it the SQL opens in the card and there is no editor.
  ctx.inject(["sidebarRightTabs", "sidebarRight"], (at) => {
    at.effect(() => at.sidebarRightTabs.register({
      id: PANE, kind: PANE, patterns: [PANE_PATTERN], canOpen: () => true, title: () => "Answer",
    }), "pramanyx-answer-card: pane type");
    at.effect(() => at.slots.inject("sidebar.right.pane.tab", () =>
      at.slots.register({ name: "sidebar.right.pane.tab", key: PANE }, PaneBody)), "pramanyx-answer-card: pane body");
    at.effect(() => at.slots.inject("sidebar.right.pane.tab.title", () =>
      at.slots.register({ name: "sidebar.right.pane.tab.title", key: PANE }, PaneTitle)), "pramanyx-answer-card: pane title");
    setOpener((address) => at.sidebarRight.openResource(address));
    const inspect = e => {
      const { connection, receipt } = e.detail || {};
      if (connection && receipt) openBeside("page", pageFor.evidence(receipt, connection));
    };
    window.addEventListener("pramanyx:open-evidence", inspect);
    at.effect(() => () => {
      window.removeEventListener("pramanyx:open-evidence", inspect);
      setOpener(null);
    }, "pramanyx-answer-card: pane opener");
  });
  ctx.slots.inject("conversation.chat.turnTail", () =>
    ctx.slots.register({ name: "conversation.chat.turnTail", id: "pramanyx-coworker-answer-card" }, AnswerTail));
}

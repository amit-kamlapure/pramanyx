/**
 * ONE PRODUCT, NEVER A COPY OF ONE (the owner, 2026-11-30: "The platform table highlights when user hovers mouse over..
 * does not happen in Coworker.. I had asked to make everything equal in terms of UI/UX.. Also, the chart box edge
 * curvature is different.. why do we have to repeat things here..").
 *
 * The card drew an answer's table, chart and body with hand-made copies of the app's, and each drifted. It now draws them
 * with the app's own components (`src/web.js`). This holds it there: the card's sources reach the app's table, figure and
 * answer view, and draw no table or chart of their own — a copy cannot come back unseen. The drawing itself is
 * `draws-a-card.test.mjs`; the stylesheet that lets those components look as they do in the app is `web-css.test.mjs`.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const src = join(dirname(fileURLToPath(import.meta.url)), "..", "src");
const read = (f) => readFileSync(join(src, f), "utf8");
const sources = () => readdirSync(src).filter((f) => /\.(js|ts)$/.test(f)).map((f) => [f, read(f)]);

test("the card draws an answer with the app's own table, figure and answer view", () => {
  const web = read("web.js");
  for (const [what, from] of [["SqlResultTable", "@/components/AugTable"], ["ResultFigure", "@/components/answer/ResultFigure"],
                              ["AnswerView", "@/components/answer/AnswerView"]]) {
    assert.match(web, new RegExp(`import \\{[^}]*\\b${what}\\b[^}]*\\} from "${from}"`), `${what} is the app's, from ${from}`);
  }
  // and the card reaches them: its rows, its figure and its envelope's answer
  assert.match(read("exhibit.js"), /h\(WebTable,/, "the result grid is the app's table");
  assert.match(read("client.js"), /h\(WebFigure,/, "an answer's rows are the app's figure");
  assert.match(read("client.js"), /h\(WebAnswer,/, "an answer's envelope is the app's answer view");
});

test("no card source draws a table or a chart of its own", () => {
  for (const [f, text] of sources()) {
    assert.doesNotMatch(text, /h\(\s*"(?:table|thead|tbody|th|td)"/, `${f} builds no table of its own`);
    assert.doesNotMatch(text, /(?:createElement|h)\(\s*"(?:table|th|td)"|<table\b/, `${f} writes no table markup`);
  }
  // the card's own chart was `drawChart` (src/chart.ts), a Vega view of the card's making; the app's chart card draws now
  assert.doesNotMatch(read("client.js"), /\bdrawChart\b/, "the card draws no chart of its own");
  assert.doesNotMatch(read("exhibit.js"), /\bdrawChart\b/, "the card draws no chart of its own");
});

test("a running analysis is wrapped up in the app's words, not words of the card's own", () => {
  // 2026-12-10: under the same run the app said "Wrap up and answer" and the card "Answer now", then "Answering now"
  const client = read("client.js");
  assert.match(client, /import \{[^}]*\bWRAP_UP\b[^}]*\} from "\.\.\/\.\.\/\.\.\/\.\.\/web\/lib\/wrapUp"/,
    "the card reads the app's wrap-up words");
  assert.doesNotMatch(client, /:\s*"Answer now"|"Answering now,/, "no word of its own for the same act");
  const words = readFileSync(join(src, "..", "..", "..", "..", "web", "lib", "wrapUp.ts"), "utf8");
  assert.match(words, /export const WRAP_UP = "Wrap up and answer"/);
  assert.doesNotMatch(words, /^import /m, "the words import nothing, so the card's bundle carries only them");
});

test("a run handed on to the platform can still be wrapped up from its card", () => {
  // 2026-12-10: past five minutes the deep row (and its button) gave way to "Read an earlier analysis", and the card that
  // said "still running" offered no way to wrap it up
  const client = read("client.js");
  assert.match(client, /running && id \? h\(AnswerNow, \{ question, investigation: id \}\)/, "the still-running card offers it");
  assert.match(client, /let id = String\(investigation \|\| ""\)/, "and asks for that run, not one found by its words");
  assert.match(client, /stillGoing\(props\.block\) \? h\(LiveDeep,/, "and so does its row, while the coworker waits on it");
});

test("a deep run shows its stages and its wrap-up in the conversation while it runs, not in the folded work", () => {
  // 2026-12-10: the coworker drew "Asking: <question>" for a whole deep run, and its wrap-up sat under "Show the work"
  const client = read("client.js");
  assert.match(client, /props\.phase !== "result" \? h\(LiveDeep, \{ question: argsOf\(props\.block\)\.question \}\) : null\), \(props\) => h\(Card, props\)\)/,
    "an ask the platform takes deep shows the run while it runs");
  assert.match(client, /props\.phase !== "result" \? h\(LiveDeep, \{ question: argsOf\(props\.block\)\.question \}\)\n/,
    "and so does a deep analysis call");
  assert.doesNotMatch(client, /props\.phase !== "result" \? h\(AnswerNow/, "the wrap-up is never a row of the work");
  assert.match(client, /h\(AnswerNow, \{ question, investigation: run\.id \}\)\);\n[^]*?createPortal\(panel, place\) : null/,
    "the live panel holds the wrap-up, drawn under the running line and nowhere else");
  assert.match(client, /running\.insertAdjacentElement\("afterend", livePlace\)/, "its place is after the shell's running line");
  // two cards each putting their own place straight after the line moved each other for ever: the page hung (2026-12-10)
  assert.match(client, /^let livePlace = null;$/m, "one place, shared by every card");
  assert.match(client, /DOCUMENT_POSITION_FOLLOWING\);\n\s+if \(!placed\)/, "a place already after the line is left there");
  assert.match(client, /if \(!run \|\| !owns\) return null;/, "a run read by two cards is drawn once");
});

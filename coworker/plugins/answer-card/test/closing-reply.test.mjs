/**
 * THE COWORKER ALWAYS SHOWS ITS OWN CLOSING REPLY (the owner, 2026-12-10). A turn with an answer card drawn used to hide
 * the agent's reply as a "closing remark": the deep-analysis audit's follow-up 2b asked which cohorts had not had 90
 * days, the agent answered it in its reply ("Sep, Oct and Nov are not complete … August, 20.9%"), and the screen showed
 * only the card of the one figure it had asked on the way ("The latest order date is …"). No rule of the card's look
 * hides a reply because an answer was drawn beside it.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const client = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "..", "src", "client.js"), "utf8");
const look = /const STEPS_LOOK = `([\s\S]*?)`;/.exec(client)?.[1] ?? "";

/** The selectors of every rule in the look that hides what it matches. */
function hiding(css) {
  const out = [];
  const plain = css.replace(/\/\*[\s\S]*?\*\//g, "");
  for (const m of plain.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (/display:\s*none/.test(m[2])) out.push(...m[1].split(/,(?![^()]*\))/).map((s) => s.trim()).filter(Boolean));
  }
  return out;
}

test("the card's look is read", () => {
  assert.ok(look.length > 1000, "STEPS_LOOK was found in client.js");
  assert.ok(hiding(look).some((s) => s.includes("[data-pramanyx-helpers]")), "the helpers' rule is read as one that hides");
});

test("no rule hides the agent's reply because an answer is drawn in its turn", () => {
  const hidesReplyForAnswer = hiding(look).filter((s) => s.includes('[data-chat-flow-kind="assistant-step"]')
    && s.includes("[data-pramanyx-answers]"));
  assert.deepEqual(hidesReplyForAnswer, []);
});

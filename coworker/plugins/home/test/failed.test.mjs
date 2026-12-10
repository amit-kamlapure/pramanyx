// A turn that failed is said in a sentence (the 2026-12-08 audit): the coworker showed the provider's 429 as raw JSON,
// promising a fallback over a turn nothing had answered, with nothing to press.
import { test } from "node:test";
import assert from "node:assert/strict";

import { lastAsked, plainFailure, sayPlainly } from "../src/failed.js";

const PLAN = '429: {"message":"Your ChatGPT plan\'s usage limit is reached (subscription_sharing_usage_limit_exceeded). See https://chatgpt.com/settings/usage; calls go to the fallback until it resets.","type":"chatgpt_plan","code":"subscription_sharing_usage_limit_exceeded","param":null}';
const DOOR = '429 {"error":{"message":"The organisation\'s model (gpt-main) is out of its allowance, and no fallback model can answer right now. Nothing was answered. Ask again once the allowance resets, or an admin can set a fallback model in Settings ▸ Models.","type":"allowance_spent","code":"allowance_spent"}}';

test("the provider's JSON is never what a person reads: the sentence inside it is", () => {
  const door = plainFailure(DOOR);
  assert.equal(door.status, 429);
  assert.match(door.said, /^The organisation's model \(gpt-main\) is out of its allowance, and no fallback model can answer right now\./);
  assert.doesNotMatch(door.said, /[{}"]|allowance_spent/);
});

test("a refusal that promises a fallback over a turn that failed is not repeated", () => {
  const plan = plainFailure(PLAN);
  assert.equal(plan.said, "The organisation's model is out of its allowance or over its rate limit, and nothing answered. Ask again in a few minutes.");
  assert.doesNotMatch(plan.said, /calls go to the fallback|subscription_sharing/);
});

test("a reply with no words is said by its status; what is already words is left alone", () => {
  assert.match(plainFailure('502: {"status":502}').said, /did not answer\. Ask again in a moment\.$/);
  assert.match(plainFailure('HTTP 401 {"error":{"type":"door_key"}}').said, /Restart the coworker after the API/);
  assert.equal(plainFailure("The request was interrupted."), null);
  assert.equal(plainFailure('418: {"teapot":true}'), null);          // nothing this can say: the shell's own text stays
  assert.equal(plainFailure(""), null);
});

/** The least of a page that the row's rewriting touches. */
function page(messageText, asked = "orders by status last month", codeText = "RATE_LIMIT") {
  const el = (text = "") => ({ textContent: text, dataset: {}, hidden: false, children: [], listeners: {},
    appendChild(child) { this.children.push(child); }, addEventListener(kind, fn) { this.listeners[kind] = fn; } });
  const message = el(messageText), code = el(codeText), copy = el();
  message.parentNode = copy;
  const row = { querySelector: (q) => (q.includes("turnErrorMessage") ? message : q.includes("turnErrorCode") ? code : null) };
  const user = { textContent: asked, querySelector: () => null };
  const doc = { createElement: () => el(), querySelectorAll: (q) => (q.includes("userRow") ? [{ textContent: "earlier", querySelector: () => null }, user] : []) };
  return { row, message, code, copy, doc };
}

test("the failed turn's row reads as the sentence, its code is put away, and Ask again hands back the last message", () => {
  const { row, message, code, copy, doc } = page(DOOR);
  const asked = [];
  assert.equal(sayPlainly(row, { ask: (text) => asked.push(text), doc }), true);
  assert.match(message.textContent, /^The organisation's model \(gpt-main\) is out of its allowance/);
  assert.equal(code.hidden, true);
  assert.equal(copy.children.length, 1);
  assert.equal(copy.children[0].textContent, "Ask again");
  copy.children[0].listeners.click();
  assert.deepEqual(asked, ["orders by status last month"]);
  assert.equal(sayPlainly(row, { ask: () => {}, doc }), false, "a row is rewritten once");
  assert.equal(copy.children.length, 1);
});

test("a failed turn that is already plain words is left as the shell drew it, with no button", () => {
  const { row, message, code, copy, doc } = page("The request was interrupted.");
  assert.equal(sayPlainly(row, { ask: () => {}, doc }), false);
  assert.equal(message.textContent, "The request was interrupted.");
  assert.equal(code.hidden, false);
  assert.equal(copy.children.length, 0);
});

test("the message is read from its bubble, never with the time and buttons beside it", () => {
  // seen on the scratch coworker: "Ask again" drafted "and the month before?09:43"
  const bubble = { textContent: "and the month before?" };
  const row = { textContent: "and the month before?09:43", querySelector: (q) => (q.includes("_bubble_") ? bubble : null) };
  assert.equal(lastAsked({ querySelectorAll: () => [row] }), "and the month before?");
});

test("the last thing the person asked is read from the conversation on screen", () => {
  assert.equal(lastAsked(page("x", "  revenue\n yesterday ").doc), "revenue yesterday");
  assert.equal(lastAsked({ querySelectorAll: () => [] }), "");
});

test("the shell's own line for a refused call is not left standing: the coworker holds no provider's key", () => {
  // the model door switched off in Settings (a 403) read as "API key is invalid" on the scratch install, 2026-12-09
  const { row, message, code, copy, doc } = page("API key is invalid", "and the month before?", "AUTH");
  assert.equal(sayPlainly(row, { ask: () => {}, doc }), true);
  assert.match(message.textContent, /^Pramanyx refused the coworker's model call\. Either an admin has not allowed/);
  assert.match(message.textContent, /restart the coworker\.$/);
  assert.equal(code.hidden, true);
  assert.equal(copy.children[0].textContent, "Ask again");
});

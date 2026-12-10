/**
 * The coworker and the app as one product (audit R10, 2026-12-09): a what-if is a control worked from its own formula,
 * an app built here is shown here with the way to open it, and every answer opens in the app.
 *
 *   node --test coworker/plugins/answer-card/test/
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import { assumptionWords, figureWords, resultWords, whatIfOf, workedAt } from "../src/whatif.js";
import { builtOf, firstSentences, testWords } from "../src/built.js";
import { appConversation } from "../src/handoff.js";
import { DOES } from "../src/steps.js";

// What `what_if` returned for the audit's question (`pramanyx/record/what_if.py`, through the MCP tool).
const DRAWN = {
  drawn: true, connection_id: "8233e4fd", question: "If the return rate in Jeans fell by 20%…", label: "Net revenue, Jeans, Q3 2026",
  formula: "net + returned_value * fall", unit: "USD",
  inputs: [{ name: "net", label: "Net revenue", value: 94890.57, answer_id: "jeans-money" },
           { name: "returned_value", label: "Value of returned items", value: 11011.95, answer_id: "jeans-money" }],
  assumption: { name: "fall", label: "Fall in the return rate", value: 0.2, as_is: 0, min: 0, max: 1, step: 0.05, unit: "percent" },
  value: 97092.96, as_is_value: 94890.57, method: "identity",
  must_say: ["Fall in the return rate is an assumption, not data", "held fixed: net, returned_value", "exact under the formula net + returned_value * fall"],
};

test("a what-if is worked from its own formula as the control moves, and agrees with the platform where it was checked", () => {
  const w = whatIfOf(JSON.stringify(DRAWN));
  assert.equal(w.failed, undefined);
  assert.ok(Math.abs(workedAt(w, 0.2) - DRAWN.value) < 0.005, "the platform's own figure at the person's value");
  assert.ok(Math.abs(workedAt(w, 0) - DRAWN.as_is_value) < 0.005, "and as it was");
  assert.ok(Math.abs(workedAt(w, 0.5) - (94890.57 + 11011.95 * 0.5)) < 0.005, "a value the platform never worked: the formula's");
  assert.equal(resultWords(workedAt(w, 0.2), "USD"), "$97,092.96");
  assert.equal(assumptionWords(0.2, "percent"), "20%");
  assert.equal(assumptionWords(0.125, "percent"), "12.5%");
  // a base figure as precise as it was given (live, 2026-12-09: a rate of 0.1094 read "0.11")
  assert.equal(figureWords(0.10939), "0.1094");
  assert.equal(figureWords(106871.88), "106,871.88");
});

test("a what-if the platform refused is said, never drawn", () => {
  assert.match(whatIfOf(JSON.stringify({ drawn: false, refused: "'avg' = 74.36 is not a figure in the rows" })).failed, /74\.36/);
  assert.ok(whatIfOf("not json").failed);
  assert.ok(whatIfOf(JSON.stringify({ ...DRAWN, assumption: { ...DRAWN.assumption, min: 1, max: 0 } })).failed);
  assert.match(whatIfOf(JSON.stringify({ ...DRAWN, formula: "net +" })).failed, /formula/);
});

test("an app built here is named, said and opened in the app", () => {
  const got = builtOf(JSON.stringify({
    built: true, app_id: "audit-12-08-november-returns-what-if-50b4d0", title: "November returns what-if", test: "passed",
    answer: "A what-if for November returns: move the return rate and see net revenue. It is in Apps under its name. Ask me for changes.",
    findings: [],
  }), "http://localhost:3010", "8233e4fd");
  assert.equal(got.name, "November returns what-if");
  assert.equal(got.said, "A what-if for November returns: move the return rate and see net revenue. It is in Apps under its name.");
  assert.equal(got.href, "http://localhost:3010/?tab=dashboards&conn=8233e4fd&dashboard=audit-12-08-november-returns-what-if-50b4d0");
  assert.equal(testWords("passed"), "Tested in a browser before it was kept: it passed.");
  assert.match(builtOf(JSON.stringify({ built: false, sentences: ["Say what the app should show and do."] }), "x").failed, /Say what/);
  assert.equal(firstSentences("One. Two. Three."), "One. Two.");
});

test("every answer opens as the same conversation in the app", () => {
  assert.equal(appConversation("http://localhost:3010", "session-3f6784fa-8d09", "8233e4fd"),
               "http://localhost:3010/?tab=chat&chat=coworker%3Asession-3f6784fa-8d09&conn=8233e4fd");
  assert.equal(appConversation("http://localhost:3010", "", "8233e4fd"), "", "no conversation known, no link");
  assert.equal(appConversation("http://localhost:3010", "x\"><script>", ""), "");
  assert.equal(appConversation("http://localhost:3010", "s1", "bad id!"), "http://localhost:3010/?tab=chat&chat=coworker%3As1");
});

test("the new tool reads as what it did", () => {
  assert.equal(DOES.what_if[0], "Drew a what-if you can adjust");
});

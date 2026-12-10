// One record for both places (2026-11-20): the conversations of the platform's this coworker lists.
import { test } from "node:test";
import assert from "node:assert/strict";

import { inTheApp, withOthers } from "../src/threads.js";

const ROWS = [
  { session_id: "siao31vmhenb1eca3amgc", title: "Give the line a neon glow", turns: 2 },
  { session_id: "coworker:session-77aa11bb", title: "How many orders were delivered?", turns: 1 },
  { session_id: "grp1", title: "Weekly sales review", shared: true, owner: "bo", members: ["ana"] },
];

test("the person's own conversations in the app are listed, and not this coworker's own nor those with others", () => {
  assert.deepEqual(inTheApp(ROWS).map((t) => t.session_id), ["siao31vmhenb1eca3amgc"]);
  assert.deepEqual(withOthers(ROWS).map((t) => t.session_id), ["grp1"]);
  assert.deepEqual(inTheApp(null), []);
});

// ── audit R10 (2026-12-09): a conversation in the app is carried on here, and Schedules opens on a real connection ──
import { continuedFrom, scheduleConnectionOf } from "../src/threads.js";

test("a conversation in the app is carried on with what was asked and answered, on its connection", () => {
  const turns = [
    { id: "a1", question: "What is a premium order?", headline: "A premium order is one over $150.", envelope: { provenance: { connection_id: "8233e4fd" } } },
    { id: "a2", question: "How many were there last month?", headline: "There were 1,204 premium orders in November 2026.", envelope: { provenance: { connection_id: "8233e4fd" } } },
  ];
  const got = continuedFrom(turns, "76getd3fj8mzpxhkdmafn");
  assert.equal(got.connection, "8233e4fd");
  assert.equal(got.prompt, "Carrying on from my conversation in the app (76getd3fj8mzpxhkdmafn):\n" +
    "- I asked: “What is a premium order?” — answered: “A premium order is one over $150.” (answer a1)\n" +
    "- I asked: “How many were there last month?” — answered: “There were 1,204 premium orders in November 2026.” (answer a2)\n\nNext: ");
  // only the last few, and a conversation that could not be read still begins
  const many = Array.from({ length: 6 }, (_, i) => ({ id: `t${i}`, question: `q${i}`, headline: `h${i}` }));
  assert.equal(continuedFrom(many, "s").prompt.split("\n").filter((l) => l.startsWith("- ")).length, 3);
  assert.equal(continuedFrom([], "s").prompt, "Carrying on from my conversation in the app (s). Next: ");
});

test("Schedules opens on the connection last asked about, never the workspace's own folder", () => {
  const all = [{ id: "workspace" }, { id: "pramanyx_ops" }, { id: "sheets" }, { id: "8233e4fd" }, { id: "dcc63d83" }];
  assert.equal(scheduleConnectionOf(all, [{ connection_id: "workspace" }, { connection_id: "dcc63d83" }]), "dcc63d83");
  assert.equal(scheduleConnectionOf(all, []), "8233e4fd");
  assert.equal(scheduleConnectionOf([{ id: "workspace" }], []), "");
});

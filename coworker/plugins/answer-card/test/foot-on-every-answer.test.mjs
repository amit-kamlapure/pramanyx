/**
 * Every coworker answer has its foot (the audit, 2026-12-08: no 👍 👎 on any coworker answer seen, new or past — the
 * thumbs and "Schedule it / Keep on a dashboard / Make an agent from it" are drawn only for an answer on a
 * connection, and an agent's answer named none).
 *
 *   node --test coworker/plugins/answer-card/test/
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { connectionOf } from "../src/connection.js";

const client = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "..", "src", "client.js"), "utf8");

test("an answer's connection is read from wherever the answer says it", () => {
  assert.equal(connectionOf({ connection: "c1" }), "c1");
  assert.equal(connectionOf({ connection_id: "c2" }), "c2");                         // an agent's answer, folded
  assert.equal(connectionOf({ envelope: { connection_id: "c3" } }), "c3");
  assert.equal(connectionOf({ envelope: { provenance: { connection_id: "c4" } } }), "c4");
  assert.equal(connectionOf({ receipt: { artifact: { conn_id: "c5" } } }), "c5");    // an answer kept before the field
  assert.equal(connectionOf({ receipt: { connection: { id: "c6" } } }), "c6");
  assert.equal(connectionOf({ headline: "no connection anywhere" }), "");
  assert.equal(connectionOf(null), "");
});

test("the card gives every answer it reads its connection, before anything is drawn from it", () => {
  // `inOneShape` is the one place a tool result becomes the card's answer: the foot reads `answer.connection`
  assert.match(client, /function inOneShape\(answer\) \{[\s\S]*?if \(!out\.connection\) out\.connection = connectionOf\(out\);[\s\S]*?return out;/);
  // and the foot's gate is that field: thumbs for an answer with an id on a connection
  assert.match(client, /const canJudge = Boolean\(id && connection\);/);
});

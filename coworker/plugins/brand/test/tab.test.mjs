import { test } from "node:test";
import assert from "node:assert/strict";
import { nameTheTab } from "../src/tab.js";

test("Coworker keeps its title through shell navigation and chat changes", () => {
  const doc = { head: {}, title: "Pramanyx" };
  let update;
  class Observer {
    constructor(callback) { update = callback; }
    observe(target) { assert.equal(target, doc.head); }
    disconnect() { update = undefined; }
  }
  const stop = nameTheTab(doc, Observer);
  assert.equal(doc.title, "Coworker");
  for (const title of ["Agents", "Orders — DeepSeek Harness", "Settings", ""]) {
    doc.title = title;
    update();
    assert.equal(doc.title, "Coworker");
  }
  stop();
  assert.equal(update, undefined);
});

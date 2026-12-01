// The screen the coworker's page shows before any plugin has loaded (2026-11-18): Pramanyx's mark and quieter words.
import { test } from "node:test";
import assert from "node:assert/strict";

import { STYLE, SCRIPT, WORDS, apply, bootRows } from "../lib/index.js";

test("the page's head takes a style and a script, each safe to set inside its own element", () => {
  const rows = bootRows();
  assert.deepEqual(rows.map((r) => r.kind), ["style", "style", "script"]);
  assert.ok(!STYLE.includes("</style"), "a style that closes its element early");
  assert.ok(!SCRIPT.includes("</script"), "a script that closes its element early");
  assert.ok(STYLE.includes("data:image/png;base64,") && STYLE.includes("[data-dsh-boot]"));
});

test("it says what is happening in the app's words, never the shell's", () => {
  for (const said of [WORDS.opening, WORDS.slow, WORDS.stuck, WORDS.failed, WORDS.reload, WORDS.details]) assert.ok(SCRIPT.includes(said));
  assert.ok(!/HARNESS|Loading plugins|Failed to load plugins/.test(SCRIPT + STYLE));
  assert.doesNotThrow(() => new Function(SCRIPT));                              // it parses as a classic script
});

test("the host half adds its rows when the page is rendered", () => {
  let handler = null;
  const routes = [];
  apply({ on: (name, fn) => { if (name === "webserver/index-inject") handler = fn; }, effect: (fn) => fn(),
          webServer: { register: (r) => { routes.push(r.path); return () => {}; } } });
  const table = [];
  handler(table);
  assert.equal(table.length, 3);
  assert.deepEqual(routes, ["/pramanyx-fonts"]);                                // the app's faces, served
});

test("the tab never shows the shell's name: \"Coworker\" from the first moment, a conversation's name without the suffix",
     async (t) => {
  // the user, 2026-11-30: "when refreshed, flashes the DeepSeek harness as the name in the chrome tab for a split second"
  const { createRequire } = await import("node:module");
  const { join, dirname } = await import("node:path");
  const { fileURLToPath } = await import("node:url");
  const web = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..", "..", "web", "package.json");
  let JSDOM;
  try { ({ JSDOM } = createRequire(web)("jsdom")); } catch { t.skip("the web app's modules are not installed"); return; }
  const dom = new JSDOM("<!doctype html><html><head><title>DeepSeek Harness</title></head><body></body></html>",
                        { runScripts: "outside-only" });
  dom.window.eval(SCRIPT);
  assert.equal(dom.window.document.title, "Coworker");
  dom.window.document.title = "Revenue by Category Last Month — DeepSeek Harness";
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(dom.window.document.title, "Revenue by Category Last Month");
  dom.window.document.title = "DeepSeek Harness";
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(dom.window.document.title, "Coworker");
});


test("the page is set in the app's own faces: declared for the whole page, under the names the app's tokens read", async () => {
  // the user, 2026-11-30: "can we finally have a common font size across the platform and coworker?" — the coworker's
  // page had none of the app's faces, and every line fell back to the system face
  const { FACES } = await import("../lib/index.js");
  for (const family of ["Inter", "Source Sans 3", "JetBrains Mono"]) assert.ok(FACES.includes(`font-family: "${family}"`), family);
  assert.ok(FACES.includes('--font-source-sans: "Source Sans 3"') && FACES.includes('--font-inter: "Inter"'));
  const { latinFaces } = await import("../../../fonts.mjs");
  const css = `@font-face{font-family:'Inter';src:url(/_next/static/media/a-s.woff2) format('woff2');unicode-range:U+0460-052F}
    @font-face{font-family:'Inter';src:url(/_next/static/media/b-s.p.woff2) format('woff2');unicode-range:U+0000-00FF, U+0131}
    @font-face{font-family:'Source Sans 3';src:url(/_next/static/media/c.p.woff2) format('woff2');unicode-range:U+0000-00FF}`;
  assert.deepEqual(latinFaces(css), { "Inter": "/_next/static/media/b-s.p.woff2", "Source Sans 3": "/_next/static/media/c.p.woff2" });
  // Turbopack's build writes the range short and the family bare
  const turbo = `@font-face { font-family: Inter; src: url("../media/x.woff2") format("woff2"); unicode-range: U+460-52F; }
    @font-face { font-family: Inter; src: url("../media/y.woff2") format("woff2"); unicode-range: U+0-FF, U+131; }`;
  assert.deepEqual(latinFaces(turbo), { "Inter": "../media/y.woff2" });
  assert.deepEqual(latinFaces(`@font-face { font-family: Inter; src: url("../media/z.woff2"); unicode-range: U+??, U+131; }`),
                   { "Inter": "../media/z.woff2" });
});

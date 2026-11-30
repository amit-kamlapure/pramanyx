/**
 * The card, DRAWN: the built bundle (`coworker/build.sh` writes lib/client.js) is loaded as the shell's module loader
 * loads it, into a page (jsdom, from web/), and an answer is drawn the way the shell draws a tool's result. Every other
 * test here reads a pure helper; 2026-11-25 showed what that misses (a name never declared threw in the page, and the
 * shell dropped every deep report's card for two days). Skipped — and saying why — when the bundle is not built, is
 * older than its sources, or the web app's modules are not installed.
 *
 *   sh coworker/build.sh && node --test coworker/plugins/answer-card/test/*.test.mjs
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const plugin = join(here, "..");
const bundle = join(plugin, "lib", "client.js");
const web = join(plugin, "..", "..", "..", "web");

function whyNot() {
  if (!existsSync(bundle)) return "the bundle is not built (sh coworker/build.sh)";
  const built = statSync(bundle).mtimeMs;
  const stale = readdirSync(join(plugin, "src")).find((f) => statSync(join(plugin, "src", f)).mtimeMs > built);
  if (stale) return `the bundle is older than src/${stale} (sh coworker/build.sh)`;
  try { createRequire(join(web, "package.json")).resolve("jsdom"); } catch { return "the web app's modules are not installed"; }
  return "";
}

/** Draw one tool result as the shell would, and return the card's sections' text, top to bottom. */
async function draw(tool, result, click = []) {
  const need = createRequire(join(web, "package.json"));
  const { JSDOM } = need("jsdom");
  const dom = new JSDOM('<!doctype html><body><div id="row"></div><div data-chat-flow-kind="turn-tail"><div data-pramanyx-answers></div></div></body>',
                        { pretendToBeVisual: true, url: "http://localhost/" });
  const w = dom.window;
  // jsdom has no layout, so none of the observers layout feeds, and no media queries: the page's are stood in for, as
  // the web app's own component tests stand them in (`web/vitest.setup.ts`)
  w.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  w.matchMedia = (query) => ({ matches: false, media: query, onchange: null, addListener() {}, removeListener() {},
                               addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false });
  for (const k of ["window", "document", "navigator", "Node", "MutationObserver", "HTMLElement", "HTMLTextAreaElement", "Event",
                   "CustomEvent", "localStorage", "getComputedStyle", "CSS", "Element", "SVGElement", "DOMParser",
                   "ResizeObserver", "matchMedia", "requestAnimationFrame", "cancelAnimationFrame", "HTMLDivElement",
                   "HTMLCanvasElement", "MouseEvent", "KeyboardEvent", "DocumentFragment"]) {
    Object.defineProperty(globalThis, k, { value: w[k], configurable: true, writable: true });
  }
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  globalThis.fetch = async () => ({ ok: false, status: 404, json: async () => ({}) });
  w.HTMLCanvasElement.prototype.getContext = () => null;          // jsdom draws no canvas; the chart draws as SVG
  const React = need("react"), ReactDOM = need("react-dom"), client = need("react-dom/client");
  const modules = { react: React, "react-dom": ReactDOM, "react/jsx-runtime": need("react/jsx-runtime") };
  let loaded = null;
  w.__ModuleLoader__ = { load: ({ factory }) => { loaded = factory((name) => modules[name] ?? {}); } };
  // with no `process`, as in a page: Node's let a bundle that read one pass here and throw in the coworker (2026-11-30)
  new Function("window", "process", readFileSync(bundle, "utf8"))(w, undefined);
  const views = new Map();
  loaded.apply({ slots: { inject: (_n, make) => make(), register: (spec, View) => { if (spec.key) views.set(spec.key, View); return () => {}; } },
                 inject: () => {} });
  const text = JSON.stringify(result, null, 2);
  const root = client.createRoot(document.getElementById("row"));
  await React.act(async () => {
    root.render(React.createElement(views.get(tool), { phase: "result", toolName: tool, callId: "c1",
      block: { kind: "tool-call", name: tool, args: { question: result.question || "" }, text } }));
  });
  await React.act(async () => { await new Promise((r) => setTimeout(r, 300)); });   // the card finds the end of its turn
  for (const label of click) {
    const button = [...document.querySelectorAll("[data-pramanyx-answers] button")].find((b) => b.textContent.trim().startsWith(label));
    await React.act(async () => { button?.dispatchEvent(new w.MouseEvent("click", { bubbles: true })); });
  }
  const card = document.querySelector("[data-pramanyx-answers]").firstElementChild;
  // an answer with an envelope is the app's own answer view (`web/components/answer/AnswerView`): its sections are the
  // view's, in its order; an older result is the card's own layout
  const view = card?.querySelector('[data-testid="answer-view"]');
  const sections = card ? [...(view ?? card).children].map((el) => (el.textContent || "").replace(/\s+/g, " ").trim()) : [];
  const html = card ? card.outerHTML : "";
  await React.act(async () => root.unmount());
  return { sections, card, view, html };
}

const ENVELOPE = {
  version: 2, question: "Why did returns rise in October?", headline: "Returns rose to **9.2%** in October",
  body: "Mostly in footwear, after the new supplier.", grid: null, chart: null,
  caveats: ["October is partial."], follow_ups: ["Which brands?"],
  figures: [{ label: "Return rate", value: "9.2%", note: "October" }],
  exhibits: [{ claim: "Footwear leads the rise", grid: { columns: ["category", "rate"], rows: [["footwear", 0.12], ["bags", 0.05]], caption: "" },
               chart: { chart_type: "bar", chart_config: {} }, caveats: ["Bags is a new line."] }],
  gaps: "Whether exchanges count.",
  provenance: { investigation_id: "inv7", connection_id: "c1", sql: ["SELECT 1"],
                path: { kind: "diagnose", depth: "deep", engine: "analyst", why: "a why" } },
  error: "",
};

const at = (sections, start) => sections.findIndex((s) => s.startsWith(start));

test("a deep answer is drawn from its envelope, in the card's order", { skip: whyNot() || false }, async () => {
  const report = { headline: "Returns rose to 9.2% in October", closing_summary: "Fix the supplier.", recommendations: ["Audit footwear"],
                   phases: [{ phase_id: "drivers", status: "complete", findings: [{ sql: "SELECT 1" }] }] };
  const { sections, card } = await draw("mcp__pramanyx__deep_analysis", {
    question: ENVELOPE.question, connection: "c1", investigation_id: "inv7", status: "complete", envelope: ENVELOPE, report, report_kind: "ada" });
  assert.ok(card.hasAttribute("data-pramanyx-envelope") && card.hasAttribute("data-pramanyx-deep-report"));
  // drawn by the app's answer view (2026-11-30, the owner: one product, never a copy of one), in its order: what a deep
  // analysis adds — its bottom line and actions — in the place the app gives a report's evidence
  const order = ["Returns rose to 9.2% in October", "Mostly in footwear", "9.2%Return rateOctober", "Exhibits",
                 "Bottom lineFix the supplier.", "Recommended actions", "⚠ October is partial.⚠ Bags is a new line.", "What it couldn't seeWhether exchanges count.",
                 "How it was answeredA why · answered by the analyst · deep", "Follow-ups · 1"];
  const found = order.map((s) => at(sections, s));
  assert.ok(found.every((i) => i >= 0), `every section is drawn: ${JSON.stringify(sections)}`);
  assert.deepEqual(found, [...found].sort((a, b) => a - b), "in the order the envelope is read");
});

test("a quick answer keeps what its result says beside the envelope, and its source opens to its rows and SQL",
     { skip: whyNot() || false }, async () => {
  const envelope = { ...ENVELOPE, headline: "Most orders are shipped", body: "Shipped leads with **40**.", figures: [], exhibits: [], gaps: "",
                     grid: { columns: ["status", "n"], rows: [["shipped", 40], ["returned", 2]], caption: "" },
                     chart: { chart_type: "auto", chart_config: {} },
                     provenance: { investigation_id: "t1", connection_id: "c1", sql: ["SELECT status, COUNT(*) FROM orders GROUP BY 1"],
                                   path: { kind: "describe", depth: "quick", engine: "quick core" } } };
  const result = { question: "orders by status", connection: "c1", envelope, answer: "Most orders are shipped",
                   sql: "SELECT status, COUNT(*) FROM orders GROUP BY 1", columns: ["status", "n"], rows: [["shipped", 40], ["returned", 2]],
                   row_count: 2, narrative: { narrative: "Shipped leads with **40**.", anomalies: ["Returns are low."] },
                   warning: { issues: ["Counts items, not orders."], kind: "" }, investigation_id: "t1", has_receipt: false };
  const { sections, view, html } = await draw("mcp__pramanyx__ask", result, ["1 source"]);
  assert.ok(view, "drawn by the app's answer view");
  for (const s of ["Most orders are shipped", "Counts items, not orders.", "Shipped leads with 40.", "2 rows",
                   "What stands out•Returns are low.", "⚠ October is partial.", "How it was answeredA figure · answered by the quick answer · quick"]) {
    assert.ok(sections.some((x) => x.includes(s)), `${s} is drawn: ${JSON.stringify(sections)}`);
  }
  // what the platform found wrong is the app's amber line under the headline
  assert.ok(sections[1].startsWith("Counts items, not orders."), `under the headline: ${JSON.stringify(sections)}`);
  assert.ok(sections.at(-1).includes("SELECT status, COUNT(*) FROM orders GROUP BY 1"), "its source shows the SQL");
  // no "Narrative" label over the answer, as the platform's has none (the user, 2026-11-30); the figures the query
  // computed are said under the result
  assert.equal(sections.filter((x) => x.startsWith("Narrative")).length, 0, "no Narrative label");
  assert.ok(!sections.some((x) => x.startsWith("Computed")), `no "Computed" label (2026-11-30): ${JSON.stringify(sections)}`);
  assert.ok(sections.some((x) => x.includes("Source: orders·2 rows")), `the chart card says its source: ${JSON.stringify(sections)}`);
  // its rows are the app's result table, in the answer and under its source: head controls that only the hovered head
  // shows, the app's grid — never a table of the card's own
  assert.ok((html.match(/data-testid="head-controls"/g) ?? []).length >= 4, "the app's table, its head controls on each head");
  assert.ok(/class="[^"]*ant-table/.test(html), "the app's table");
  // and the same result from a platform before the envelope is drawn as it was
  const { sections: before, card } = await draw("mcp__pramanyx__ask", { ...result, envelope: undefined });
  assert.ok(!card.hasAttribute("data-pramanyx-envelope"));
  assert.ok(before[0] === "Most orders are shipped" && before.some((x) => x.startsWith("What stands out")));
  assert.ok(!before.some((x) => x.startsWith("How it was answered:")), "with no envelope there is no path to say");
});

test("the parts the conversation composed are drawn after the figures, a fact's reading as a mark and never its word",
     { skip: whyNot() || false }, async () => {
  // 2026-11-30: the web drew `present` parts above the headline with "good"/"info" chips; the coworker drew none
  const envelope = { ...ENVELOPE, headline: "Outerwear & Coats led October 2026 revenue at $48,281.45.", body: "", exhibits: [], gaps: "",
                     figures: [], caveats: [], parts: [{ kind: "fact_set", title: "October 2026", facts: [
                       { label: "Outerwear & Coats", value: "$48,281.45", status: "good" },
                       { label: "Total categories", value: "26", status: "info" }] }],
                     provenance: { connection_id: "c1", sql: [], path: { kind: "describe", depth: "quick", engine: "converse" } } };
  const { sections, card } = await draw("mcp__pramanyx__ask", {
    question: "Revenue by category last month?", connection: "c1", envelope, answer: envelope.headline, investigation_id: "t2",
    sql: "SELECT category, SUM(sale_price) FROM order_items GROUP BY 1", columns: ["category", "revenue_usd"],
    rows: [["Outerwear & Coats", 48281.45], ["Jeans", 45657.16]], row_count: 2, has_receipt: false });
  const parts = sections.findIndex((x) => x.includes("Outerwear & Coats$48,281.45Total categories26"));
  assert.ok(parts > 0 && parts > at(sections, "Outerwear & Coats led October 2026"), `drawn after the headline: ${JSON.stringify(sections)}`);
  assert.ok(!sections[parts].match(/\bgood\b|\binfo\b/), "never the tone's word");
});

test("an answer whose only structure is the parts it composed is still a card", { skip: whyNot() || false }, async () => {
  const envelope = { ...ENVELOPE, headline: "Three automations run each morning.", body: "", exhibits: [], gaps: "", figures: [], caveats: [],
                     parts: [{ kind: "fact_set", facts: [{ label: "Morning anomalies", value: "daily at 09:00 UTC" }] }],
                     provenance: { connection_id: "c1", sql: [], path: { kind: "describe", depth: "quick", engine: "converse" } } };
  const { sections } = await draw("mcp__pramanyx__ask", { question: "What runs each morning?", connection: "c1", envelope, answer: envelope.headline });
  assert.ok(sections.some((x) => x.includes("Morning anomaliesdaily at 09:00 UTC")), JSON.stringify(sections));
});

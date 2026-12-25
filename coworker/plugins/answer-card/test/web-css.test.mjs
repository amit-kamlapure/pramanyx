/**
 * The app's stylesheet, as the card brings it into the coworker's page (`coworker/webcss.mjs`), restyles nothing but what
 * the card keeps under `.pmx-web`. The card draws with the app's own components (`src/web.js`), and they are styled by
 * the app's own stylesheet — Tailwind's utilities and preflight, Radix Themes, the app's tokens and its element rules
 * (`button`, `a`, `html, body`). Loaded unscoped into the shell's page, any of those would restyle the shell. So every
 * rule of the built stylesheet is held here to the scope, and the utilities the components rely on are held to be there
 * (2026-11-30: the head controls of a result table show only on the hovered head — `group-hover/head` — which the
 * coworker never had, so every head showed them).
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const coworker = join(here, "..", "..", "..");
const web = join(coworker, "..", "web");

function whyNot() {
  try { createRequire(join(web, "package.json")).resolve("@tailwindcss/postcss"); } catch { return "the web app's modules are not installed"; }
  return "";
}

/** The stylesheet the card would carry, for the app's answer modules. */
async function built() {
  const { build } = await import(join(coworker, "webcss.mjs"));
  const files = ["components/AugTable.tsx", "components/answer/ResultFigure.tsx", "components/answer/AnswerView.tsx",
                 "components/query/ResultsGrid.tsx", "components/query/ColumnFilterMenu.tsx", "components/charts/ResultChartCard.tsx", "components/ui/button.tsx"]
    .map((f) => join(web, f));
  return build(files);
}

/** The selectors of a leading `:is(…)` list, split at its top-level commas — or null when `sel` does not open with one.
 *  The minifier folds two rules that differ only in their selector into one `:is(a,b)` (2026-12-10: the rail's
 *  `.aug-nav-item:hover .aug-nav-help, .aug-nav-item:focus-visible .aug-nav-help`), so a scoped pair reads as one
 *  selector that opens with `:is(`: each selector inside it is what has to be scoped. */
export function leadingIs(sel) {
  if (!sel.startsWith(":is(")) return null;
  const parts = [];
  let depth = 0, from = 4;
  for (let i = 4; i < sel.length; i++) {
    const c = sel[i];
    if (c === "(" || c === "[") depth++;
    else if ((c === ")" || c === "]") && depth > 0) depth--;
    else if (c === "," && depth === 0) { parts.push(sel.slice(from, i)); from = i + 1; }
    else if (c === ")" && depth === 0) { parts.push(sel.slice(from, i)); return parts.map((p) => p.trim()); }
  }
  return null;
}

/** Whether a built selector can only match inside the card's element. */
export function scoped(sel) {
  const inner = leadingIs(sel);
  return inner ? inner.every((s) => s.startsWith(".pmx-web")) : sel.startsWith(".pmx-web");
}

test("a folded :is() list is scoped only when every selector in it is", () => {
  assert.equal(scoped(":is(.pmx-web .a:hover .b,.pmx-web .a:focus-visible .b)"), true);
  assert.equal(scoped(":is(.pmx-web .a:hover .b,.a:focus-visible .b)"), false);
  assert.equal(scoped(":is(.a,.b) .pmx-web"), false);
  assert.equal(scoped(".pmx-web :is(.a,.b)"), true);
});

test("every rule of the card's copy of the app's stylesheet is scoped to the card", { skip: whyNot() || false }, async () => {
  const css = await built();
  const postcss = createRequire(join(web, "package.json"))("postcss");
  const loose = [];
  postcss.parse(css).walkRules((rule) => {
    for (let p = rule.parent; p; p = p.parent) if (p.type === "atrule" && /keyframes$/i.test(p.name)) return;
    for (const sel of rule.selectors) if (!scoped(sel)) loose.push(sel);
  });
  assert.deepEqual(loose.slice(0, 10), [], `${loose.length} rules would reach the coworker's own page`);
  // what the app declares on its root (`:root`, `html`, `body`) is declared on the card's element
  assert.match(css, /\.pmx-web\{[^}]*--t1:/, "the app's tokens, on the card's element");
  assert.doesNotMatch(css, /(?:^|[},])\s*(?::root|html|body)\b/, "nothing on the page's own root");
});

test("the utilities the app's components rely on are in it", { skip: whyNot() || false }, async () => {
  const css = await built();
  // the result table's head controls: hidden at rest, shown on the hovered head (`ResultsGrid.tsx`)
  assert.match(css, /\.pmx-web \.hidden\{display:none\}/);
  assert.match(css, /\.pmx-web \.group-hover\\\/head\\:inline-flex:is\(:where\(\.group\\\/head\):hover \*\)\{display:inline-flex\}/);
  // the app's dark variant answers to the card's theme, not to the page's `<html>`
  assert.match(css, /\.pmx-web:not\(\[data-theme=light\]\)/);
});

test("the card's sources reach the stylesheet only through the build", () => {
  // the card imports it as a module the build supplies (`build.sh`, `pramanyx-web-css`), never a file checked in beside it
  assert.ok(!readdirSync(join(here, "..", "src")).some((f) => f.endsWith(".css")), "no stylesheet of the card's own in src/");
});

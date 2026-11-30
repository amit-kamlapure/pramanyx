#!/usr/bin/env node
/**
 * The web app's own stylesheet, for the web app's own components drawn inside the coworker's answer card.
 *
 * The card draws an answer's table and chart with the app's components (`web/components/AugTable`, `ResultChartCard`, the
 * answer view), not copies of them (the owner, 2026-11-30: "why do we have to repeat things here.."). Those components
 * are styled by `web/app/globals.css` — Tailwind's utilities, Radix Themes, the app's tokens — which the coworker's page
 * does not load. This builds that same stylesheet, from the same file, with two differences only:
 *
 *   1. its utilities are the ones the card's web modules use (`@source`, from esbuild's metafile of the card bundle), not
 *      the whole app's;
 *   2. every rule is SCOPED under `.pmx-web` — the element the card keeps the app's components in (`src/web.js`) — so it
 *      cannot restyle the coworker's own page: what the app declares on `<html>`/`:root`/`body` is declared on that
 *      element, and every other selector only matches inside it. `test/web-css.test.mjs` holds the built file to that.
 *
 * The app's components read their tokens from that element too (`web/lib/hostRoot.ts`).
 *
 *   node coworker/webcss.mjs <metafile.json> <out.css>
 */
import { readFileSync, realpathSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const web = resolve(here, "..", "web");
const modules = process.env.PRAMANYX_WEB_MODULES || join(web, "node_modules");
const need = createRequire(join(modules, "noop.js"));
const postcss = need("postcss");
const tailwind = need("@tailwindcss/postcss");
const { transform } = need("lightningcss");

export const SCOPE = ".pmx-web";

/** The selectors that, in the app, sit ON the root (`<html>`): here they sit on the scope element itself. */
const ROOT = /^(?::root|html|:host|body)(?![\w-])/;
/** A selector whose first part can be the scope element itself as well as something inside it: the Radix Theme's own
 *  classes and attributes (the card's root is a `<Theme>`), the app's skin, and the chart tooltip (also a scope root). */
const ON_SCOPE = /^(?:(?::where\(|:is\()?\.(?:radix-themes|light|dark|light-theme|dark-theme)(?![\w\\-])|\[data-(?:theme|accent-color|gray-color|radius|scaling|is-root-theme|has-background|panel-background|edges|typeface|rows)[\]=]|#vg-tooltip-element(?![\w\\-]))/;
/** What the app draws for its own frame and nothing inside it: dropped, not scoped. */
const DROP = /^(?:#__next|body\s*>)/;

/** A selector's first compound (up to the first descendant/child/sibling combinator outside brackets), and the rest. */
function firstCompound(sel) {
  let depth = 0;
  for (let i = 0; i < sel.length; i++) {
    const c = sel[i];
    if (c === "(" || c === "[") depth++;
    else if (c === ")" || c === "]") depth--;
    else if (depth === 0 && (c === " " || c === ">" || c === "+" || c === "~")) return [sel.slice(0, i), sel.slice(i)];
  }
  return [sel, ""];
}

/** One selector, scoped: zero, one or two selectors. */
export function scopeSelector(raw) {
  const sel = raw.trim();
  if (!sel || DROP.test(sel)) return [];
  if (ROOT.test(sel)) return [sel.replace(ROOT, SCOPE)];
  if (ON_SCOPE.test(sel)) {
    const [first, rest] = firstCompound(sel);
    return [`${SCOPE}${first}${rest}`, `${SCOPE} ${sel}`];
  }
  return [`${SCOPE} ${sel}`];
}

const scope = () => ({
  postcssPlugin: "pramanyx-scope",
  Once(root) {
    root.walkRules((rule) => {
      for (let p = rule.parent; p; p = p.parent) {
        if (p.type === "atrule" && /keyframes$/i.test(p.name)) return;
        if (p.type === "rule") return;            // nested (`&:hover`): relative to its parent, which is scoped
      }
      const out = [...new Set(rule.selectors.flatMap(scopeSelector))];
      if (!out.length) rule.remove();
      else rule.selectors = out;
    });
  },
});
scope.postcss = true;

/** The app's stylesheet as the card wears it: globals.css, with its utilities drawn from `files` and its dark variant on
 *  the scope element, then the few rules the card adds as a host. */
export function inputFor(files) {
  let css = readFileSync(join(web, "app", "globals.css"), "utf8");
  // utilities from the card's web modules only — auto-detection would scan wherever this runs
  css = css.replace('@import "tailwindcss";', '@import "tailwindcss" source(none);');
  // the stylesheet's own imports, from where it lives
  css = css.replace(/@import "\.\.\/([^"]+)"/g, (_m, p) => `@import "${join(web, p)}"`);
  // `dark:` in the app is "under a dark <html>, or one not yet stamped"; here, under a dark scope element
  css = css.replace(/@custom-variant dark \([^;]*\);/,
    `@custom-variant dark (&:is(${SCOPE}:not([data-theme="light"]), ${SCOPE}:not([data-theme="light"]) *));`);
  const sources = files.map((f) => `@source "${f}";`).join("\n");
  // after the stylesheet's import block (an `@import` in a comment further down is not one)
  const block = /^(?:@layer[^\n]*\n)?(?:@import[^\n]*\n)+/.exec(css);
  if (!block) throw new Error("webcss: globals.css no longer opens with its @import block");
  const at = block[0].length;
  return `${css.slice(0, at)}${sources}\n${css.slice(at)}`;
}

/** What the card adds as a host, each because the app's root is a page and the card's is a block in someone else's. It
 *  is written already scoped and comes last, after the app's own rules:
 *  - the Theme at the card's root is a root theme (none above it), and Radix makes a root theme fill the screen
 *    (`min-height: 100vh`); here it is as tall as what it holds;
 *  - the app's `html, body` rule paints the page's ground and fills its height; here the conversation's ground shows
 *    through, as it does around every other part of the turn;
 *  - in the app `<html>` is the Theme (`.radix-themes`: size, leading and colour inherited, from nothing) and `<body>`
 *    sets the page's text — 14px at 1.5, in --t1. The card's root is both, so it sets them itself; inherited from the
 *    conversation around it, the answer was set in the shell's leading and ink;
 *  - the app's faces are self-hosted by its own build (`next/font`), which names them in `--font-inter` and the rest;
 *    the coworker's page loads none of them, so they are named as themselves — the face where the machine has it, else
 *    the stack's own fallback (a figure stays in a monospace face, as in the app). */
const HOST = `
${SCOPE}[data-is-root-theme="true"] { min-height: 0; }
${SCOPE} { background: transparent; height: auto;
  --font-inter: "Inter"; --font-jetbrains-mono: "JetBrains Mono"; --font-source-sans: "Source Sans 3"; }
${SCOPE}${SCOPE} { font-size: 14px; line-height: 1.5; color: var(--t1); }
`;

/** The web modules a bundle drew from: the files `@source` reads for the utilities they use. */
export function webFilesOf(metafile) {
  const meta = JSON.parse(readFileSync(metafile, "utf8"));
  return Object.keys(meta.inputs)
    .map((p) => resolve(process.cwd(), p))
    .filter((p) => p.startsWith(web + "/") && !p.includes("/node_modules/") && /\.(tsx?|jsx?)$/.test(p));
}

export async function build(files) {
  const from = join(web, "app", "globals.css");
  const out = await postcss([tailwind({ base: web, optimize: false }), scope()]).process(inputFor(files), { from });
  // nesting lowered, as the app's own build lowers it: a browser a few years old reads the card as it reads the app
  const targets = { chrome: 100 * 65536, safari: 15 * 65536, firefox: 100 * 65536 };
  const { code } = transform({ filename: "web.css", code: Buffer.from(`${out.css}\n${HOST}`), minify: true, targets });
  return code.toString();
}

if (process.argv[1] && realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))) {
  const [metafile, outFile] = process.argv.slice(2);
  const files = webFilesOf(metafile);
  const css = await build(files);
  writeFileSync(outFile, css);
  console.log(`webcss: wrote ${outFile} (${css.length} bytes, utilities from ${files.length} web modules)`);
}

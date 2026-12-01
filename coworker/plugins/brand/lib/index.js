/**
 * The host half: what the coworker's page shows before any plugin has loaded — while it opens, and when it could not.
 *
 * The shell draws that screen itself, before a plugin's browser half can run: a card with "HARNESS", a spinner and
 * "Loading plugins…", and on a failure "Failed to load plugins" over the raw error (the user, 2026-11-18: "This should
 * be well designed with Pramanyx logo and subtler message.. also on the loading part if it takes time"). The shell lets
 * a host plugin add rows to the page's head (`webserver/index-inject`), and two do it here:
 *
 *   - a style, scoped to the shell's boot card (`[data-dsh-boot]`): Pramanyx's ground, greys, type and accent;
 *   - a small script that dresses the card as the shell builds it: the mark and the name in place of "HARNESS";
 *     "Opening your coworker…" in place of "Loading plugins…", a quieter line if it takes a while and one that says to
 *     reload if it takes too long; and on a failure, "The coworker couldn't open" with Reload, the raw error folded
 *     under Details for whoever fixes it.
 *
 * Matched by the part of the class name the shell writes by hand (`_wordmark_`, `_hint_`, `_failed_`…); if that
 * changes, the shell's own screen simply shows again. Nothing here runs once the page has opened.
 */
import { readFileSync } from "node:fs";

const MARK = `data:image/png;base64,${readFileSync(new URL("../assets/mark.png", import.meta.url)).toString("base64")}`;

/** What the card says, as the coworker opens or fails to. */
export const WORDS = {
  opening: "Opening your coworker…",
  slow: "Still opening. After a restart this takes a little longer.",
  stuck: "This is taking longer than it should. If it stays here, reload the page.",
  failed: "The coworker couldn't open",
  failedWhy: "Reload to try again. If it keeps happening, the details say what failed, for whoever fixes it.",
  reload: "Reload",
  details: "Details",
};
/** The shell's own name, which the page's tab never shows (`src/tab.js` reads it the same way). */
export const SHELL_NAME = "DeepSeek Harness";

/** When the quieter lines come, in milliseconds after the card appears. */
export const SLOW_AFTER = 6000;
export const STUCK_AFTER = 20000;

/** The card in the app's look: its dark ground and greys (as `src/client.js` sets them), the accent, Source Sans 3. */
export const STYLE = `
[data-dsh-boot] {
  --dsw-alias-brand-primary: #2b7fa3;
  font-family: "Source Sans 3", -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
}
body[data-ds-dark-theme] [data-dsh-boot] {
  --dsw-alias-bg-base: #111113;
  --dsw-alias-label-primary: #edeef0;
  --dsw-alias-label-secondary: #b0b4ba;
  --dsw-alias-label-tertiary: #8b9099;
  --dsw-alias-border-l2: rgb(255 255 255 / 10%);
  --dsw-alias-brand-primary: #46a0c4;
}
[data-dsh-boot] [class*="_card_"] { gap: 18px; }
[data-dsh-boot] [data-pramanyx-name] {
  display: flex; flex-direction: column; align-items: center; gap: 10px;
  letter-spacing: 0; font-size: 15px; line-height: 20px; font-weight: 600;
}
[data-dsh-boot] [data-pramanyx-mark] {
  display: inline-block; width: 40px; height: 34px; background: currentColor;
  -webkit-mask: url("${MARK}") center / contain no-repeat; mask: url("${MARK}") center / contain no-repeat;
}
[data-dsh-boot] [class*="_hint_"] { font-size: 13px; line-height: 19px; text-align: center; max-width: 320px; }
[data-dsh-boot] [data-pramanyx-later] {
  display: block; margin-top: 4px; font-size: 12px; color: var(--dsw-alias-label-tertiary, #8b9099);
}
[data-dsh-boot] [class*="_failed_"] { max-width: 380px; align-items: center; text-align: center; gap: 10px; }
[data-dsh-boot] [class*="_failedTitle_"] { font-size: 15px; }
[data-dsh-boot] [data-pramanyx-why] { font-size: 13px; line-height: 19px; color: var(--dsw-alias-label-secondary, #b0b4ba); }
[data-dsh-boot] [data-pramanyx-doors] { display: flex; gap: 8px; justify-content: center; margin-top: 4px; }
[data-dsh-boot] [data-pramanyx-doors] button {
  font: inherit; font-size: 13px; height: 30px; padding: 0 12px; border-radius: 6px; cursor: pointer;
  background: transparent; color: var(--dsw-alias-label-primary, #edeef0);
  border: 1px solid var(--dsw-alias-border-l2, rgb(255 255 255 / 10%));
}
[data-dsh-boot] [data-pramanyx-doors] button[data-primary] {
  border-color: var(--dsw-alias-brand-primary, #46a0c4); color: var(--dsw-alias-brand-primary, #46a0c4);
}
[data-dsh-boot] [data-pramanyx-details] {
  display: none; width: 100%; box-sizing: border-box; text-align: left; margin-top: 6px; padding: 8px 10px;
  border: 1px solid var(--dsw-alias-border-l2, rgb(255 255 255 / 10%)); border-radius: 6px;
}
[data-dsh-boot] [data-pramanyx-details][data-open] { display: block; }
[data-dsh-boot] [data-pramanyx-details] [class*="_failedItem_"] { font-size: 11.5px; }
`;

/** The script that dresses the card. Classic, and run before the shell's own module, so it sees the card appear. */
export const SCRIPT = `(function () {
  var W = ${JSON.stringify(WORDS)};
  var slowAfter = ${SLOW_AFTER}, stuckAfter = ${STUCK_AFTER};
  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (text) e.textContent = text;
    return e;
  }
  function dress(boot) {
    var name = boot.querySelector('[class*="_wordmark_"]');
    if (name && !name.hasAttribute("data-pramanyx-name")) {
      name.setAttribute("data-pramanyx-name", "");
      name.textContent = "";
      name.append(el("span", { "data-pramanyx-mark": "", role: "img", "aria-label": "Pramanyx" }), el("span", {}, "Pramanyx"));
    }
    var hint = boot.querySelector('[class*="_hint_"]');
    if (hint && !hint.hasAttribute("data-pramanyx-hint")) {
      hint.setAttribute("data-pramanyx-hint", "");
      hint.setAttribute("role", "status");
      hint.textContent = W.opening;
      var later = el("span", { "data-pramanyx-later": "" });
      setTimeout(function () { if (hint.isConnected) { later.textContent = W.slow; hint.append(later); } }, slowAfter);
      setTimeout(function () { if (hint.isConnected) later.textContent = W.stuck; }, stuckAfter);
    }
    var failed = boot.querySelector('[class*="_failed_"]');
    if (failed && !failed.hasAttribute("data-pramanyx-failed")) {
      failed.setAttribute("data-pramanyx-failed", "");
      failed.setAttribute("role", "alert");
      var title = failed.querySelector('[class*="_failedTitle_"]');
      if (title) title.textContent = W.failed;
      var details = el("div", { "data-pramanyx-details": "", id: "pramanyx-boot-details" });
      [].slice.call(failed.querySelectorAll('[class*="_failedItem_"]')).forEach(function (item) { details.append(item); });
      var reload = el("button", { type: "button", "data-primary": "" }, W.reload);
      reload.addEventListener("click", function () { location.reload(); });
      var more = el("button", { type: "button", "aria-expanded": "false", "aria-controls": "pramanyx-boot-details" }, W.details);
      more.addEventListener("click", function () {
        var open = !details.hasAttribute("data-open");
        if (open) details.setAttribute("data-open", ""); else details.removeAttribute("data-open");
        more.setAttribute("aria-expanded", String(open));
      });
      var doors = el("div", { "data-pramanyx-doors": "" });
      doors.append(reload, more);
      failed.append(el("div", { "data-pramanyx-why": "" }, W.failedWhy), doors, details);
    }
  }
  // The tab's name, from the first moment (the user, 2026-11-30: "when refreshed, flashes the DeepSeek harness as the
  // name in the chrome tab for a split second and then Coworker label appears"): the shell's page is titled with its own
  // name and the browser half renames it only once it has loaded. This runs as the head is read, and again before any
  // repaint whenever the shell writes its name: "DeepSeek Harness" alone reads "Coworker", "<conversation> — DeepSeek
  // Harness" reads "<conversation>", as the browser half writes it (\`src/tab.js\`).
  var SHELL = ${JSON.stringify(SHELL_NAME)}, TAIL = " — " + SHELL;
  function nameTab() {
    var t = document.title || "";
    if (t === SHELL || t === "") document.title = "Coworker";
    else if (t.slice(-TAIL.length) === TAIL) document.title = t.slice(0, -TAIL.length).trim() || "Coworker";
  }
  nameTab();
  new MutationObserver(nameTab).observe(document.head || document.documentElement,
                                        { childList: true, subtree: true, characterData: true });
  var seen = false;
  var watch = new MutationObserver(function () {
    var boot = document.querySelector("[data-dsh-boot]");
    if (boot) { seen = true; dress(boot); }
    else if (seen) watch.disconnect();          // the page has opened: nothing more to dress
  });
  watch.observe(document.documentElement, { childList: true, subtree: true });
  window.pramanyxBootDress = dress;             // what a check of this screen calls on a card it builds
})();`;

/** Where the app's faces are served from, and their files (`coworker/fonts.mjs` copies them at build). */
export const FONTS = "/pramanyx-fonts";
export const FONT_FILES = { "inter.woff2": "Inter", "source-sans-3.woff2": "Source Sans 3", "jetbrains-mono.woff2": "JetBrains Mono" };

/** The app's three faces, declared for the whole page — the shell's own text and the answer card's — under the names the
 *  app's tokens read (`--font-inter`, `--font-source-sans`, `--font-jetbrains-mono`), each a variable font as the app
 *  serves it (2026-11-30: the page had none of them and every line fell back to the system face). */
export const FACES = `
@font-face { font-family: "Inter"; font-style: normal; font-weight: 100 900; font-display: swap; src: url("${FONTS}/inter.woff2") format("woff2"); }
@font-face { font-family: "Source Sans 3"; font-style: normal; font-weight: 200 900; font-display: swap; src: url("${FONTS}/source-sans-3.woff2") format("woff2"); }
@font-face { font-family: "JetBrains Mono"; font-style: normal; font-weight: 100 800; font-display: swap; src: url("${FONTS}/jetbrains-mono.woff2") format("woff2"); }
:root { --font-inter: "Inter"; --font-source-sans: "Source Sans 3"; --font-jetbrains-mono: "JetBrains Mono"; }
`;

/** The rows the page's head takes, before the shell's own scripts. */
export function bootRows() {
  return [{ kind: "style", text: FACES }, { kind: "style", text: STYLE }, { kind: "script", placement: "head", text: SCRIPT }];
}

async function serveFont(req, res) {
  if (req.method !== "GET" && req.method !== "HEAD") { res.writeHead(405); return res.end(); }
  const name = new URL(req.url || "/", "http://x").pathname.slice(FONTS.length + 1);
  if (!Object.prototype.hasOwnProperty.call(FONT_FILES, name)) { res.writeHead(404); return res.end(); }
  try {
    const { readFile } = await import("node:fs/promises");
    const body = await readFile(new URL(`../fonts/${name}`, import.meta.url));
    res.writeHead(200, { "content-type": "font/woff2", "cache-control": "public, max-age=86400" });
    return res.end(req.method === "HEAD" ? undefined : body);
  } catch {
    res.writeHead(404);                     // not copied (the app was not built): the system face stands
    return res.end();
  }
}

export const inject = ["webServer"];

export function apply(ctx) {
  ctx.on("webserver/index-inject", (table) => { table.push(...bootRows()); });
  ctx.effect(() => ctx.webServer.register({ kind: "prefix", path: FONTS, handler: serveFont }), `pramanyx-brand: ${FONTS}`);
}

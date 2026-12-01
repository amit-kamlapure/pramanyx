/**
 * The answer card, drawn in a plain page as the coworker's shell draws it: the built bundle (`lib/client.js`, from
 * `coworker/build.sh`) loaded through a module loader like the shell's, its views registered, and one `ask` result
 * drawn — so the card can be looked at, hovered and compared with the app without the shell running.
 *
 *   sh coworker/build.sh && sh coworker/plugins/answer-card/harness/build.sh
 *   python3 -m http.server 3125 -d coworker/plugins/answer-card   →   http://127.0.0.1:3125/harness/
 *
 * `?theme=light` draws it on the shell's light theme; the fixture is `?result=<file>` (theLook's revenue by category).
 */
import * as React from "react";
import * as ReactDOM from "react-dom";
import * as ReactDOMClient from "react-dom/client";
import * as jsx from "react/jsx-runtime";

const modules = { react: React, "react-dom": ReactDOM, "react/jsx-runtime": jsx };
const params = new URLSearchParams(location.search);
if (params.get("theme") !== "light") document.body.setAttribute("data-ds-dark-theme", "");

function load(src) {
  return new Promise((done, failed) => {
    const s = document.createElement("script");
    s.src = src; s.onload = done; s.onerror = failed;
    document.head.appendChild(s);
  });
}

let card = null;
window.__ModuleLoader__ = { load: ({ factory }) => { card = factory((name) => modules[name] ?? {}); } };
await load("../lib/client.js");
const views = new Map();
card.apply({ slots: { inject: (_n, make) => make(), register: (spec, View) => { if (spec.key) views.set(spec.key, View); return () => {}; } },
             inject: () => {} });
const result = await fetch(params.get("result") || "./thelook-revenue-by-category.json").then((r) => r.json());
const tool = "mcp__pramanyx__ask";
ReactDOMClient.createRoot(document.getElementById("row")).render(React.createElement(views.get(tool), {
  phase: "result", toolName: tool, callId: "c1",
  block: { kind: "tool-call", name: tool, args: { question: result.question || "" }, text: JSON.stringify(result, null, 2) },
}));

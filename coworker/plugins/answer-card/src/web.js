/**
 * THE APP'S OWN COMPONENTS, IN THE CARD (the owner, 2026-11-30: "The platform table highlights when user hovers mouse
 * over.. does not happen in Coworker.. I had asked to make everything equal in terms of UI/UX.. Also, the chart box edge
 * curvature is different.. why do we have to repeat things here..").
 *
 * The card drew an answer's table and chart with hand-made copies of the app's, and every detail drifted: no row hover,
 * no sort or ▾ menu on a head, its own box with its own corners and its own labels. Here the card draws them with the
 * app's components themselves — the result table (`web/components/AugTable` `SqlResultTable`) and the answer's figure
 * (`web/components/answer/ResultFigure`: its caption, its source line and `ResultChartCard`) — so they cannot drift again.
 *
 * Those components are styled by the app's stylesheet, which the coworker's page does not load. The card brings it
 * (`coworker/webcss.mjs`, built from `web/app/globals.css`), scoped under `.pmx-web` so it cannot restyle the page around
 * it, and keeps the components inside an element of that class: a Radix Theme, as the app's own root is, wearing the
 * coworker's light or dark as it turns. One more such element, at the end of `<body>`, is where the components read their
 * tokens and mount their menus (`web/lib/hostRoot.ts`); the chart's tooltip is one too.
 */
import { Fragment, createElement as h, useEffect, useSyncExternalStore } from "react";
import { Theme } from "@radix-ui/themes";
import { setHostRoot } from "@/lib/hostRoot";
import { cleanLook, getLook, LOOK_KEYS, setLook, useLook } from "@/lib/look";
import { registerCurrencyLoader, setCurrentDataset, setDataCurrency } from "@/lib/orgSettings";
import { useOrgSettings } from "@/lib/useOrgSettings";
import { LOOK_ATTRIBUTE } from "@/lib/themeBoot";
import { SqlResultTable } from "@/components/AugTable";
import { AnswerView } from "@/components/answer/AnswerView";
import { ResultFigure } from "@/components/answer/ResultFigure";
import { setAnswerMapHost } from "@/components/charts/geo/AnswerMap";
import { HOST as MAP_HOST } from "./map";
import WEB_CSS from "pramanyx-web-css";

// what the card draws an answer's own parts with, around the app's answer view: the app's, never a look-alike
export { readEnvelope } from "@/lib/answerEnvelope";
// the app's own button, for the marks of what an answer stood on — drawn as the app's "Sources" row draws them
export { Button as WebButton } from "@/components/ui/button";
export { CautionLine } from "@/components/chat/AnswerLead";
export { BriefBullets, BriefProse, BriefSection } from "@/components/brief/Brief";

export const SCOPE = "pmx-web";

/** The coworker's light or dark: its shell marks dark on `<body>`. */
const modeNow = () => (typeof document !== "undefined" && document.body?.hasAttribute("data-ds-dark-theme") ? "dark" : "light");

let mode = "light";
const heard = new Set();
let started = false;

/** What a Radix Theme root writes on its element, and the look's own attributes — written on the elements that are not
 *  drawn by React: the host at the end of `<body>`, and the chart's tooltip. */
function stamp(el, look) {
  el.className = [...new Set([...el.className.split(/\s+/).filter((c) => c && c !== "light" && c !== "dark"), SCOPE, "radix-themes", mode])].join(" ");
  el.setAttribute("data-theme", mode);
  el.setAttribute("data-has-background", "false");
  el.setAttribute("data-panel-background", "solid");
  for (const [k, attr] of Object.entries(LOOK_ATTRIBUTE)) el.setAttribute(attr, String(look[k]));
  el.style.colorScheme = mode;
}

/** The look the app's components are drawn in: this browser's, as the app reads it (`web/lib/look.ts`). */
let lookNow = null;

/** Once per page: the stylesheet, the host the components read their tokens from and mount their menus in, the
 *  tooltip, and a watch on the coworker's theme that turns all of them (and every card) light or dark. */
function start(look) {
  lookNow = look;
  if (started || typeof document === "undefined") return;
  started = true;
  mode = modeNow();
  if (!document.querySelector("style[data-pramanyx-web]")) {
    const style = document.createElement("style");
    style.setAttribute("data-pramanyx-web", "");
    style.textContent = WEB_CSS;
    // first in <head>: where the card's own parts sit among the app's (its foot, its marks), the card's own rules,
    // which come later, settle a tie of equal weight
    document.head.prepend(style);
  }
  const host = document.createElement("div");
  host.setAttribute("data-pramanyx-web-host", "");
  document.body.appendChild(host);
  // vega-tooltip reuses the element of its id when one is there: made here, it wears the app's tokens as the app's does
  let tip = document.getElementById("vg-tooltip-element");
  if (!tip) {
    tip = document.createElement("div");
    tip.id = "vg-tooltip-element";
    tip.className = "vg-tooltip";
    document.body.appendChild(tip);
  }
  const turn = () => { stamp(host, lookNow); stamp(tip, lookNow); };
  turn();
  setHostRoot(host);
  // a map is the app's map, its library, base map and shapes served by this card's own server (`lib/index.js`)
  setAnswerMapHost(MAP_HOST);
  // The person's look, as the app keeps it for them (`/me/preferences`: its typeface, scaling, corners, rows…): the card is
  // drawn in it, so an answer reads the same size and face here as in the app (the user, 2026-11-30: "can we finally have
  // a common font size across the platform and coworker?"). Unread, the app's default look stands.
  fetch("/pramanyx/me/preferences", { headers: { accept: "application/json" } })
    .then((r) => (r.ok ? r.json() : null))
    .then((got) => {
      const prefs = got && typeof got.preferences === "object" ? got.preferences : null;
      if (!prefs) return;
      const theirs = Object.fromEntries(LOOK_KEYS.filter((k) => prefs[k] != null).map((k) => [k, prefs[k]]));
      if (Object.keys(theirs).length) setLook(cleanLook({ ...getLook(), ...theirs }, getLook()));
    })
    .catch(() => {});
  // an amount is written in its dataset's confirmed currency, as the app writes it (`web/lib/orgSettings.ts`): read through
  // the coworker's relay, as the app's page reads it from the API; unread, amounts are plain — never a default "$"
  registerCurrencyLoader((connection, schema) => {
    const q = new URLSearchParams({ connection_id: connection, ...(schema ? { schema_name: schema } : {}) });
    fetch(`/pramanyx/business-profile/currency?${q}`, { headers: { accept: "application/json" } })
      .then((r) => (r.ok ? r.json() : null)).then((c) => { if (c && c.connection_id) setDataCurrency(c); }).catch(() => {});
  });
  // turned at once, inside the shell's own change: the charts redraw a tick later (`themeWatch`), from these
  new MutationObserver(() => {
    const now = modeNow();
    if (now === mode) return;
    mode = now;
    turn();
    for (const f of heard) f();
  }).observe(document.body, { attributes: true, attributeFilter: ["data-ds-dark-theme"] });
}

const subscribe = (f) => { heard.add(f); return () => heard.delete(f); };
const useMode = () => useSyncExternalStore(subscribe, () => mode, () => "light");

/** The app's components, drawn here as in the app: under a Theme like the app's root, in the coworker's light or dark.
 *  `connection` is the answer's: its dataset is the one in view, whose currency its amounts are written in. */
export function Web({ children, style = undefined, connection = "" }) {
  const look = useLook();
  start(look);
  const now = useMode();
  // the app's prose writes an amount in its dataset's currency as it draws (`localizeCurrency`), and the app's page draws
  // again when that currency is read; so does this, once, when it lands
  const settings = useOrgSettings();
  useEffect(() => { if (connection) setCurrentDataset(String(connection), ""); }, [connection]);
  const attrs = Object.fromEntries(Object.entries(LOOK_ATTRIBUTE).filter(([k]) => !["accent", "grey", "radius", "scaling"].includes(k))
    .map(([k, attr]) => [attr, look[k]]));
  return h(Theme, {
    appearance: now, accentColor: look.accent, grayColor: look.grey, radius: look.radius, scaling: look.scaling,
    panelBackground: "solid", hasBackground: false, className: SCOPE, "data-theme": now, "data-pramanyx-web": "",
    style: { colorScheme: now, minWidth: 0, ...style }, ...attrs,
  }, h(Fragment, { key: settings }, children));
}

/** An answer's rows as the app's result table: sort and ▾ on the hovered head, the hovered row lit, Σ Totals, Copy and
 *  CSV — the table every surface of the app draws a result with. */
export function WebTable({ columns, rows, units = null, name = "pramanyx-answer", maxHeight = 320, connection = "" }) {
  return h(Web, { connection }, h(SqlResultTable, { columns, rows, columnUnits: units, name, maxHeight }));
}

/**
 * An answer's one result as the app draws it (`ResultFigure`): its caption and source line, then its chart — or its
 * table, when the rows want one — with the chart's own hover pencil. `onEdit` opens the app's chart editor beside the
 * conversation (an answer never stored has no editor: null); `settings` is the chart as a person set it up there.
 */
export function WebFigure({ question = "", columns, rows, sql = null, chartType = null, chartConfig = null, shape = undefined,
  onShowSource = undefined, onEdit = null, settings = null, connection = "" }) {
  return h(Web, { connection }, h(ResultFigure, {
    question, columns, rows, sql, chartType, chartConfig, shape, onShowSource,
    chartEdit: onEdit, chartSettings: settings,
    // the editor keeps a choice by answer: a new one is drawn afresh
    key: settings ? JSON.stringify(settings) : "as-answered",
  }));
}

/**
 * A whole answer as the app draws it (`web/components/answer/AnswerView`, the plan of record's one answer view): the
 * headline, the body, the figures, the parts, the exhibits or the one grid, the caveats, how it was answered, the
 * follow-ups and the foot, in that order. What only the coworker has — the marks that open what an answer stood on, its
 * doors beside the conversation, its foot — the card hands in by its place in that order, as the app's chat does.
 */
export function WebAnswer({ connection = "", ...props }) {
  return h(Web, { connection }, h(AnswerView, { layout: "compact", ...props }));
}

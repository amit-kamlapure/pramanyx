/**
 * app-table-entry.tsx — the platform's own result table, in a custom app's frame (Arc CA, 2026-12-02 — the user, of a
 * model-written page's table: "Isnt this table different than the table we have in the Viz lists?"; "Yes, platform table").
 *
 * A page draws a table with `Pramanyx.table(el, query, …)`, and a part set up as a table in Edit is drawn so too: by the
 * app's own `SqlResultTable` (`web/components/AugTable.tsx`) — its sort and ▾ on a hovered head, the hovered row lit,
 * Σ Totals, Copy and CSV — under a Radix Theme as the app's root is, styled by the app's own stylesheet, built for exactly
 * the modules bundled here and scoped under `.pmx-web` by the coworker's builder (`coworker/webcss.mjs`), the recipe the
 * coworker's answer card draws the same table with. Nothing here is a copy of the table.
 *
 * Bundled by `npm run build:app-table` into `pramanyx/apps/table.bundle.js`; a host gives it to a frame only when the
 * page draws a table that way (`apps/sdk.py` `framed`), so a page without one does not carry it.
 */
import { createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";
import { Theme } from "@radix-ui/themes";

import { SqlResultTable } from "@/components/AugTable";
import { setHostRoot } from "@/lib/hostRoot";
import { cleanLook, getLook, setLook, useLook, type Look } from "@/lib/look";
import { LOOK_ATTRIBUTE } from "@/lib/themeBoot";
import WEB_CSS from "pramanyx-web-css";
import type { TableSignal } from "@/lib/tableSignals";

const SCOPE = "pmx-web";
let mode: "light" | "dark" = "dark";
let started = false;
let host: HTMLElement | null = null;
const roots = new Map<HTMLElement, { root: Root; props: TableProps }>();

interface TableProps {
  columns: string[]; rows: unknown[][]; name?: string; maxHeight?: number; units?: Record<string, string> | null;
  /** The table's signals (`lib/tableSignals.ts`), as every table of the platform draws them. */
  signals?: TableSignal[] | null;
}

/** What a Radix Theme root writes on its element — written on the host the table's menus mount in. */
function stamp(el: HTMLElement, look: Look) {
  el.className = [...new Set([...el.className.split(/\s+/).filter(c => c && c !== "light" && c !== "dark"), SCOPE, "radix-themes", mode])].join(" ");
  el.setAttribute("data-theme", mode);
  el.setAttribute("data-has-background", "false");
  el.setAttribute("data-panel-background", "solid");
  for (const [k, attr] of Object.entries(LOOK_ATTRIBUTE)) el.setAttribute(attr, String(look[k as keyof Look]));
  el.style.colorScheme = mode;
}

/** Once per frame: the stylesheet, and the host the table reads its tokens from and opens its menus in. */
function start() {
  if (started) return;
  started = true;
  const style = document.createElement("style");
  style.setAttribute("data-pramanyx-web", "");
  style.textContent = WEB_CSS;
  document.head.prepend(style);
  host = document.createElement("div");
  host.setAttribute("data-pramanyx-web-host", "");
  document.body.appendChild(host);
  stamp(host, getLook());
  setHostRoot(host);
}

function Table(props: TableProps) {
  const look = useLook();
  const attrs = Object.fromEntries(Object.entries(LOOK_ATTRIBUTE).filter(([k]) => !["accent", "grey", "radius", "scaling"].includes(k))
    .map(([k, attr]) => [attr, look[k as keyof Look]]));
  return h(Theme, {
    appearance: mode, accentColor: look.accent, grayColor: look.grey, radius: look.radius, scaling: look.scaling,
    panelBackground: "solid", hasBackground: false, className: SCOPE, "data-theme": mode,
    style: { colorScheme: mode, minWidth: 0 }, ...attrs,
  } as never, h(SqlResultTable, { columns: props.columns, rows: props.rows as never, name: props.name ?? "table",
    maxHeight: props.maxHeight ?? 420, columnUnits: props.units ?? null, signals: props.signals ?? null }));
}

function draw(el: HTMLElement, props: TableProps) {
  start();
  const had = roots.get(el);
  const root = had?.root ?? createRoot(el);
  roots.set(el, { root, props });
  root.render(h(Table, props));
}

(globalThis as unknown as { PramanyxTable: unknown }).PramanyxTable = {
  /** Draw (or draw again) the platform's table of these rows in `el`. */
  draw,
  /** Take a table away, when its part is drawn another way again. */
  drop(el: HTMLElement) { roots.get(el)?.root.unmount(); roots.delete(el); },
  /** The app's light or dark, and the person's look — sent by the host with the house. */
  wear(next: { mode?: string; look?: Partial<Look> | null }) {
    if (next.look) setLook(cleanLook({ ...getLook(), ...next.look }, getLook()));
    if (next.mode === "light" || next.mode === "dark") mode = next.mode;
    if (host) stamp(host, getLook());
    for (const [el, { props }] of roots) draw(el, props);
  },
};

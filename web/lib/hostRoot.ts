/**
 * Where the app's components read their design tokens and theme, and where they mount what floats over the page.
 *
 * In the app that is the page itself: `<html>` carries every token and `data-theme` (`app/theme-root.tsx`), and a menu
 * is portalled into `<body>`. A page that draws the app's OWN components inside itself — the coworker's answer card
 * (`coworker/plugins/answer-card/src/web.js`, the owner, 2026-11-30: one product, never a copy of one) — keeps them under
 * an element of its own, with the tokens scoped to it, and names that element here. The same components then read the
 * same tokens there: the table's colours (`tokenColor`), the chart's (`charts/vega/config`), the skin they re-read on
 * (`useThemeStamp`), and the menu a column's ▾ opens (`query/ColumnFilterMenu`).
 *
 * No React: the colour reader is bundled for the headless chart export, which has no document at all.
 */
let named: HTMLElement | null = null;

/** The page-wide mark a host sets, before any of the app's modules load, to say the page is not the app. */
export const HOSTED_MARK = "__pramanyxHostedElsewhere";

/** Whether the app's modules are loaded inside another page (the coworker's), not the app. Then what the app does to the
 *  whole page — the 402 and 428 interceptors `lib/api.ts` puts on `window.fetch` for its own modals — is not done: the
 *  page's fetches are its own, and the app's modals are not there to open. */
export function hostedElsewhere(): boolean {
  return typeof window !== "undefined" && (window as unknown as Record<string, unknown>)[HOSTED_MARK] === true;
}

/** Name the element the app's components are hosted under; null gives the page back to them. */
export function setHostRoot(el: HTMLElement | null): void {
  named = el;
}

/** The element whose tokens and `data-theme` the components read: `<html>`, unless a host named its own. */
export function themeRoot(): HTMLElement | null {
  if (named) return named;
  return typeof document === "undefined" ? null : document.documentElement;
}

/** Where a menu or a measuring probe is mounted: `<body>`, unless a host named its own. */
export function portalRoot(): HTMLElement | null {
  if (named) return named;
  return typeof document === "undefined" ? null : document.body;
}

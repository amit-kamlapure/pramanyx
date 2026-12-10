/**
 * Whether Home shows the first-run welcome ("Connect your data · Load the demo · Ask now").
 *
 * Only once the recent list has ANSWERED and holds nothing. Before it answers the list is `null` — not read yet — and an
 * install with fifty runs drew the welcome for three seconds on every cold load while it waited (the 2026-12-08 audit,
 * `web/app/page.tsx`), which reads as "this install is empty".
 */
export function homeFirstRun(recent: readonly unknown[] | null): boolean {
  return recent !== null && recent.length === 0;
}

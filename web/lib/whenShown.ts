/**
 * Work for a tab a person can see (R8, 2026-12-08).
 *
 * `whenShown(fn)` gives a `due()` to call wherever the work used to run — on an interval, on an event. While the
 * document is visible `due()` runs `fn` at once; while it is hidden it only notes that `fn` fell due, and `fn` runs
 * once when the tab is shown again. Ten background tabs then cost nothing, and a tab brought back is current, not
 * stale. `stop()` forgets it. Outside a browser (no `document`) everything counts as visible.
 *
 * `useVisiblePoll` (`lib/useVisiblePoll.ts`) is the hook for a layer's own interval; this is for work that also falls
 * due on an event (the rail's counts ride the kernel stream as well as a minute's interval).
 */
export function tabHidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}

export function whenShown(fn: () => void): { due: () => void; stop: () => void } {
  let owed = false;
  const onChange = () => {
    if (!tabHidden() && owed) {
      owed = false;
      fn();
    }
  };
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", onChange);
  return {
    due: () => {
      if (tabHidden()) owed = true;
      else fn();
    },
    stop: () => {
      owed = false;
      if (typeof document !== "undefined") document.removeEventListener("visibilitychange", onChange);
    },
  };
}

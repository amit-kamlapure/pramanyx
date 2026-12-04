import type { KeyboardEvent, SyntheticEvent } from "react";

/** What a sometimes-clickable element passes when it is not clickable now: nothing is added. */
type Falsy = undefined | null | false | "" | 0;

/** A thing a pointer can click is a thing a keyboard can reach and press.
 *
 * `pressKeys` makes an element that keeps its own role (a table row, a column head) focusable, and Enter or
 * Space on it does what a click does. `pressable` is for an element with no role of its own (a row of a list
 * drawn in divs, a tile, a drop zone): it is also announced as a button. Keys that land on a control INSIDE
 * the element (a button in the row, a field) are that control's, never the element's. */
export function pressKeys<E extends HTMLElement = HTMLElement>(act: ((e: SyntheticEvent<E>) => void) | Falsy) {
  if (!act) return {};
  return {
    tabIndex: 0,
    onKeyDown: (e: KeyboardEvent<E>) => {
      if (e.target !== e.currentTarget) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); act(e); }
    },
  };
}

export function pressable<E extends HTMLElement = HTMLElement>(act: ((e: SyntheticEvent<E>) => void) | Falsy) {
  if (!act) return {};
  return { role: "button" as const, onClick: act, ...pressKeys<E>(act) };
}

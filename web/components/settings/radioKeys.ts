import type { KeyboardEvent } from "react";

/** Keep one tab stop per radio group and move selection with the keyboard. */
export function radioKeys(event: KeyboardEvent<HTMLElement>) {
  if (event.altKey || event.metaKey || event.ctrlKey) return;
  const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="radio"]:not(:disabled)'));
  const index = buttons.indexOf(event.target as HTMLButtonElement);
  if (index < 0) return;
  const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1
    : event.key === "ArrowRight" || event.key === "ArrowDown" ? (index + 1) % buttons.length
    : event.key === "ArrowLeft" || event.key === "ArrowUp" ? (index + buttons.length - 1) % buttons.length
    : -1;
  if (next === -1) return;
  event.preventDefault();
  buttons[next].focus();
  if (buttons[next].getAttribute("aria-checked") !== "true") buttons[next].click();
}

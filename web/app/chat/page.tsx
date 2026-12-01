"use client";

/**
 * `/chat` is the Ask page (2026-11-30). It was a second, older conversation — the classic look, a Quick/Agent picker,
 * a saved-agent picker and a column capped at 920 px — beside the one conversation the Ask panel, the Ask page and a
 * Data Canvas share (the user: the canvas, the coworker and the Ask "must have the same look, feel, logic and brain").
 * What it alone had moved, nothing vanished: its threads are the Ask page's list, its connection is the app's, and the
 * model chip is in the status strip at the foot of every page. A link here, or an organisation that lands on the
 * conversation (`chat_first_home`), opens the Ask page.
 */
import { useEffect } from "react";

export default function ChatPage() {
  useEffect(() => {
    const session = new URLSearchParams(window.location.search).get("session");
    window.location.replace(session ? `/?chat=${encodeURIComponent(session)}` : "/?tab=chat");
  }, []);
  return null;
}

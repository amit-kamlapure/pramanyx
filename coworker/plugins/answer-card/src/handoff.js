/**
 * OPEN IN PRAMANYX (audit R10, 2026-12-09). The coworker and the app keep one record: a coworker turn's answers are filed
 * in the platform as the conversation `coworker:<the shell's session id>` (`pramanyx/db/history.py`), and the app opens
 * a conversation by its id (`/?tab=chat&chat=`). So every answer here carries the way to the same conversation in the
 * app, where it can be shared, pinned, scheduled or asked on. The shell marks the conversation an answer is drawn in
 * (`data-conversation-session`); that mark is the only thing read.
 *
 * Pure, so a test reads it.
 */
const SESSION = /^[A-Za-z0-9_-]{1,80}$/;
const CONNECTION = /^[A-Za-z0-9_-]{1,64}$/;

/** The app's address of this coworker conversation, or "" when the conversation is not known. */
export function appConversation(origin, session, connection = "") {
  if (!SESSION.test(String(session || ""))) return "";
  const conn = CONNECTION.test(String(connection || "")) ? `&conn=${encodeURIComponent(connection)}` : "";
  return `${origin}/?tab=chat&chat=${encodeURIComponent(`coworker:${session}`)}${conn}`;
}

/** The conversation a node of the page is drawn in, as the shell marks it. */
export function sessionOf(node) {
  return node?.closest?.("[data-conversation-session]")?.getAttribute("data-conversation-session") || "";
}

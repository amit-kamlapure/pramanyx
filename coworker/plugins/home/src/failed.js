// A TURN THAT FAILED IS SAID IN A SENTENCE, WITH A WAY TO ASK AGAIN (the 2026-12-08 audit, R4).
//
// Seen that day, twice: with the organisation's model out of its allowance the coworker's turn ended in red with
// `429: {"message":"Your ChatGPT plan's usage limit is reached (subscription_sharing_usage_limit_exceeded). See
// https://…; calls go to the fallback until it resets.","type":"chatgpt_plan",…}` — the provider's reply as it came,
// JSON on a person's screen, over a turn no fallback had answered, and nothing to press.
//
// The shell draws a failed turn itself: a status code, then whatever body the model's provider sent. Pramanyx's model
// door now answers such a failure in a sentence (`pramanyx/routers/model_door.py`), but the shell still shows the
// sentence wrapped in its JSON. This reads the row the shell drew and says the sentence alone, with "Ask again" — the
// person's last message put back in the box for them to send. The reading is pure so the tests hold it; what could
// not be read is left exactly as the shell drew it.

/** A status the shell puts in front of a provider's reply. */
const LED = /^\s*(?:HTTP\s*)?(\d{3})\b[\s:—-]*/i;

/** What a status means when the reply itself says nothing a person can read. */
const BY_STATUS = {
  400: "The model could not continue this conversation. Start a new chat or check an approved metric.",
  401: "The model call was refused: the coworker's key for Pramanyx's model door is missing or old. Restart the coworker after the API.",
  403: "The organisation has not allowed the coworker to ask its models through Pramanyx. An admin can allow it in Settings.",
  429: "The organisation's model is out of its allowance or over its rate limit, and nothing answered. Ask again in a few minutes.",
  502: "The organisation's model provider did not answer. Ask again in a moment.",
  503: "The organisation's model provider is not available right now. Ask again in a moment.",
  504: "The organisation's model provider took too long to answer. Ask again in a moment.",
};

/**
 * What the shell's own code for a failure means HERE. For some codes the shell drops the reply and says a line of its
 * own — "API key is invalid" for any 401 or 403 — which is false of the coworker: it holds no provider's key, and
 * its model calls go to Pramanyx's model door, which refuses for one of two reasons a person can act on (seen on the
 * scratch install, 2026-12-09: the door switched off in Settings read as "API key is invalid").
 */
const BY_CODE = {
  TRANSPORT: "The reply was interrupted. Try again or check an approved metric from a new chat.",
  AUTH: "Pramanyx refused the coworker's model call. Either an admin has not allowed the coworker to ask the organisation's models (the app's Settings ▸ Organization ▸ What Pramanyx may do), or the coworker was started before the API and holds no key for it: restart the coworker.",
  QUOTA: BY_STATUS[429],
  ACCOUNT_QUOTA: BY_STATUS[429],
};

const sentence = (text) => {
  const said = String(text ?? "").replace(/\s+/g, " ").trim();
  return said && !/^[[{]/.test(said) ? said : "";
};

/** The words a provider's reply carries for a person, or "". */
function wordsOf(body) {
  if (!body || typeof body !== "object") return "";
  const error = body.error;
  return sentence(typeof error === "string" ? error : error?.message) || sentence(body.message) || sentence(body.detail);
}

/**
 * A failed turn's message as a person reads it: `{ said, status }`, or null when it is already plain words (or
 * nothing this can read), which is left as the shell drew it.
 */
export function plainFailure(text) {
  const raw = String(text ?? "").trim();
  if (!raw) return null;
  const led = LED.exec(raw);
  const status = led ? Number(led[1]) : 0;
  const rest = led ? raw.slice(led[0].length).trim() : raw;
  if (status === 400 && /thought_signature/.test(rest)) return { said: BY_STATUS[400], status };
  const open = rest.indexOf("{");
  if (open < 0) return null;                                      // no JSON in it: already words
  let body = null;
  try { body = JSON.parse(rest.slice(open)); } catch { body = null; }
  let said = wordsOf(body);
  // The plan's own refusal promises a fallback: true of the platform's calls, false of a turn that failed here.
  if (/calls go to the fallback until it resets/i.test(said)) said = BY_STATUS[429];
  if (!said) said = BY_STATUS[status] || "";
  return said ? { said, status } : null;
}

/** The last thing the person wrote in the conversation on screen, or "". */
export function lastAsked(root) {
  const rows = root?.querySelectorAll?.('[class*="userRow"], [data-message-role="user"]') ?? [];
  const last = rows[rows.length - 1];
  if (!last) return "";
  // the row's own text, not its time and buttons beside it
  const bubble = last.querySelector?.('[class*="_bubble_"], [class*="userBubble"], [class*="userText"]') || last;
  return String(bubble.textContent ?? "").replace(/\s+/g, " ").trim();
}

const DONE = "pramanyxPlain";

/** Say one failed-turn row plainly; true when it was rewritten. */
export function sayPlainly(row, { ask, doc = globalThis.document } = {}) {
  const message = row?.querySelector?.('[class*="turnErrorMessage"]');
  if (!message || message.dataset?.[DONE]) return false;
  const code = row.querySelector?.('[class*="turnErrorCode"]');
  const named = BY_CODE[String(code?.textContent ?? "").trim()];
  const plain = plainFailure(message.textContent) || (named ? { said: named, status: 0 } : null);
  if (message.dataset) message.dataset[DONE] = "1";
  if (!plain) return false;
  message.textContent = plain.said;
  if (code) code.hidden = true;                                   // "RATE_LIMIT" beside a sentence that already says it
  if (ask && doc?.createElement) {
    const again = doc.createElement("button");
    again.type = "button";
    again.className = "pramanyx-ask-again";
    again.textContent = "Ask again";
    again.title = "Puts your last message back in the box";
    again.addEventListener("click", () => ask(lastAsked(doc)));
    (message.parentNode || row).appendChild(again);
  }
  return true;
}

/** Put text in the conversation's box, as typing would, and leave the cursor there for the person to send it. */
export function draftInBox(text, doc = globalThis.document) {
  const box = doc?.querySelector?.("[data-composer-card] [role='textbox']");
  if (!box || !text) return false;
  box.focus();
  // the shell's editor owns the box: text arrives the way a paste or a keystroke does, never by writing its nodes
  const typed = typeof doc.execCommand === "function" && doc.execCommand("insertText", false, text);
  const Typed = doc.defaultView?.InputEvent;
  if (!typed && Typed) box.dispatchEvent(new Typed("beforeinput", { inputType: "insertText", data: text, bubbles: true, cancelable: true }));
  return true;
}

/** Watch the page for failed turns and say each one plainly as it is drawn. Returns what stops the watching. */
export function watchFailedTurns({ ask = (text) => draftInBox(text), doc = globalThis.document } = {}) {
  if (!doc?.body || typeof MutationObserver === "undefined") return () => {};
  const sweep = () => {
    for (const row of doc.querySelectorAll('[class*="turnErrorRow"]')) sayPlainly(row, { ask, doc });
  };
  sweep();
  const watch = new MutationObserver(sweep);
  watch.observe(doc.body, { childList: true, subtree: true });
  return () => watch.disconnect();
}

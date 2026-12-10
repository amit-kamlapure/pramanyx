// The platform's conversations this coworker lists (pure, so the tests read them): the group conversations its person
// is in, and their own held in the app. See `client.js` for the pages.

/**
 * CONVERSATIONS WITH OTHERS (group conversations, 2026-11-17): the platform's, where each person is known.
 */
export function withOthers(threads) {
  return (Array.isArray(threads) ? threads : []).filter((t) => t && t.shared);
}

/**
 * ONE RECORD FOR BOTH PLACES (2026-11-20; the user: "One record for all"). The person's own conversations held in the
 * app — the Ask panel beside their work, a Data Canvas — are the platform's record, as this coworker's turns now are too
 * (filed there as `coworker:<session>`). This page lists the app's ones and opens one as the app's own thread, in a
 * frame, as a conversation with others opens: the same answers, and asked on there. The coworker's own are in the list
 * on the left already, so they are not listed twice.
 */
export function inTheApp(threads) {
  return (Array.isArray(threads) ? threads : []).filter((t) => t && !t.shared && !String(t.session_id || "").startsWith("coworker:"));
}

/**
 * CONTINUE HERE (audit R10, 2026-12-09). A conversation held in the app, carried on in a new conversation here: what
 * was asked there and what each was answered — the last few, newest last — written into the question box for the person
 * to finish, with the conversation's id, so the agent can read an answer whole (`get_investigation`) when it needs to.
 * Its connection is the one the conversation's answers were given on.
 */
export const CARRIED_TURNS = 3;

export function continuedFrom(turns, sessionId) {
  const list = (Array.isArray(turns) ? turns : []).filter((t) => t && typeof t.question === "string" && t.question.trim());
  const connection = list.map((t) => String(t.connection_id || t.envelope?.provenance?.connection_id || "")).filter(Boolean).at(-1) || "";
  const one = (text, most) => {
    const said = String(text || "").replace(/\s+/g, " ").trim();
    return said.length > most ? `${said.slice(0, most - 1)}…` : said;
  };
  const lines = list.slice(-CARRIED_TURNS).map((t) => {
    const answered = one(t.headline, 220);
    const id = /^[A-Za-z0-9_-]{1,64}$/.test(String(t.id || "")) ? ` (answer ${t.id})` : "";
    return `- I asked: “${one(t.question, 220)}”${answered ? ` — answered: “${answered}”${id}` : ""}`;
  });
  const prompt = lines.length
    ? `Carrying on from my conversation in the app (${sessionId}):\n${lines.join("\n")}\n\nNext: `
    : `Carrying on from my conversation in the app (${sessionId}). Next: `;
  return { connection, prompt };
}

/**
 * THE SCHEDULES PAGE'S FIRST CONNECTION (audit R10, 2026-12-09: it opened on the dead "Workspace"). The connection the
 * person last asked about, as the first screen chooses; else the first that is a source of data — never the platform's
 * own folders (the workspace, its self-investigation, the sheets everyone shares).
 */
const NOT_A_SOURCE = new Set(["workspace", "pramanyx_ops"]);

export function scheduleConnectionOf(connections, asked) {
  const all = Array.isArray(connections) ? connections : [];
  const known = new Set(all.map((c) => c?.id));
  const last = (Array.isArray(asked) ? asked : []).map((r) => r?.connection_id).find((id) => id && known.has(id) && !NOT_A_SOURCE.has(id));
  return last || all.find((c) => c?.id && !NOT_A_SOURCE.has(c.id) && c.id !== "sheets")?.id || "";
}

/**
 * AN APP THE COWORKER BUILT, IN THE CONVERSATION THAT ASKED FOR IT (audit R10, 2026-12-09). The 2026-12-08 audit had the
 * coworker build and test an app, and the reply never named or linked it: it turned up later under Apps. `app_build`
 * returns the app's id, its name, its test and the builder's own closing words (`pramanyx/apps/build.py`); this reads
 * them into what the card shows — the name, what it does, how its test went — and the app's own page to open it.
 *
 * Pure, so a test reads it.
 */
const APP_ID = /^[a-z0-9][a-z0-9-]{0,47}$/;

/** The step's reading of an `app_build` result: `{ id, name, said, test, findings, href }`, or `{ failed: why }`. */
export function builtOf(text, origin, connection = "") {
  let got = null;
  try { got = JSON.parse(String(text || "")); } catch { got = null; }
  if (!got || typeof got !== "object") return { failed: "The builder's answer could not be read." };
  const id = String(got.app_id || "");
  const sentences = Array.isArray(got.sentences) ? got.sentences.map(String).join(" ") : "";
  if (!APP_ID.test(id)) return { failed: sentences || String(got.answer || "") || "No app was kept." };
  const findings = (Array.isArray(got.findings) ? got.findings : [])
    .map((f) => (typeof f === "string" ? f : String(f?.said || f?.text || f?.message || ""))).filter(Boolean).slice(0, 4);
  return {
    id, name: String(got.title || "") || id, said: firstSentences(String(got.answer || "")), test: String(got.test || ""),
    built: got.built !== false, findings,
    // the app's own page in the app: Apps, opened on this app (`web/lib/dashboards/focus.ts`, `dashboard=`), on its connection
    href: `${origin}/?tab=dashboards${/^[A-Za-z0-9_-]{1,64}$/.test(connection) ? `&conn=${encodeURIComponent(connection)}` : ""}` +
          `&dashboard=${encodeURIComponent(id)}`,
  };
}

/** The builder's closing words, cut to what it shows: a sentence or two, without the line about where it is kept. */
export function firstSentences(text, most = 2) {
  const said = text.replace(/\s+/g, " ").trim();
  if (!said) return "";
  const sentences = said.match(/[^.!?]+[.!?]+(\s|$)/g) ?? [said];
  return sentences.slice(0, most).join("").trim();
}

/** How its test went, in words. */
export function testWords(test) {
  if (test === "passed") return "Tested in a browser before it was kept: it passed.";
  if (!test) return "It was kept as a draft; its test did not finish.";
  return `Tested in a browser before it was kept: ${test}.`;
}

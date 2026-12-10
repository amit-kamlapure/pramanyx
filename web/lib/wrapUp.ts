/**
 * The words for having a running deep analysis wrap up and answer from what it has found — one set, read by the web
 * app's button (`components/chat/AnswerNow.tsx`) and by the coworker's (`coworker/plugins/answer-card/src/client.js`),
 * so the two places say the same thing about the same act (2026-12-10: the app said "Wrap up and answer" while the
 * coworker, under the same run, still said "Answer now" and, once pressed, "Answering now" — the words R7b retired
 * because the run does not answer now: the step under way finishes first and writing the answer is a model call of its
 * own). Plain strings: the coworker bundles this file, so it imports nothing.
 */
export const WRAP_UP = "Wrap up and answer";

export const WRAPPING_UP = "Wrapping up: no further step will start. The step under way finishes first, then the answer is "
  + "written from what it has found.";

export const WRAP_UP_TITLE = "Takes no further step and answers from what it has found. The step under way finishes first; "
  + "some planned steps will not run.";

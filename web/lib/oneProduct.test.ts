/**
 * One product (the user, 2026-11-30: "Data Canvas, Coworker and the Ask must have the same look, feel, logic and brain").
 *
 * A person sees an answer, and types a question, in ONE conversation — the canvas's, the Ask panel's and the Ask page's
 * are the same `ChatPanel` — and every answer in it is drawn by the one answer view. Each rule below was broken by a
 * surface a person could reach and the code path did not show: the canvas's past runs had their own composer with the
 * depth picker the user removed; the full-page `/chat`, the Briefing's "Ask this briefing", the edition's question box,
 * the inline thread and the command palette each ran a conversation of their own, pinned to quick answers. A rule here
 * fails the build rather than waiting for the user to find the next one.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..");

function sources(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (name === "node_modules" || name.startsWith(".")) continue;
    if (statSync(p).isDirectory()) out.push(...sources(p));
    else if (/\.(tsx|ts)$/.test(name) && !/\.test\.(tsx|ts)$/.test(name) && !name.endsWith(".gen.ts")) out.push(p);
  }
  return out;
}

const files = [...sources(join(ROOT, "components")), ...sources(join(ROOT, "app")), ...sources(join(ROOT, "lib"))]
  .map(p => ({ path: relative(ROOT, p), text: readFileSync(p, "utf8") }));

/** The files that do `pattern`, in code (not in a comment line). */
function doing(pattern: RegExp): string[] {
  return files.filter(f => f.text.split("\n").some(l => !/^\s*(\/\/|\*|\/\*)/.test(l) && pattern.test(l))).map(f => f.path).sort();
}

describe("one product: one conversation, one composer, one answer view", () => {
  it("runs a conversation in one place: the conversation the canvas, the Ask panel and the Ask page share", () => {
    expect(doing(/\busePramanyxChat\(/).filter(p => p !== "lib/usePramanyxChat.ts")).toEqual(["components/ChatPanel.tsx"]);
  });

  it("offers no depth picker anywhere: the conversation decides how far to go, and /agent goes deep", () => {
    expect(doing(/label="How to answer"/)).toEqual([]);
    expect(doing(/aria-label="Answer depth"/)).toEqual([]);                        // Home's Auto | Agent, 2026-11-30
    expect(doing(/title="A multi-step Agent run"/)).toEqual([]);
    expect(doing(/value:\s*"investigate",\s*label:\s*</)).toEqual([]);           // the picker's option, an icon and a word
  });

  it("draws a conversation's turns in one place", () => {
    expect(doing(/<PartsMessage\b/)).toEqual(["components/ChatPanel.tsx"]);
  });

  it("draws a deep report through the one report view, inside a turn or on the report page alone", () => {
    expect(doing(/<InvestigationReportView\b/)).toEqual(["app/report/[id]/page.tsx", "components/ChatMessage.tsx"]);
  });

  it("says a suspicion about an answer in one voice, the coworker's, and never with the SQL writer's fix", () => {
    // 2026-11-30: the Ask panel said "Result may be incomplete — … Replace the hardcoded date filter with … DATE_SUB(…)",
    // the coworker "This may not be right: …" for the same answer.
    expect(doing(/Result may be incomplete/)).toEqual([]);
    expect(doing(/inspect\.suggestedFix/)).toEqual([]);
  });

  it("draws the parts a conversation composed inside the one answer view, after its figures", () => {
    // 2026-11-30: drawn above the answer's headline in the web, and nowhere in the coworker's card
    expect(doing(/<AnswerParts\b/)).toEqual(["components/answer/AnswerView.tsx"]);
  });

  it("puts no \"Narrative\" label over an answer: who wrote what is on the receipt, not the page", () => {
    // the user, 2026-11-30: "Who needs to read this …? Who is going to check? An English teacher?"
    expect(doing(/>\s*Narrative\s*</)).toEqual([]);
    expect(doing(/word="Narrative"/)).toEqual([]);
    expect(doing(/>\s*Computed\s*</)).toEqual([]);                          // "Remove the Computed label too"
    expect(doing(/word="Computed"/)).toEqual([]);
    expect(doing(/This may not be right/)).toEqual([]);                    // the hedge, in any client
  });

  it("puts no path line on an answer: how it was answered is the receipt's, under its source", () => {
    // the user, 2026-12-01, of "How it was answered · A figure · answered by the conversation · quick — answering
    // directly, as you asked": "unnecessary & stupid"
    expect(doing(/data-testid="answer-path"/)).toEqual([]);
    expect(doing(/data-testid="turn-why"/)).toEqual([]);          // nor the router's reason over the turn
  });
});

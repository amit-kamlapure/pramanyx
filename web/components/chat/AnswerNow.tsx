"use client";

/**
 * Wrap up and answer, under a deep analysis that is still running. Stop ends a run and answers nothing; this ends its
 * looking and has it answer from what it has found so far, and the report says that some planned steps did not run. The
 * person's own word: nothing presses it for them.
 *
 * It was "Answer now", and it did not answer now (R7b, 2026-12-09: about three more minutes on the free model): the run
 * takes no further step once asked (`agent/tool_loop.finish_now`), but the step under way — reading the question into a
 * spec, or a stage of several model calls — is not cut short, and writing the answer is a model call of its own. So it
 * is named for what it does, and once pressed it says what is happening and for how long, never "answering now".
 * Its accessible name is its words, not the explanation on hover (an audit's tree read it by its title).
 */
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { answerRunNow } from "@/lib/api";
import { WRAP_UP, WRAP_UP_TITLE, WRAPPING_UP } from "@/lib/wrapUp";

export { WRAP_UP, WRAPPING_UP };

/** When each run was asked to wrap up, for this tab — the button's state outlives the button. The turn's row is drawn
 *  again as the run streams (a new stage, a remount), and a state kept only in the button went with it: "Wrapping up…"
 *  vanished about a minute after the press and the button came back while the run was still finishing (the
 *  deep-analysis audit, 2026-12-10). Kept in the tab's session store too, so a reload mid-wrap-up says it still. */
const ASKED_KEY = "pramanyx.wrapUpAsked";
const askedRuns = new Map<string, number>();

function readAsked(runId: string): number | null {
  if (askedRuns.has(runId)) return askedRuns.get(runId) ?? null;
  try {
    const kept = JSON.parse(globalThis.sessionStorage?.getItem(ASKED_KEY) ?? "{}") as Record<string, number>;
    return typeof kept[runId] === "number" ? kept[runId] : null;
  } catch {
    return null;
  }
}

function keepAsked(runId: string, at: number): void {
  askedRuns.set(runId, at);
  try {
    const kept = JSON.parse(globalThis.sessionStorage?.getItem(ASKED_KEY) ?? "{}") as Record<string, number>;
    globalThis.sessionStorage?.setItem(ASKED_KEY, JSON.stringify({ ...kept, [runId]: at }));
  } catch {
    /* a tab without a session store keeps it for as long as the page lives */
  }
}

export function AnswerNow({ runId }: { runId: string }) {
  const [askedAt, setAskedAt] = useState<number | null>(() => readAsked(runId));
  const [state, setState] = useState<"idle" | "asking" | "asked">(() => (askedAt === null ? "idle" : "asked"));
  const [problem, setProblem] = useState("");
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (askedAt === null) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [askedAt]);
  const ask = async () => {
    setState("asking");
    setProblem("");
    try {
      await answerRunNow(runId);
      keepAsked(runId, Date.now());
      setAskedAt(Date.now());
      setNow(Date.now());
      setState("asked");
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "It could not be asked to wrap up.");
      setState("idle");
    }
  };
  if (state === "asked") {
    const waited = askedAt === null ? 0 : Math.max(0, Math.round((now - askedAt) / 1000));
    return (
      <p role="status" data-testid="answer-now-asked" className="aug-fs-sm" style={{ margin: "6px 0 0", color: "var(--t2)" }}>
        {WRAPPING_UP}{waited >= 5 ? ` Asked ${waited < 60 ? `${waited} s` : `${Math.floor(waited / 60)} min ${waited % 60} s`} ago.` : ""}
      </p>
    );
  }
  return (
    <div data-testid="answer-now" style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginTop: 6 }}>
      <Button size="xs" variant="outline" disabled={state === "asking"} onClick={() => void ask()} aria-label={WRAP_UP}
        title={WRAP_UP_TITLE}>
        {state === "asking" ? "Asking…" : WRAP_UP}
      </Button>
      {problem && <span role="alert" className="aug-fs-sm" style={{ color: "var(--t2)" }}>{problem}</span>}
    </div>
  );
}

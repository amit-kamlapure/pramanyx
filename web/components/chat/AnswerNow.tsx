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

export const WRAP_UP = "Wrap up and answer";
export const WRAPPING_UP = "Wrapping up: no further step will start. The step under way finishes first, then the answer is "
  + "written from what it has found.";

export function AnswerNow({ runId }: { runId: string }) {
  const [state, setState] = useState<"idle" | "asking" | "asked">("idle");
  const [problem, setProblem] = useState("");
  const [askedAt, setAskedAt] = useState<number | null>(null);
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
        title="Takes no further step and answers from what it has found. The step under way finishes first; some planned steps will not run.">
        {state === "asking" ? "Asking…" : WRAP_UP}
      </Button>
      {problem && <span role="alert" className="aug-fs-sm" style={{ color: "var(--t2)" }}>{problem}</span>}
    </div>
  );
}

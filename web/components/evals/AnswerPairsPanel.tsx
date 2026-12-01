"use client";

/**
 * The answer pairs (the plan of record's phase 5, 2026-11-30): every kind of question asked at the platform's doors —
 * the Ask panel, the coworker and an agent's door — beside a plain model given only the schema and a read-only SQL
 * tool, and each quick question's figure followed run to run. Until 2026-11-30 they were only on a page built outside
 * the app and in the API; a figure that moved on its own is now said here first, and waits in the Inbox's Alerts.
 * Which answer is better is a person's call: nothing here is graded by a model. Drawn as Discover draws.
 */
import { useCallback, useEffect, useState } from "react";

import { Card, Chip, Empty, MUTED, Page } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Loading, ReadFailed } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { formatCount, relTime } from "@/lib/format";
import {
  DOOR_WORDS, KIND_WORDS, KINDS_DOORS, STEP_WORDS, figureWords, heldWord, readKindsEvals, runKindsEvals, writeKindsCases,
  type KindsAnswer, type KindsEvals, type KindsQuestion, type OverTime, type Step,
} from "@/lib/kindsEvals";

/** How many questions one click asks — each at three doors and of the plain model, a real answer each. */
const RUN_LIMIT = 10;
const STEP_TONE: Record<Step, "up" | "plain" | "amber"> = { held: "up", with_data: "plain", moved: "amber" };

export function AnswerPairsPanel({ connId }: { connId?: string }) {
  const [got, setGot] = useState<{ conn: string; evals: KindsEvals } | { conn: string; failed: string } | null>(null);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  useEffect(() => {
    if (!connId) return undefined;
    let live = true;
    readKindsEvals(connId)
      .then((evals) => { if (live) setGot({ conn: connId, evals }); })
      .catch((e) => { if (live) setGot({ conn: connId, failed: e instanceof Error ? e.message : String(e) }); });
    return () => { live = false; };
  }, [connId, tick]);
  const here = got && got.conn === connId ? got : null;
  const running = !!(here && "evals" in here && here.evals.running);
  useEffect(() => {
    if (!running) return undefined;
    const t = setTimeout(reload, 10000);
    return () => clearTimeout(t);
  }, [running, tick, reload]);

  if (!connId) return <Page testId="answer-pairs"><Empty>Choose a connection in the bar above: its questions are what is asked.</Empty></Page>;
  if (here === null) return <Page testId="answer-pairs"><Loading what="the answer pairs" /></Page>;
  if ("failed" in here) return <Page testId="answer-pairs"><ReadFailed what="the answer pairs" error={here.failed} onRetry={reload} /></Page>;
  const { evals } = here;
  if (!evals.has_case_set) {
    return <Page testId="answer-pairs"><Empty>This connection has no question set to ask yet — the answer pairs are asked on theLook and LuxExperience.</Empty></Page>;
  }
  const act = async (what: "write" | "run") => {
    setBusy(true);
    try {
      if (what === "write") {
        const out = await writeKindsCases(connId);
        toast.success(`${formatCount(out.cases)} questions written`);
      } else await runKindsEvals(connId, RUN_LIMIT);
      reload();
    } catch (e) { toast.error(what === "write" ? "The questions were not written" : "The run did not start", { description: e instanceof Error ? e.message : String(e) }); }
    setBusy(false);
  };
  const latest = evals.latest;
  const asked = Math.min(evals.cases.length, RUN_LIMIT);
  const over = evals.over_time ?? [];
  const moved = over.flatMap((r) => Object.entries(r.doors).filter(([, d]) => d.steps.at(-1) === "moved").map(([door]) => ({ r, door })));
  return (
    <Page testId="answer-pairs">
      <Card label="Answer pairs" testId="answer-pairs-head" right={<span className="aug-fs-xs">judged by a person — no model grades an answer</span>}>
        <p className="aug-fs-ui" style={{ margin: 0, color: "var(--t2)" }}>
          The same questions — every kind, from a single figure to an open “what stands out” — asked at the Ask panel, the
          coworker and an agent&apos;s door, beside a plain model given only the schema and a read-only SQL tool. Asked again,
          each quick question&apos;s figure should hold; one that moves while the plain model&apos;s holds waits in the Inbox.
        </p>
        {latest && (
          <p className="aug-fs-sm" style={{ margin: "10px 0", color: latest.run.status === "failed" ? "var(--red4)" : "var(--t2)" }} data-testid="answer-pairs-last">
            {running ? `Asking — ${formatCount(latest.questions.length)} of ${formatCount(latest.run.summary?.cases ?? asked)} questions so far`
              : latest.run.status === "failed" ? `The last run failed: ${latest.run.summary?.error ?? "no reason kept"}`
              : `Last asked ${relTime(latest.run.finished_at ?? latest.run.started_at)} ago — run ${latest.run.id}`}
          </p>
        )}
        <span style={{ display: "inline-flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: latest ? 0 : 10 }}>
          {!evals.suite && (
            <Button size="xs" variant="outline" disabled={busy} onClick={() => void act("write")}>
              <Icon name="refresh" size={12} />Write the questions
            </Button>
          )}
          <Button size="xs" disabled={busy || running || evals.cases.length === 0} onClick={() => void act("run")}
            title="Each question is a real answer at three doors and of the plain model — model calls, with their cost">
            <Icon name="run" size={12} />{`Ask ${formatCount(asked)}`}
          </Button>
          <span className="aug-fs-xs" style={MUTED}>
            {evals.cases.length ? `${formatCount(asked * 4)} model-backed answers, the deep ones minutes each.` : "No question is written yet."}
          </span>
        </span>
      </Card>
      <Card label="Asked again" testId="answer-pairs-over-time" right={
        <span className="aug-fs-xs">{moved.length ? `${formatCount(moved.length)} moved on its own` : "the quick questions, run to run"}</span>}>
        {over.length === 0
          ? <Empty>Nothing asked twice yet — a figure is followed once a question has been asked in two runs.</Empty>
          : over.map((r) => <OverTimeRow key={r.question} r={r} />)}
      </Card>
      <Card label="The pairs" testId="answer-pairs-questions" right={<span className="aug-fs-xs">{latest ? `${formatCount(latest.questions.length)} questions` : ""}</span>}>
        {!latest || latest.questions.length === 0
          ? <Empty>No run yet — ask the questions above.</Empty>
          : latest.questions.map((q) => <PairRow key={q.case_id} q={q} />)}
      </Card>
    </Page>
  );
}

/** A quick question's figure at each door, run to run, and whether it held. */
function OverTimeRow({ r }: { r: OverTime }) {
  return (
    <div className="aug-discover-row" data-testid="answer-pairs-over-time-row">
      <span style={{ display: "flex", alignItems: "flex-start", gap: 10, flex: 1, minWidth: 0, padding: "6px 8px" }}>
        <span className="main" style={{ minWidth: 0 }}>
          <span className="n aug-fs-chrome">{r.question}</span>
          {Object.entries(r.doors).map(([door, d]) => {
            const word = heldWord(d.steps);
            return (
              <span key={door} className="d aug-fs-sm" style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <span style={{ minWidth: 92 }}>{DOOR_WORDS[door] ?? door}</span>
                {word && <Chip tone={STEP_TONE[word]}>{STEP_WORDS[word]}</Chip>}
                <span style={{ fontVariantNumeric: "tabular-nums" }}>{d.values.map((v) => figureWords(v.value)).join(" → ")}</span>
              </span>
            );
          })}
        </span>
        <span className="meta aug-fs-xs"><Chip>{KIND_WORDS[r.kind] ?? r.kind}</Chip></span>
      </span>
    </div>
  );
}

/** A headline as a reader sees it: a model's **bold** drawn bold, never its asterisks. */
function Bold({ text }: { text: string }) {
  return <>{text.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part))}</>;
}

function said(a: KindsAnswer | null | undefined): string {
  if (!a) return "Not asked";
  if (a.skipped) return "This door has no second turn";
  if (!a.ran) return a.error ? `Failed: ${a.error}` : "No answer";
  return a.headline || "No headline";
}

function took(a: KindsAnswer | null | undefined): string {
  return a?.duration_ms ? `${Math.round(a.duration_ms / 1000)} s` : "";
}

/** One question: its kind, then each door's headline beside the plain model's, with how long each took. */
function PairRow({ q }: { q: KindsQuestion }) {
  const doors = [...KINDS_DOORS.map((d) => [d, q.answers[d]] as const), ["baseline", q.baseline] as const];
  return (
    <div style={{ padding: "10px 8px", display: "flex", flexDirection: "column", gap: 8 }} data-testid="answer-pairs-question">
      <span style={{ display: "flex", gap: 8, alignItems: "baseline", flexWrap: "wrap" }}>
        <Chip>{KIND_WORDS[q.kind] ?? q.kind}</Chip>
        <span className="aug-fs-chrome" style={{ color: "var(--t1)", fontWeight: 600 }}>{q.question}</span>
      </span>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12 }}>
        {doors.map(([door, a]) => (
          <div key={door} style={{ minWidth: 0, display: "flex", flexDirection: "column", gap: 2 }}>
            <span className="aug-fs-xs" style={MUTED}>{[DOOR_WORDS[door] ?? door, took(a)].filter(Boolean).join(" · ")}</span>
            <span className="aug-fs-sm" style={{ color: a && a.ran ? "var(--t1)" : "var(--t3)", wordBreak: "break-word" }}><Bold text={said(a)} /></span>
          </div>
        ))}
      </div>
      {q.follow_up && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <span className="aug-fs-sm" style={MUTED}>{`Then: “${q.follow_up.question}”`}</span>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12 }}>
            {[...KINDS_DOORS.map((d) => [d, q.follow_up?.answers[d]] as const), ["baseline", q.follow_up.baseline] as const].map(([door, a]) => (
              <span key={door} className="aug-fs-sm" style={{ color: a && a.ran ? "var(--t1)" : "var(--t3)", wordBreak: "break-word" }}><Bold text={said(a)} /></span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

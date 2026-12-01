"use client";
/**
 * The metric engine on the Evals page: always on — the core of how a governed metric is read (the user, 2026-11-30) —
 * and measured here: this connection's golden metric questions, each answered once through the answer path and graded
 * on its reference. Measured on a click (one model-backed answer a question), re-measured nightly where allowed. A wrong
 * answer is a defect to fix; nothing here switches the engine off.
 */
import { useCallback, useEffect, useState } from "react";

import { Card, Chip, Empty, MUTED } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Loading, ReadFailed } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { readMetricBar, runMetricBar, type MetricBar, type MetricBarRow } from "@/lib/contextEvals";
import { countNoun, formatDateTime } from "@/lib/format";

function Said({ row }: { row: MetricBarRow }) {
  return (
    <span className="aug-fs-xs" style={{ color: row.passed ? "var(--grn4)" : "var(--amb4)" }}>
      {row.passed ? "Right" : `Not right — ${row.why}`}
    </span>
  );
}

export function MetricBarCard({ connId }: { connId: string }) {
  const [got, setGot] = useState<{ conn: string; bar: MetricBar } | { conn: string; failed: string } | null>(null);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  useEffect(() => {
    let live = true;
    readMetricBar(connId)
      .then((bar) => { if (live) setGot({ conn: connId, bar }); })
      .catch((e) => { if (live) setGot({ conn: connId, failed: e instanceof Error ? e.message : String(e) }); });
    return () => { live = false; };
  }, [connId, tick]);
  const here = got && got.conn === connId ? got : null;
  const running = !!here && "bar" in here && here.bar.running;
  useEffect(() => {                                   // a run answers in the background: read again until it ends
    if (!running) return undefined;
    const t = setTimeout(reload, 8000);
    return () => clearTimeout(t);
  }, [running, tick, reload]);
  if (here === null) return <Card label="The metric engine" testId="metric-bar"><Loading what="the measurement" /></Card>;
  if ("failed" in here) return <Card label="The metric engine" testId="metric-bar"><ReadFailed what="the measurement" error={here.failed} onRetry={reload} /></Card>;
  const { bar } = here;
  const v = bar.verdict;
  const n = bar.questions.length;
  const measure = async () => {
    setBusy(true);
    try { await runMetricBar(connId); toast.success("Measuring — each question is answered once"); reload(); }
    catch (e) { toast.error(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  return (
    <Card label="The metric engine" testId="metric-bar" right={<Chip tone="up">Always on</Chip>}>
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <p className="aug-fs-sm" style={{ ...MUTED, margin: 0 }}>
          Answers read a governed metric — grouped, over a period — as the platform compiles it from its definition. Here
          it is measured on this connection&apos;s golden metric questions, each graded on its reference.
        </p>
        {n === 0 ? <Empty>This connection has no golden metric-by-dimension questions to measure it on.</Empty> : (
          <>
            <span className="aug-fs-sm" style={{ color: "var(--t1)" }} data-testid="metric-bar-verdict">
              {v ? `${v.passed} of ${v.cases} right — measured ${formatDateTime(v.at)}`
                : `Not measured yet: ${countNoun(n, "golden question")}.`}
            </span>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <Button size="sm" variant="secondary" disabled={busy || running} onClick={() => void measure()} data-testid="metric-bar-run">
                {running ? "Measuring…" : v ? "Measure again" : "Measure it"}
              </Button>
              <span className="aug-fs-xs" style={MUTED}>{`${countNoun(Math.min(n, 30), "model-backed answer")}: one a question`}</span>
            </div>
            {v && (
              <ol style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 6 }}>
                {v.rows.map((r) => (
                  <li key={`bar:${r.id}`} data-testid="metric-bar-row" style={{ display: "flex", flexDirection: "column", gap: 1 }}>
                    <span className="aug-fs-sm" style={{ color: "var(--t1)" }}>{r.question}</span>
                    <Said row={r} />
                  </li>
                ))}
              </ol>
            )}
          </>
        )}
      </div>
    </Card>
  );
}

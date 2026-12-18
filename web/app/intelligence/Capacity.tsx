import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { formatCount, formatPreciseNumber } from "@/lib/format";
import type { Metric } from "./answers";
import { read } from "./data";
import s from "./workspace.module.css";

type Sample = {
  online?: number; ceiling?: number;
  worker: string; queued: boolean; wait_ms: number; active: number; limit: number;
  plan: string; value: unknown; duration_ms: number;
};
type Run = { index: number; elapsed: number; result?: Sample; error?: string };
const ms = (n: number) => formatCount(Math.round(n)) + " ms";

export function Capacity({ metric, connection }: { metric: Metric; connection: string }) {
  const [size, setSize] = useState(6);
  const [runs, setRuns] = useState<Run[]>([]);
  const [running, setRunning] = useState(false);
  const [stopped, setStopped] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  async function check() {
    if (controller.current) return;
    const batch = new AbortController();
    controller.current = batch;
    setRunning(true);
    setRuns([]);
    setStopped(false);
    const body = {
      metric: metric.name, connection_id: connection, coworker_digest: metric.definition_digest,
      schema_name: metric.home_schema === "*" ? undefined : metric.home_schema,
    };
    await Promise.all(Array.from({ length: size }, async (_, index) => {
      const start = performance.now();
      let result: Sample | undefined;
      let error: string | undefined;
      try {
        result = await read<Sample>("/metrics/capacity", batch.signal, body);
        if (!result.plan || !result.worker || !("value" in result)) throw new Error("Incomplete response");
      } catch (e) {
        result = undefined;
        error = e instanceof Error ? e.message : "Read failed";
      }
      if (!batch.signal.aborted) {
        const item = { index, elapsed: performance.now() - start, result, error };
        setRuns(prev => [...prev, item]);
      }
    }));
    controller.current = null;
    setRunning(false);
    setStopped(batch.signal.aborted);
  }

  const samples = runs.flatMap(r => r.result ? [r.result] : []);
  const first = samples[0];
  const different = samples.some(r => r.plan !== first.plan || JSON.stringify(r.value) !== JSON.stringify(first.value));
  const consistent = !different && samples.length === size && first?.value != null;
  const times = runs.filter(r => r.result).map(r => r.elapsed).sort((a, b) => a - b);
  const p95 = times[Math.ceil(times.length * 0.95) - 1];
  const display = (v: unknown) => typeof v === "number" || (typeof v === "string" && String(Number(v)) === v && Number.isFinite(Number(v)))
    ? formatPreciseNumber(Number(v), { maximumSignificantDigits: 17 }) : String(v ?? "NULL");
  return <details>
    <summary>Check concurrent reads</summary>
    <section className={s.box} aria-label="Concurrent reads" style={{ marginTop: 8 }}>
      <div className={s.tools}>
        <SelectField aria-label="Requests" disabled={running} value={String(size)}
          onChange={e => { setSize(Number(e.target.value)); setRuns([]); setStopped(false); }}>
          {[2, 6, 12, 24].map(n => <option key={n} value={n}>{formatCount(n)} reads</option>)}
        </SelectField>
        {running
          ? <Button variant="outline" onClick={() => controller.current?.abort()}>Stop waiting</Button>
          : <Button onClick={check} disabled={!metric.definition_digest}>Run capacity check</Button>}
        <small>Each read runs the saved metric and may incur warehouse costs.</small>
      </div>
      <div role="status" aria-live="polite">
        {running ? <p>{runs.length} of {size} completed</p>
          : stopped ? <p>Stopped waiting. Active queries may finish.</p>
          : runs.length > 0 && <p className={consistent ? s.good : s.warn}>
            {consistent ? `All ${size} reads matched · ${display(first.value)}` : different ? "Answers or plans differed"
              : first && samples.length === size ? "All reads returned null" : `${size - samples.length} reads failed`}
          </p>}
      </div>
      {first && <div className={s.metricCheck}>
        <span>Peak workspace use · {Math.max(...samples.map(r => r.active))} of {first.limit} {first.limit === 1 ? "slot" : "slots"}</span>
        <span>Queued · {samples.filter(r => r.queued).length}</span>
        <span>Workers · {new Set(samples.map(r => r.worker)).size}</span>
        {first.ceiling && <span>API pool · {Math.max(...samples.map(s => s.online || 1))} of {first.ceiling} online</span>}
        <span>p95 round trip · {ms(p95)}</span>
      </div>}
      {!!runs.length && <details>
        <summary>Read timings</summary>
        <div style={{overflowX: "auto"}}>
          <table style={{width:"100%", textAlign:"left"}}><thead><tr>
            <th>Read</th><th>Worker</th><th>Admission</th><th>Execution</th><th>Round trip</th><th>Value</th>
          </tr></thead><tbody>
            {[...runs].sort((a,b) => a.index - b.index).map(({index, result, elapsed, error}) => <tr key={index}>
              <td>{index + 1}</td>
              {result ? <>
                <td>{result.worker}</td><td>{ms(result.wait_ms)}</td><td>{ms(result.duration_ms)}</td>
                <td>{ms(elapsed)}</td><td>{display(result.value)}{result.plan !== first.plan && " · plan changed"}</td>
              </> : <td colSpan={5}>{error}</td>}
            </tr>)}
          </tbody></table>
        </div>
      </details>}
    </section>
  </details>;
}

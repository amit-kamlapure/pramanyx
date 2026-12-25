"use client";

import { useCallback, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { countNoun, formatCount, formatPreciseNumber } from "@/lib/format";
import { request, WorkerRequestError, type Board, type Job, type Spec } from "./workerClient";

type Settings = Omit<Spec, "request_id">;
type Copy = {
  requestId: string;
  sent: number;
  receipt?: { id: string; at: number };
  error?: { rejected: boolean; message: string; at: number };
  lastSeen?: number;
  finished?: number;
};
type Batch = { settings: Settings; copies: Copy[]; observed: number };

const choices = [2, 3, 4, 5, 6, 7, 8];
const muted = { color: "var(--t2)" };
const duration = (ms?: number) => ms === undefined ? "—" : formatCount(Math.round(ms)) + " ms";

export function localApi(url: string) {
  const api = new URL(url, window.location.origin);
  return ["localhost", "127.0.0.1", "[::1]"].includes(api.hostname) && ["http:", "https:"].includes(api.protocol);
}

function findJob(board: Board, settings: Settings, copy: Copy) {
  // A lost POST response can still be reconciled by the scoped request ID.
  return board.jobs.find(({ id, spec }) =>
    (!copy.receipt || copy.receipt.id === id) && spec.request_id === copy.requestId &&
    spec.plan === settings.plan && spec.samples === settings.samples &&
    spec.seconds === settings.seconds && spec.retries === settings.retries);
}

function waiting(copy: Copy, observed: number) {
  if (!copy.receipt && !copy.error) return true;
  if (copy.finished !== undefined || copy.error?.rejected) return false;
  // The board exposes only the last 30 jobs. Avoid blocking new validation
  // forever when a receipt is missing or the job has fallen out of history.
  return observed - (copy.lastSeen ?? copy.receipt?.at ?? copy.error?.at ?? copy.sent) < 15000;
}

export function useLoadValidation(url: string) {
  const [batch, setBatch] = useState<Batch>();
  const inFlight = useRef(false);
  const submitting = !!batch?.copies.some(c => !c.receipt && !c.error);
  const tracking = !!batch?.copies.some(c => waiting(c, batch.observed));

  // Consume the page's normal board polls. Keep only timing and submission
  // metadata here so withholding or losing access removes the values at once.
  const observe = useCallback((board: Board, at: number) => {
    setBatch(prev => {
      if (!prev) return prev;
      const copies = prev.copies.map(copy => {
        if (copy.finished !== undefined) return copy;
        const job = findJob(board, prev.settings, copy);
        if (!job) return copy;
        return { ...copy, lastSeen: at, finished: job.due === null ? at : undefined };
      });
      return { ...prev, copies, observed: at };
    });
  }, []);

  async function start(settings: Settings, size: number) {
    if (inFlight.current || tracking || !choices.includes(size) || !localApi(url)) return;
    inFlight.current = true;
    try {
      const ids = Array.from({ length: size }, () => crypto.randomUUID().replaceAll("-", ""));
      const signal = AbortSignal.timeout(30000);
      const pending = ids.map(requestId => {
        const copy: Copy = { requestId, sent: performance.now() };
        const response = request<{ id: string }>(url + "/jobs", { ...settings, request_id: requestId }, signal);
        return { copy, response };
      });
      setBatch({ settings, copies: pending.map(p => p.copy), observed: pending[0].copy.sent });
      await Promise.all(pending.map(async ({ copy, response }) => {
        let update: Pick<Copy, "receipt" | "error">;
        try {
          const receipt = await response;
          update = { receipt: { id: receipt.id, at: performance.now() } };
        } catch (e) {
          const rejected = e instanceof WorkerRequestError && e.status >= 400 && e.status < 500 && e.status !== 408;
          update = { error: { rejected, at: performance.now(), message: rejected ? e.message : "Submission unconfirmed. Check recent jobs before submitting again." } };
        }
        setBatch(prev => prev && ({ ...prev, copies: prev.copies.map(c =>
          c.requestId === copy.requestId ? { ...c, ...update } : c) }));
      }));
    } finally {
      inFlight.current = false;
    }
  }

  return { batch, tracking, submitting, start, observe, url };
}

function percentile(values: number[], fraction: number) {
  return values.length ? [...values].sort((a, b) => a - b)[Math.ceil(values.length * fraction) - 1] : undefined;
}

function verifiedValues(job: Job | undefined, approved: boolean) {
  if (!approved || !job || job.withheld || job.due !== null || job.status !== "Succeeded" ||
      job.samples.length !== job.spec.samples || job.samples.some(s => !s.value.trim())) return;
  return job.samples.map(s => s.value);
}

function Report({ batch, board, select }: { batch: Batch; board: Board; select: (id: string) => void }) {
  const { copies, settings, observed } = batch;
  const plan = board.plans.find(p => p.id === settings.plan);
  const counts = new Map<string, number>();
  const rows = copies.map(copy => {
    const job = findJob(board, settings, copy);
    const status = job?.status ?? (copy.error?.rejected ? "Rejected" : copy.error ? "Unconfirmed"
      : !copy.receipt ? "Submitting" : waiting(copy, observed) ? "Awaiting board" : "Unavailable");
    counts.set(status, (counts.get(status) ?? 0) + 1);
    return { copy, job, status, values: verifiedValues(job, !!plan) };
  });
  const verified = rows.filter(r => r.values);
  // Preserve the exact decimal strings and compare corresponding samples.
  // Converting a warehouse decimal to a JS number can hide real differences.
  const differences = Array.from({ length: settings.samples }, (_, index) => index)
    .filter(i => new Set(verified.map(r => r.values?.[i])).size > 1);
  const different = differences.length > 0;
  const complete = verified.length === copies.length;
  const remaining = copies.filter(c => waiting(c, observed)).length;
  const verdict = different ? "Values differ" : complete ? "All values match" :
    remaining ? "Checking results" : "Consistency unverified";
  const submissions = copies.flatMap(c => c.receipt ? [c.receipt.at - c.sent] : []);
  const finished = copies.flatMap(c => c.finished !== undefined ? [c.finished - c.sent] : []);
  const ends = copies.map(c => c.finished ?? (c.error?.rejected ? c.error.at : undefined));
  const elapsed = ends.every(t => t !== undefined) ? Math.max(...ends) - copies[0].sent : undefined;
  const hidden = rows.some(r => r.job?.withheld) || !plan;
  const workers = new Set(rows.flatMap(({ job }) => job?.events.flatMap(e =>
    e.status === "Running" && e.worker ? [e.worker] : []) ?? []));

  return <div className="grid gap-3 min-w-0">
    <div className="flex flex-wrap items-center gap-2" role="status">
      <Badge variant={different ? "destructive" : complete ? "green" : remaining ? "secondary" : "amber"}>{verdict}</Badge>
      <strong>{verified.length} / {copies.length} verified</strong>
      {Array.from(counts, ([name, count]) => <span key={"status-" + name}>{name} {count}</span>)}
    </div>
    <Progress value={100 * (copies.length - remaining) / copies.length} aria-label="Validation progress" />
    <p>{plan ? plan.label + " · v" + plan.version : "Unavailable plan"} · {copies.length} copies · {settings.samples} {settings.samples === 1 ? "sample" : "samples"} each
      {" · "}{settings.seconds}s per attempt · {countNoun(settings.retries, "retry", "retries")} · {countNoun(workers.size, "worker")} observed</p>
    {hidden && <p role="alert">Values withheld because access or the approved plan changed.</p>}
    {different && <p role="alert">Verified values differ at {differences.length === 1 ? "sample" : "samples"} {differences.map(i => i + 1).join(", ")}.
      {" "}Live source data can change between reads.</p>}
    {rows.some(r => r.status === "Unavailable") && <p role="alert">A job is missing from the 30 most recent jobs. Its results cannot be verified.</p>}
    <dl className="grid gap-3" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(135px, 1fr))" }}>
      <div><dt style={muted}>End-to-end</dt><dd className="text-lg font-semibold">{duration(elapsed)}</dd></div>
      <div><dt style={muted}>Job p50</dt><dd className="text-lg font-semibold">{duration(percentile(finished, .5))}</dd></div>
      <div><dt style={muted}>Job p95</dt><dd className="text-lg font-semibold">{duration(percentile(finished, .95))}</dd></div>
      <div><dt style={muted}>Submission p50 / p95</dt><dd className="font-semibold">{duration(percentile(submissions, .5))} / {duration(percentile(submissions, .95))}</dd></div>
    </dl>
    <details style={muted}>
      <summary>Browser timings · {countNoun(submissions.length, "receipt")} · {countNoun(finished.length, "terminal job")}</summary>
      <p>Job time includes queueing, retries and polling until the browser sees a final state.
        End-to-end includes rejections and stays blank until every outcome is known.
        Percentiles use nearest rank.</p>
    </details>
    <div className="overflow-x-auto">
      <Table>
        <TableHeader><TableRow>
          <TableHead>Copy</TableHead><TableHead>Status</TableHead><TableHead>Worker</TableHead><TableHead>Verified samples {plan?.unit}</TableHead>
          <TableHead>Submit</TableHead><TableHead>Job time</TableHead><TableHead>Job</TableHead>
        </TableRow></TableHeader>
        <TableBody>{rows.map(({ copy, job, status, values }, i) => <TableRow key={copy.requestId}>
          <TableCell>{i + 1}</TableCell>
          <TableCell>{status}</TableCell>
          <TableCell>{job?.worker?.slice(0, 10) ?? "—"}</TableCell>
          <TableCell>{job?.withheld || !plan ? "Withheld" : values?.join(" · ") ?? "—"}</TableCell>
          <TableCell>{duration(copy.receipt && copy.receipt.at - copy.sent)}</TableCell>
          <TableCell>{duration(copy.finished === undefined ? undefined : copy.finished - copy.sent)}</TableCell>
          <TableCell>{job ? <Button variant="secondary" aria-label={`Inspect copy ${i + 1} in job details`}
            onClick={() => select(job.id)}>{job.id.slice(0, 8)}</Button> : "—"}</TableCell>
        </TableRow>)}</TableBody>
      </Table>
    </div>
    {rows.map(({ copy, job }, i) => !job && copy.error && <p key={copy.requestId} role="alert">
      Copy {i + 1} · {copy.error.message}
    </p>)}
    <details>
      <summary>Request IDs and job IDs</summary>
      <ol className="grid gap-1 mt-2">{rows.map(({ copy, job }, i) => <li key={copy.requestId} className="break-all">
        {i + 1} · <code>{copy.requestId}</code> → <code>{job?.id ?? copy.receipt?.id ?? "No receipt"}</code>
      </li>)}</ol>
    </details>
  </div>;
}

export function LoadValidation({ board, validation, settings, busy, select }: {
  board: Board; validation: ReturnType<typeof useLoadValidation>; settings: Settings; busy: boolean; select: (id: string) => void;
}) {
  const [size, setSize] = useState(2);
  const { batch, tracking, submitting, start, url } = validation;
  if (!localApi(url)) return null;
  const { samples, seconds, retries } = settings;
  const first = size * samples;
  const maximum = first * (1 + retries);
  const plan = board.plans.find(p => p.id === settings.plan);
  const valid = Number.isInteger(samples) && samples >= 1 && samples <= 5 &&
    Number.isInteger(seconds) && seconds >= 10 + (samples - 1) * board.interval && seconds <= 90 &&
    Number.isInteger(retries) && retries >= 0 && retries <= 3;
  const short = board.used + first > board.hourly;
  const blocked = busy || tracking || !plan || !valid || short || !board.online || !choices.includes(size);

  return <section className="grid gap-3 min-w-0" aria-label="Local load validation">
    <div className="flex flex-wrap items-center gap-3">
      <h2 className="text-lg font-semibold">Local load validation</h2>
      <Badge variant="secondary">Read only</Badge>
    </div>
    <p style={muted}>Compare the same metric across concurrent jobs. Switching connections clears the report.</p>
    <div className="flex flex-wrap items-end gap-3">
      <div className="grid gap-1">
        <span>Concurrent copies</span>
        <SelectField aria-label="Concurrent copies" value={String(size)} disabled={busy || tracking}
          onChange={e => setSize(Number(e.target.value))}>
          {choices.map(n => <option key={n} value={String(n)}>{n}</option>)}
        </SelectField>
      </div>
      <Button disabled={blocked} onClick={() => { if (!blocked) void start(settings, size); }}>
        {submitting ? "Submitting copies…" : tracking ? "Validating…" : "Run load validation"}
      </Button>
      <span>{countNoun(first, "initial read")}{retries > 0 && " · " + formatCount(maximum) + " maximum with retries"}
        {board.unit_micros > 0 && " · Up to $" + formatPreciseNumber(maximum * board.unit_micros / 1000000, { maximumFractionDigits: 6 })}</span>
    </div>
    {!board.online && <p role="status">Wait for an online worker before starting validation.</p>}
    {short && <p role="alert">Only {Math.max(0, board.hourly - board.used)} hourly reads remain. Reduce copies or samples.</p>}
    {batch && <Report batch={batch} board={board} select={select} />}
  </section>;
}

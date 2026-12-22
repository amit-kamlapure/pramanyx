"use client";

import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { countNoun, formatCount, formatPreciseNumber, formatTimestamp } from "@/lib/format";
import { request } from "./workerClient";

type Stage = {
  identities: number; dormant: number; state_bytes: number; broker_ms: number; wakes: number; processes: number[]; peak: string;
  p50_ms: number; p95_ms: number; cpu_ms: number; wall_ms: number;
  actions: number; duplicates: number; suppressed: number; blocked: number;
};
type Report = {
  source: string; at: number; reads: number; spent_micros: number | null;
  claim_s: number | null; finish_s: number; rows: Stage[];
};

const muted = { color: "var(--t2)" };
const milliseconds = (ms: number) => formatPreciseNumber(ms, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function Measurements({ title, headers, data, note }: {
  title: string; headers: string[]; data: string[][]; note: string;
}) {
  return <section aria-label={title} className="grid gap-2 min-w-0">
    <h3 className="font-semibold">{title}</h3>
    <div className="overflow-x-auto">
      <Table>
        <TableHeader><TableRow>{headers.map(label =>
          <TableHead key={label} className="num">{label}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{data.map(row => <TableRow key={row[0]}>
          {row.map((value, i) => <TableCell key={headers[i]} className="num">
            {i === 0 ? <strong>{value}</strong> : value}
          </TableCell>)}
        </TableRow>)}</TableBody>
      </Table>
    </div>
    <p style={muted}>{note}</p>
  </section>;
}

function Results({ report }: { report: Report }) {
  const { rows, spent_micros } = report;
  if (rows.some(r => r.dormant == null)) return <p role="status">Earlier report lacks dormant counts. Run a new trial.</p>;
  const passed = rows.length === 4 && rows.every(r => r.wakes > 0 && new Set(r.processes).size === 2 &&
    r.dormant + r.wakes === r.identities && r.actions === r.wakes && !r.duplicates && r.blocked === r.wakes && r.suppressed === r.wakes);
  return <>
    <div className="flex flex-wrap items-center gap-2" role="status">
      <Badge variant={passed ? "green" : "destructive"}>{passed ? "All checks passed" : "Check results"}</Badge>
      <span>Saved {formatTimestamp(report.at * 1000)} · Receipt {report.source.slice(0, 12)}</span>
    </div>
    <p>Original job · {countNoun(report.reads, "read")} · {spent_micros === null ? "Unpriced" :
      "$" + formatPreciseNumber(spent_micros / 1e6, { maximumFractionDigits: 6 }) + " estimated"}
      {" · "}{report.claim_s == null ? "First claim unavailable" : report.claim_s + "s to first claim"}
      {" · "}{report.finish_s}s to finish (whole seconds)</p>
    <Measurements title="Wake latency"
      headers={["Initially dormant", "Activated", "Still dormant", "p50 ms", "p95 ms", "Elapsed ms"]}
      data={rows.map(r => [formatCount(r.identities), formatCount(r.wakes), formatCount(r.dormant),
        milliseconds(r.p50_ms), milliseconds(r.p95_ms), milliseconds(r.wall_ms)])}
      note="Wake time runs from batch release to receipt by a worker. Elapsed time includes retries. The largest tier wakes one in 500 IDs per partition. Other tiers wake one in eight." />
    <Measurements title="Retry and isolation checks"
      headers={["Initial IDs", "Sample peak", "Actions", "Retries deduplicated", "Duplicates", "Probes denied"]}
      data={rows.map(r => [formatCount(r.identities), r.peak, formatCount(r.actions), formatCount(r.suppressed),
        formatCount(r.duplicates), formatCount(r.blocked) + " / " + formatCount(r.wakes)])}
      note="Each wake records the peak in memory. The other process retries that action. Each probe tries to read and publish under the same ID in the other partition." />
    <Measurements title="Local resource cost"
      headers={["Initial IDs", "State bytes", "Worker process IDs", "Worker CPU ms", "Broker CPU ms"]}
      data={rows.map(r => [formatCount(r.identities), formatCount(r.state_bytes), r.processes.join(" / "),
        milliseconds(r.cpu_ms), milliseconds(r.broker_ms)])}
      note="State bytes cover only the identity registry. Worker CPU includes startup for both processes. Broker CPU measures the coordinating thread." />
  </>;
}

export function ScaleTrial({ url, source }: { url: string; source: string }) {
  const [report, show] = useState<Report | null>();
  const [pending, wait] = useState(false);
  const [problem, fail] = useState("");
  async function load(run: boolean) {
    wait(true);
    fail("");
    try {
      const next = await request<{ report: Report | null }>(url, run ? {} : undefined);
      show(next.report);
    } catch (error) {
      show(undefined);
      fail((error as Error).message);
    } finally { wait(false); }
  }

  return <section className="grid gap-3 min-w-0 rounded-[var(--r3)] p-4" style={{ background: "var(--bg-1)" }}
    aria-label="Local scale trial" aria-busy={pending}>
    <div className="flex flex-wrap items-center gap-2">
      <h2 className="text-lg font-semibold flex-1">Local scale trial</h2>
      <Button variant="secondary" disabled={pending} onClick={() => void load(false)}>View last trial</Button>
      <Button disabled={pending} onClick={() => void load(true)}>Run scale trial</Button>
    </div>
    <strong>{source}</strong>
    <p style={muted}>Single-host test · Two processes replay saved samples across four groups of local trial IDs.
      The largest group starts with 1,000,000 dormant IDs and wakes 2,000. No new source reads or external writes. Each run replaces this job’s report.</p>
    {pending && <p role="status">Checking trial…</p>}
    {problem && <p role="alert">{problem}</p>}
    {!pending && report === null && <p role="status">No trial saved for this job.</p>}
    {!pending && report && <Results report={report} />}
  </section>;
}

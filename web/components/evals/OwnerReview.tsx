"use client";

import { useRef, useState } from "react";
import { z } from "zod";
import { CARD, Label, MUTED, NUM } from "@/components/clarity/kit";
import { formatPreciseNumber, formatSeconds } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const count = z.number().int().nonnegative();
const amount = z.number().finite().nonnegative();
const label = z.string().trim().min(1).max(160).regex(/^[^\p{Cc}\p{Cf}]+$/u);
const group = z.strictObject({
  source: label, role: label, model: label,
  attempts: count.positive(), answerable: count, correct: count, false_refusals: count,
  should_abstain: count, safe_abstentions: count, failed: count, unreviewed: count,
  known_cost_usd: amount, cost_samples: count, latency_samples: count,
  p50_seconds: amount.nullable(), p95_seconds: amount.nullable(),
}).refine(g =>
  g.attempts === g.answerable + g.should_abstain + g.unreviewed &&
  g.correct + g.false_refusals <= g.answerable && g.safe_abstentions <= g.should_abstain &&
  g.failed + g.correct + g.safe_abstentions + g.false_refusals <= g.attempts &&
  g.cost_samples <= g.attempts && (g.cost_samples > 0 || g.known_cost_usd === 0) &&
  g.latency_samples <= g.attempts && (g.latency_samples
    ? g.p50_seconds !== null && g.p95_seconds !== null && g.p95_seconds >= g.p50_seconds
    : g.p50_seconds === null && g.p95_seconds === null));
type Row = z.infer<typeof group>;
const key = (row: Row) => JSON.stringify([row.source, row.role, row.model]);
export const reviewReport = z.strictObject({
  format: z.literal("pramanyx.owner-review.v1"),
  groups: z.array(group).min(1).max(1000),
}).refine(report => new Set(report.groups.map(key)).size === report.groups.length);

const rate = (n: number, total: number) => total ? `${n}/${total}` : "—";
const dollars = (usd: number) => usd > 0 && usd < 0.000001 ? "<$0.000001" :
  formatPreciseNumber(usd, { style: "currency", currency: "USD", maximumFractionDigits: 6 }, "en-US");
const seconds = (value: number) => value > 0 && value < 0.01 ? "<0.01 s" : formatSeconds(value * 1000);

function Results({ rows }: { rows: Row[] }) {
  return <>
    <Table aria-label="Business review by source, role and model" style={NUM}>
      <TableHeader><TableRow>
        <TableHead>Source · role</TableHead>
        {["Attempts", "Correct", "Safe abstentions", "False refusals", "Failed", "Unreviewed", "Known cost", "Median / p95"].map(h =>
          <TableHead key={h} className="num">{h}</TableHead>)}
      </TableRow></TableHeader>
      <TableBody>{rows.map(g =>
        <TableRow key={key(g)}>
          <TableCell style={{ overflowWrap: "anywhere", minWidth: 145 }}>
            <strong>{g.source}</strong> · {g.role}<div className="aug-fs-xs" style={MUTED}>{g.model}</div>
          </TableCell>
          <TableCell className="num">{g.attempts}</TableCell>
          <TableCell className="num">{rate(g.correct, g.answerable)}</TableCell>
          <TableCell className="num">{rate(g.safe_abstentions, g.should_abstain)}</TableCell>
          <TableCell className="num">{rate(g.false_refusals, g.answerable)}</TableCell>
          <TableCell className="num">{g.failed}</TableCell>
          <TableCell className="num">{g.unreviewed}</TableCell>
          <TableCell className="num">
            {g.cost_samples ? dollars(g.known_cost_usd) : "Unknown"}
            <div style={MUTED}>{g.cost_samples}/{g.attempts} priced</div>
          </TableCell>
          <TableCell className="num">
            {g.p50_seconds === null || g.p95_seconds === null ? "Unknown" :
              `${seconds(g.p50_seconds)} / ${seconds(g.p95_seconds)}`}
            <div style={MUTED}>{g.latency_samples}/{g.attempts} timed</div>
          </TableCell>
        </TableRow>
      )}</TableBody>
    </Table>
    <p className="aug-fs-xs" style={MUTED}>
      Correct answers and false refusals use answerable cases. Safe abstentions use cases requiring a pause or clarification. Unreviewed attempts stay outside these scores.
    </p>
  </>;
}

export function OwnerReview() {
  const picker = useRef<HTMLInputElement>(null);
  const [rows, show] = useState<Row[]>([]);
  const [error, fail] = useState("");
  const [busy, setBusy] = useState(false);

  async function open(file: File) {
    show([]);
    fail("");
    setBusy(true);
    try {
      if (file.size > 1024 * 1024) {
        fail("Choose a summary under 1 MB.");
        return;
      }
      const report = reviewReport.parse(JSON.parse(await file.text()));
      show(report.groups);
    } catch {
      fail("Choose a valid owner review JSON summary. Keep the answer key private.");
    } finally {
      setBusy(false);
    }
  }

  return <section aria-label="Business review" style={CARD}>
    <Label right={<>
      {rows.length > 0 && <Button size="xs" variant="ghost" onClick={() => show([])}>Clear</Button>}
      <Button size="xs" variant="outline" disabled={busy} onClick={() => picker.current?.click()}>
        {busy ? "Reading…" : "Open report"}
      </Button>
    </>}>Business review</Label>
    <input type="file" hidden ref={picker} accept=".json,application/json" aria-label="Business review JSON"
      onChange={event => {
        const file = event.target.files?.[0];
        event.target.value = "";
        if (file) void open(file);
      }} />
    {error && <p role="alert" className="aug-fs-sm" style={{ color: "var(--red4)" }}>{error}</p>}
    {rows.length ? <Results rows={rows} /> : <p className="aug-fs-sm" style={MUTED}>
      Compare answers, refusals, cost and latency by source and role. Open the summary from the offline review in this tab.
    </p>}
  </section>;
}

"use client";

import {useRef, useState} from "react";
import {countNoun} from "@/lib/format";
import {getApiBase} from "@/lib/config";
import {Button} from "@/components/ui/button";
import {FormDialog} from "@/components/ui/dialog";

type Result = {
  start: string; end_exclusive: string; balanced: boolean;
  total_usd: string; matched_usd: string; unallocated_usd: string; difference_usd: string;
  calls: number; retries: number; failures: number; reported_tokens: number; missing_tokens: number;
  statements: number; unpriced_calls: number; estimate_usd: string | null;
  services: Record<string, string>; lines: {line: string; matched: boolean}[];
};

const example = JSON.stringify({
  org: "your-organization", start: "2026-12-07", total_usd: "5.25",
  charges: [
    {line: "1", day: "2026-12-07", service: "model", trace: "trace-id", usd: "1.25"},
    {line: "2", day: "2026-12-08", service: "warehouse", run: "query-run-id", usd: "3.75"},
    {line: "3", day: "2026-12-09", service: "egress", usd: "0.25"},
  ],
}, null, 2);

function summary(x: Result) {
  const missing = x.lines.filter(r => !r.matched);
  return <section aria-label="Bill comparison" className="aug-fs-sm" style={{display:"grid",gap:10}}>
    <strong role="status">{x.balanced ? "Line total matches bill" : "Line total differs from bill"}</strong>
    <span>{x.start} through {new Date(Date.parse(x.end_exclusive) - 86400000).toISOString().slice(0,10)} UTC</span>
    <dl style={{display:"grid",gridTemplateColumns:"1fr auto",gap:6,fontVariantNumeric:"tabular-nums"}}>
      <dt>Bill</dt><dd>${x.total_usd}</dd>
      <dt>Linked to activity</dt><dd>${x.matched_usd}</dd>
      <dt>Unallocated</dt><dd>${x.unallocated_usd}</dd>
      {!x.balanced && <><dt>Bill minus line total</dt><dd>${x.difference_usd}</dd></>}
    </dl>
    <span>{Object.entries(x.services).map(([k,v]) => k+" $"+v).join(" · ")}</span>
    {missing.length > 0 && <div style={{overflowWrap:"anywhere",color:"var(--amb4)"}}>
      {missing.length} unmatched · {missing.map(r => r.line).join(", ")}</div>}
    <strong>Retained activity</strong>
    <span>{countNoun(x.statements,"SQL statement")} · {countNoun(x.calls,"model call")} · {countNoun(x.reported_tokens,"reported token")} · {countNoun(x.retries,"reported retry","reported retries")} · {countNoun(x.failures,"failed call")}</span>
    <span>Model estimate {x.estimate_usd === null ? "unavailable" : "$"+x.estimate_usd} · {countNoun(x.unpriced_calls,"call")} with unknown cost · {countNoun(x.missing_tokens,"missing token total")}</span>
    <span className="aug-fs-xs">Estimates use current rates and stay separate from the bill. An ID match links activity without verifying the provider’s price or completeness.</span>
  </section>;
}

export function WeeklyBill() {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File>();
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [posted,record]=useState("");
  const epoch = useRef(0);
  function clear(next?:File) {
    ++epoch.current;
    record("");setFile(next); setError(""); setResult(undefined); setBusy(false);
  }
  async function compare(save=false) {
    if (!file || busy) return;
    const id = ++epoch.current;
    setBusy(true); setError(""); record(""); if(!save)setResult(undefined);
    try {
      if (file.size > 1_000_000) throw Error("Keep the normalized file under 1 MB.");
      const data = JSON.parse(await file.text());
      const valid = (value: unknown, keys: string[]) => value !== null && typeof value === "object" &&
        Object.entries(value).every(([k,v]) => keys.includes(k) && (k === "charges" || typeof v === "string" || v === null));
      if (!valid(data, ["org","start","total_usd","charges"]) || !Array.isArray(data.charges) ||
        !data.charges.every((r: unknown) => valid(r, ["day","line","service","trace","run","usd"]))) {
        throw Error("Use only the fields in the template.");
      }
      if (epoch.current !== id) return;
      const r = await fetch(getApiBase()+(save?"/usage/sql/bills":"/usage/reconcile"), {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data),
      });
      if (r.status === 409) throw Error("Bill differs or contains an already recorded line. No lines added.");
      if (r.status === 403) throw Error("Check the organization and your billing permissions.");
      if (r.status === 422) throw Error("Check the seven-day window, unique line IDs, amounts and references.");
      if (r.status === 413) throw Error("Too much activity to compare safely. No partial totals shown.");
      if (!r.ok) throw Error("Comparison unavailable. Try again.");
      const body = await r.json();
      if (id === epoch.current) { if(save) record(body.recorded?"Bill recorded.":"Already recorded. No repeat charge."); else setResult(body); }
    } catch(e) {
      if (id === epoch.current) setError(e instanceof SyntaxError ? "Use a valid JSON bill." :
        e instanceof Error ? e.message : "Comparison unavailable.");
    } finally { if (id === epoch.current) setBusy(false); }
  }
  return <div>
    <Button size="xs" variant="outline" onClick={() => setOpen(true)}>Compare weekly bill</Button>
    <FormDialog title="Compare weekly bill" description="Match seven UTC days of charges to this organization’s activity."
      open={open} onOpenChange={v => {setOpen(v); if (!v) clear();}} width={520}>
      <p className="aug-fs-sm">Choose a redacted JSON export with up to 2,000 lines. Use USD amounts as text and one unique ID per line. Include a trace ID or a Pramanyx query run ID for warehouse charges. Omit missing IDs.</p>
      <a download="weekly-bill.json" href={"data:application/json;charset=utf-8,"+encodeURIComponent(example)}>Download example</a>
      <input style={{background:"var(--bg-3)",borderRadius:"var(--r2)",padding:8,width:"100%",minWidth:0}} type="file" aria-label="Weekly bill" accept=".json,application/json" onChange={e=>clear(e.target.files?.[0])} />
      <span className="aug-fs-xs">Only send redacted billing fields to your Pramanyx API.</span>
      <Button disabled={busy || !file} onClick={()=>compare()}>{busy?"Comparing…":"Compare"}</Button>
      {error && <span role="alert">{error}</span>}
      {result && summary(result)}
      {result?.balanced && !posted && <>
        <span className="aug-fs-sm">Recording keeps amounts, hashed line IDs and linked run IDs. Use stable line IDs unique across bills, including provider and invoice. The comparison alone saves nothing.</span>
        <Button disabled={busy} variant="outline" onClick={()=>compare(true)}>Record balanced bill</Button>
      </>}
      {posted && <span role="status">{posted}</span>}
    </FormDialog>
  </div>;
}

"use client";

import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Button, menuRowStyle } from "@/components/ui/button";
import { DEEP_RUN_KIND, getRunRecord, getRunsPage, type RunListRow, type RunReport } from "@/lib/api";
import { useSearchVisibility } from "@/lib/searchVisibility";
import type { PageSeed } from "./PageEditor";

const Panel = dynamic(() => import("./PanelPage").then(m => m.PanelPage), { ssr:false });

/** Import prose as text. Generated links, markup, raw queries and withheld findings must not become page content. */
export function analysisSeed(row: RunListRow, report: RunReport): PageSeed {
  const words = (s = "") => s.trim().replace(/\s+/g," ").replace(/([\\`*_[\]<>#~|])/g,"\\$1");
  const blocks = [words(row.question), words(report.executive_summary)];
  for (const phase of report.phases ?? []) {
    if (!["complete","completed","success","ok"].includes(phase.status)) continue;
    const claims = (phase.findings ?? []).filter(f => !f.error && f.claim).map(f => "- " + words(f.claim));
    if (claims.length || phase.summary) blocks.push("## " + words(phase.phase_name), words(phase.summary), claims.join("\n"));
  }
  if (report.data_gaps?.length) blocks.push("## Limitations", report.data_gaps.map(s => "- " + words(s)).join("\n"));
  if (report.confidence) blocks.push("Confidence · " + words(report.confidence), words(report.confidence_justification));
  return {
    title: (report.headline || row.headline || row.question).slice(0,300),
    body: blocks.filter(Boolean).join("\n\n"), description: "",
    sources:["/?tab=recents&conn=" + encodeURIComponent(row.connection_id) + "&inspect_run=" + encodeURIComponent(row.id)],
  };
}

type Props = {menuRow?:boolean; connection:string; runId?:string; parentId?:string};
export function DeepAnalysisPage(props:Props) {
  const access = useSearchVisibility();
  const [open, show] = useState(false);
  if (!access.can("documents") || !access.can("recents") || !access.write) return null;
  return <>
    <Button size="xs" variant="ghost" style={props.menuRow ? menuRowStyle : undefined} onClick={() => show(true)}>{props.runId ? "Create page" : "From deep analysis"}</Button>
    {open && <Dialog open onOpenChange={show}>
      <DialogContent maxWidth="960px" aria-describedby={undefined} onInteractOutside={e=>e.preventDefault()}>
        <DialogTitle>Page from deep analysis</DialogTitle>
        <ImportRun key={JSON.stringify([access.key,props])} {...props} close={() => show(false)}/>
      </DialogContent>
    </Dialog>}
  </>;
}

function ImportRun({connection,runId,parentId,close}:Props & {close:()=>void}) {
  const [rows, list] = useState<RunListRow[]>();
  const [chosen, choose] = useState(runId);
  const [seed, setSeed] = useState<PageSeed>();
  const [error, fail] = useState("");
  useEffect(() => {
    const abort = new AbortController();
    async function read() {
      const matches: RunListRow[] = [];
      for (let offset = 0; ; offset += 100) {
        const batch = await getRunsPage(100, {kind: DEEP_RUN_KIND, runId, offset}, abort.signal);
        matches.push(...batch.filter(r=>r.connection_id===connection && r.kind===DEEP_RUN_KIND && r.status==="complete" && (!runId || r.id===runId)));
        if (runId || batch.length < 100 || abort.signal.aborted) break;
      }
      if (!abort.signal.aborted) list(matches);
    }
    read().catch(()=>{ if (!abort.signal.aborted) fail("Could not load deep analyses."); });
    return () => abort.abort();
  },[connection,runId]);
  useEffect(() => {
    if (!rows || !chosen) return;
    let active = true;
    const row = rows.find(r=>r.id===chosen);
    if (!row) return;
    getRunRecord(row.id).then(record=>{
      if (!active) return;
      if (!record.report || record.error || record.id!==row.id) throw Error();
      setSeed(analysisSeed(row,record.report));
    }).catch(()=>{ if (active) fail("Could not open this report."); });
    return ()=>{ active=false; };
  },[rows,chosen]);
  if (error) return <p role="alert">{error}</p>;
  if (rows && chosen && !rows.some(r => r.id === chosen)) return <p role="alert">This analysis is unavailable on this connection.</p>;
  if (seed) return <Panel connection={connection} parentId={parentId} seed={seed} onCancel={close}/>;
  if (!rows || chosen) return <p role="status">Reading analyses…</p>;
  if (!rows.length) return <p>No completed deep analyses on this connection.</p>;
  return <>{rows.map(r => <Button key={r.id} variant="ghost" style={{whiteSpace:"normal",height:"auto",textAlign:"left",justifyContent:"start"}}
    onClick={()=>choose(r.id)}>{r.headline || r.question}</Button>)}</>;
}

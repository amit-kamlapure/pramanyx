"use client";

import { useEffect, useState } from "react";
import { getGroups, getMetricCatalogue, materialiseMetric, setMetricOwner, type CatalogueMetric } from "@/lib/api";
import { useExperience } from "@/lib/profiles";
import { askAbout } from "@/lib/askSubject";
import { queryReport, reportMapping, type ReportMapping } from "@/lib/dashboards/queryReport";
import { SelectField } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { FormDialog } from "@/components/ui/dialog";
import { SqlResultTable } from "@/components/AugTable";
import { ReportModules } from "./ReportModules";
import type { QueryAnswer } from "./QueryViewPiece";

type Scope = { connectionId: string; schema?: string };
export function useReportMetrics({ connectionId, schema }: Scope, enabled: boolean) {
  const [catalogue,set] = useState<{scope:string; rows: CatalogueMetric[]; error?:string}>();
  const scope = JSON.stringify([connectionId,schema]);
  useEffect(() => {
    if (!enabled) return;
    let current = true;
    getMetricCatalogue(connectionId,schema).then(c => {
      if (current) set({scope,rows:c.metrics.filter(m=>m.editable || (m.state==="proposed" && !!m.sql))});
    }).catch(() => { if (current) set({scope,rows:[],error:"Could not read the metric catalogue."}); });
    return () => { current=false; };
  }, [scope, connectionId, schema, enabled]);
  return catalogue?.scope === scope ? catalogue : undefined;
}

export const metricKey = (m: CatalogueMetric) => JSON.stringify([m.schema,m.name]);

function Owner({ connectionId, schema, metric }: Scope & {metric:string}) {
  const [open,toggle] = useState(false);
  const [busy,wait] = useState(false);
  const [teams,setTeams] = useState<string[] | null>(null);
  const [error,fail] = useState("");
  const [saved,save] = useState<string>();
  const [draftCreated,markCreated] = useState(false);
  const catalogue = useReportMetrics({connectionId,schema},open);
  const row = catalogue?.rows.find(m=>metricKey(m)===metric);
  useEffect(()=>{
    if (!open) return;
    let current = true;
    getGroups().then(g=>{ if(current) setTeams(g.groups.filter(t=>t.kind==="function").map(t=>t.name)); })
      .catch(()=>{ if(current) fail("Could not read the teams."); });
    return ()=>{current=false;};
  },[open]);
  const assign = async (team:string) => {
    if (!row || busy) return;
    wait(true); fail("");
    let created = draftCreated;
    try {
      const dataset = row.schema || schema;
      if (!row.editable && !created) {
        await materialiseMetric(connectionId,row.name,dataset);
        created = true;
        markCreated(true);
      }
      const updated = await setMetricOwner(row.name,connectionId,team,dataset);
      save(updated.owner ?? ""); toggle(false);
    } catch(e) {
      fail((created ? "The metric draft was saved. Ownership was not confirmed. " : "") +
        (e instanceof Error ? e.message : "Could not assign the metric."));
    }
    finally { wait(false); }
  };
  return <>
    <Button size="xs" variant="secondary" onClick={()=>{fail("");setTeams(null);toggle(true);}}>{saved ? "Owner · " + saved : "Assign owner"}</Button>
    <FormDialog title="Assign owner" open={open} onOpenChange={v=>{if(!busy) toggle(v);}} width={510}>
      {!catalogue ? "Reading the metric…" : !row ? catalogue.error || "This metric is unavailable. Check the selection in Setup." :
        <div className="grid gap-3">
          <strong>{row.label || row.name} · {row.schema}</strong>
          <span>Current owner · {row.owner || "Nobody"}</span>
          <p>Changing this metric’s owner applies everywhere the metric is used.</p>
          {!row.editable && !draftCreated && <p>Choosing a team will also save this proposed metric as a draft.</p>}
          <pre className="aug-fs-xs whitespace-pre-wrap">{row.sql}</pre>
          <div className="flex flex-wrap gap-2">
            {teams?.map((team,i)=><Button key={i} size="sm" disabled={busy || team===row.owner} onClick={()=>void assign(team)}>{team}</Button>)}
            {row.owner && <Button variant="outline" size="sm" disabled={busy} onClick={()=>void assign("")}>Nobody</Button>}
            {!teams?.length && !error && <span>{teams ? "No teams available." : "Reading teams…"}</span>}
          </div>
        </div>}
      {error && <p role="alert">{error}</p>}
    </FormDialog>
  </>;
}

type Props = Scope & { title:string; sql:string; answer: QueryAnswer; mapping: ReportMapping };
type Step = { by:string; cut?:{column:string; value:unknown} };
export function QueryReport(props: Props) {
  const parsed = reportMapping.safeParse(props.mapping);
  if (!parsed.success) return <p role="alert">Check the report fields in Setup.</p>;
  if (props.answer.truncated && parsed.data.kind !== "table") {
    return <p role="status">This query hit its row limit. Aggregate or narrow the SQL before comparing results.</p>;
  }
  return <MeasuredReport key={JSON.stringify([props.connectionId,props.schema,props.sql,parsed.data])}
    {...props} mapping={parsed.data} />;
}

function MeasuredReport({connectionId,schema,answer,sql,title,mapping}:Props) {
  const [steps,set] = useState<Step[]>([]);
  const [selection,select] = useState<unknown>();
  const [sourceOpen,show] = useState(false);
  const {ready,allows} = useExperience();
  const by = steps.at(-1)?.by;
  const cuts = steps.flatMap(s=>s.cut ? [s.cut] : []);
  let result;
  try {
    result = queryReport({...answer,sql,title},mapping,by,cuts);
  } catch(e) {
    return <div role="status">{e instanceof Error ? e.message : "Check the report fields."}
      {!!steps.length && <Button size="xs" onClick={()=>set([])}>Back to report</Button>}</div>;
  }
  const { source, block, figures, detail } = result;
  const used = [mapping.label, mapping.value, mapping.baseline, ...steps.map(s=>s.by)];
  const dims = mapping.dimensions.filter(d => answer.columns.includes(d) && !used.includes(d));
  const scope = cuts.map(c=>c.column+" = "+String(c.value)).join(", ");
  const groups = block.type === "compare" ? source.rows : [];
  const selectedIndex = Math.max(0, groups.findIndex(r=>r[0]===selection));
  const selected = groups[selectedIndex]?.[0];
  const context = [scope,by && "by "+by,title].filter(Boolean).join(" · ");
  return <div className="min-w-0">
    {!!steps.length && <div className="flex flex-wrap items-center gap-2">
      <Button size="xs" variant="outline" onClick={()=>set([])}>Back to report</Button>
      {steps.length>1 && <Button size="xs" variant="ghost" onClick={()=>set(steps.slice(0,-1))}>Up one level</Button>}
      <span className="aug-fs-sm">{scope}</span>
    </div>}
    <ReportModules blocks={[block]} sources={{data:source}} figures={figures} currency={mapping.unit}
      connectionId={connectionId} schema={schema} onCite={()=>show(true)} drilling="" trails={{}}
      onDrill={()=>{}} onDrillBack={()=>{}} onDecide={()=>{}}
      onAsk={ready && allows("chat") && mapping.ask && sql ? ()=>askAbout({kind:"query",connectionId,noun:["row","rows"],sql,title:context}) : undefined}
      actions={<>
        {!!dims.length && groups.length>1 && <label className="aug-fs-sm flex items-center gap-2">
          Within
          <SelectField aria-label="Drill within" value={String(selectedIndex)}
            onChange={e=>select(groups[Number(e.target.value)][0])}>
            {groups.map((r,i)=><option key={i} value={String(i)}>{String(r[0])}</option>)}
          </SelectField>
        </label>}
        {dims.map(d=><Button key={d} variant="secondary" size="xs" onClick={()=>{
          select(undefined);
          set([...steps,{by:d,cut:selected==null ? undefined : {column:by || mapping.label,value:selected}}]);
        }}>
          By {d.replace(/_/g," ")}{groups.length===1 ? ", within "+String(selected) : ""}
        </Button>)}
        {mapping.metric && ready && allows("record") && <Owner key={mapping.metric} connectionId={connectionId} schema={schema} metric={mapping.metric}/>}
      </>}/>
    {answer.truncated && <p role="status">The query reached its row limit. Only the returned rows are shown.</p>}
    {answer.said?.map((s,i)=><p key={i} className="aug-fs-sm">{s}</p>)}
    <FormDialog title="Report source" open={sourceOpen} onOpenChange={show} width={850}>
      <div className="grid min-w-0 gap-3">
        <strong>{context}</strong><span>{source.note}</span>
        <pre className="aug-fs-xs whitespace-pre-wrap">{sql}</pre>
        <SqlResultTable columns={answer.columns} rows={detail} name={title} columnUnits={answer.units} />
      </div>
    </FormDialog>
  </div>;
}

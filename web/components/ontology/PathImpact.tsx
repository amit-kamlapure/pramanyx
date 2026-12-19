"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { OntologyGraph } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { formatPreciseNumber, formatTimestamp } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";

import { adjacency, JoinSuggestions, type Link } from "./JoinSuggestions";
import { JoinEvidence, type KeyEvidence } from "./JoinEvidence";
type Recipe = { links: Link[]; column: string; metric: string };
type Measure = { id: string; label: string; version: number; unit?: string };
type Stage = { multiple: string; peak: string; matched: string; value_delta?: string | null; once_delta?: string | null; rows: string; dropped: string; extra: string; repeated: string | null; lost: string | null; value: string | null; once: string | null };
type Result = {
  evidence?: KeyEvidence[];
  replayed?: string; compared?: string; engine: string; version: string; versions: {id: string; captured: string}[];
  stages: Stage[]; snapshot: Stage[] | null; groups: number; aggregate: string;
  schedules: string[]; predicate: string;
};

const card = { border: "1px solid var(--b1)", borderRadius: "var(--r2)", padding: 14 };
const subdued = {color:"var(--t2)"};

function num(s: string | null) {
  if (s === null) return "NULL";
  return String(Number(s)) === s ? formatPreciseNumber(Number(s), { maximumSignificantDigits: 17 }) : s;
}

async function request(connection: string, schema: string | undefined, body: object, signal?: AbortSignal) {
  const params = new URLSearchParams({ connection_id: connection });
  if (schema) params.set("schema_name", schema);
  const res = await fetch(getApiBase() + "/ontology/links/simulate?" + params,
    {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body), signal, cache:"no-store"});
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Cannot check this path.");
  return data;
}

export function PathImpact({ graph, connection, schema, schemas=[], initialTables, initialMetric, embedded = false }: {
  embedded?: boolean;
  initialTables?: string[];
  initialMetric?: string;
  schemas?: string[];
  graph: OntologyGraph; connection: string; schema?: string;
}) {
  const names = Object.keys(graph.entities).sort();
  const [additional, chooseSchema] = useState("");
  const [targets, setTargets] = useState<Record<string,Record<string,string>>>({});
  const [compare, setCompare] = useState("");
  const others = schemas.filter(s=>s!==graph.schema_name && s!=="default");
  const columns = (name: string) => targets[name] ? Object.keys(targets[name]) : Object.keys(graph.entities[name]?.properties || {});
  const dataType=(table:string,column:string)=>targets[table]?.[column]||graph.entities[table]?.properties[column]?.data_type||"";
  const [source, setSource] = useState(() => {
    for (const table of initialTables || []) {
      const parts = table.toLowerCase().split(".");
      const last = parts.pop();
      if (parts.length && parts.at(-1) !== graph.schema_name.toLowerCase()) continue;
      const matches = names.filter(n => graph.entities[n].source_tables?.some(t => {
        const physical = t.toLowerCase();
        return physical === table.toLowerCase() || physical === last ||
          physical === graph.schema_name.toLowerCase() + "." + last;
      }));
      if (matches.length === 1) return matches[0];
    }
    return initialTables?.length ? "" : names[0] || "";
  });
  const [links, setLinks] = useState<Link[]>([]);
  const [measure, setMeasure] = useState("rows");
  const pendingMetric = useRef(initialMetric);
  const [options, setOptions] = useState<Measure[]>([]);
  const [recipes, setRecipes] = useState<Recipe[]>([]);
  const [result, setResult] = useState<Result>();
  const [previous, setPrevious] = useState<{ keys: string; stage: Stage }>();
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [once, setOnce] = useState(false);
  const path = useMemo(() => [source, ...links.map(l => l.target)], [source, links]);
  const current = path[path.length - 1];
  const edges = useMemo(() => adjacency(graph), [graph]);
  const available = (edges.get(current) || []).filter(l => !path.includes(l.target));
  const missing = [...names,...Object.keys(targets)].filter(n => !path.includes(n));
  useEffect(() => {
    const control = new AbortController();
    setOptions([]);
    setTargets({});
    setRecipes([]);
    if (source) request(connection, schema, {operation:"options", source, additional_schema:additional}, control.signal)
      .then(data => {
        if (control.signal.aborted) return;
        setTargets(data.targets||{}); setOptions(data.metrics); setRecipes(data.paths || []);
        if (pendingMetric.current && data.metrics.some((m: Measure) => m.id === pendingMetric.current))
          setMeasure("metric:" + pendingMetric.current);
        pendingMetric.current = undefined;
      })
      .catch(e => { if (!control.signal.aborted) setError(e.message); });
    return () => control.abort();
  }, [connection, schema, source, additional]);
  function reset() {
    setResult(undefined);
    setPrevious(undefined);
    setSelected("");
    setCompare("");
    setError("");
    setOnce(false);
  }
  function change(next: Link[]) {
    reset();
    setLinks(next);
  }
  function switchKeys(next: Link[]) {
    change(next);
    const i = next.findIndex((link, j) => link !== links[j]);
    if (i >= 0 && result?.evidence?.length && last) {
      setPrevious({ keys: path[i] + "." + links[i].left + " = " + links[i].target + "." + links[i].right, stage: last });
    }
  }
  async function run(operation: "preview" | "save" | "replay") {
    setBusy(true);
    setError("");
    try {
      const version = operation === "save" ? result?.version : selected;
      const recipe = {links,
        column: measure.startsWith("sum:") ? measure.slice(4) : "",
        metric: measure.startsWith("metric:") ? measure.slice(7) : ""};
      const data: Result = await request(connection, schema, {operation, source, ...recipe, version, additional_schema:additional, compare_version:operation==="replay"?compare:""});
      if (operation === "save") setRecipes(prev => [recipe, ...prev.filter(p =>
        p.column !== recipe.column || p.metric !== recipe.metric || p.links.length !== links.length ||
        p.links.some((l,i) => l.target !== links[i].target || l.left !== links[i].left ||
          l.right !== links[i].right || l.relationship !== links[i].relationship))]);
      if(operation!=="replay") setCompare("");
      if(operation!=="preview") setPrevious(undefined);
      setResult({...data,replayed:version});
      setSelected(operation === "preview" ? data.versions[0]?.id || "" : version || "");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not verify the path.");
      setResult(undefined);
    } finally { setBusy(false); }
  }
  const stages = result?.stages || [];
  const value = (s: Stage) => num(once ? s.once : s.value);
  const different = !!result?.snapshot && result.replayed !== (result.compared||result.version);
  const delta = (s: Stage) => {
    const d = once ? s.once_delta : s.value_delta;
    return d == null ? "—" : (d === "0" || d.startsWith("-") ? "" : "+") + num(d);
  };
  const last = stages[stages.length-1];
  const firstChange = stages.findIndex(s => s.dropped !== "0" || s.extra !== "0");
  const metric = options.find(m => measure === "metric:" + m.id);
  const connected = result?.versions.some(v => v.id === result.version);
  if (!names.length || (names.length < 2 && !others.length)) return <p>Build an ontology with at least two entities to simulate a join.</p>;
  return <div className="flex-1 overflow-auto p-4 aug-fs-sm" style={{fontVariantNumeric:"tabular-nums"}}>
    <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
      {!embedded && <h2 className="aug-fs-h2 font-semibold">Relationship impact</h2>}
      <span style={subdued}>Read only · {schema || graph.schema_name} · Up to 4 joins</span>
    </div>
    {initialMetric && measure !== "metric:" + initialMetric && !pendingMetric.current &&
      <p role="status">The selected measure differs from the original answer.</p>}
    {initialTables?.length && !source ? <p role="status">Select the source entity for {initialTables.join(", ")}.</p> : null}
    <div className="flex flex-wrap items-start gap-4">
      <fieldset disabled={busy} className="grid gap-3 min-w-0" style={{...card, flex:"1 1 240px"}}>
        <label className="grid gap-1">Start from
          <SelectField aria-label="Source entity" value={source} onChange={e => {
            pendingMetric.current = undefined; setSource(e.target.value); setMeasure("rows"); change([]);
          }}>{!source && <option value="">Select the source entity</option>}{names.map(n => <option key={n} value={n}>{n}</option>)}</SelectField>
        </label>
        {source && <>
        {!!others.length&&<label className="grid gap-1">Include targets from
          <SelectField aria-label="Additional schema" value={additional||"__single"} onChange={e=>{
            const next=e.target.value;chooseSchema(next==="__single"?"":next);setTargets({});change([]);setMeasure("rows");
          }}>
            <option value="__single">Source schema only</option>
            {others.map(n=><option key={n}>{n}</option>)}
          </SelectField></label>}
        {recipes.length > 0 && <SelectField aria-label="Saved paths" value="none" onChange={e=>{
          const recipe = recipes[Number(e.target.value)];
          if (!recipe) return;
          change(recipe.links);
          setMeasure(recipe.metric ? "metric:"+recipe.metric : recipe.column ? "sum:"+recipe.column : "rows");
        }}>
          <option value="none">{"Reuse saved path ("+recipes.length+")"}</option>
          {recipes.map((r,i)=>{
            const label = r.metric ? options.find(m=>m.id===r.metric)?.label : r.column ? "Sum of "+r.column : "Count rows";
            const route = r.links.map(l=>l.target+(l.relationship ? "" : " ("+l.left+" = "+l.right+")")).join(" → ");
            return <option key={i} value={String(i)}>{label+" · "+route}</option>;
          })}
        </SelectField>}
        <label className="grid gap-1">Measure
          <SelectField aria-label="Impact measure" value={measure} onChange={e => {reset();setMeasure(e.target.value);}}>
            <option value="rows">Count rows</option>
            {options.map(m => <option key={m.id} value={"metric:"+m.id}>{m.label + " · approved v" + m.version}</option>)}
            {columns(source).filter(c => /^(?:u?(?:big|huge|small|tiny|medium)?int|numeric|decimal|float|double|real|number|money)/i.test(graph.entities[source].properties[c].data_type))
              .map(c => <option key={c} value={"sum:"+c}>{"Sum of "+c}</option>)}
          </SelectField>
        </label>
        {links.map((l,i) => <div key={i} className="grid gap-1 pt-2" style={{borderTop:"1px solid var(--b1)"}}>
          <div className="flex items-center justify-between gap-1">
            <strong>{i+1} · {path[i]} → {l.target}</strong>
            <Button size="xs" variant="ghost" aria-label={"Remove from step "+(i+1)} onClick={()=>change(links.slice(0,i))}>Remove</Button>
          </div>
          {l.relationship ? <span style={subdued}>{l.left} = {l.right}</span> : <>
            <span style={subdued}>Proposed keys · simulation only</span>
            {dataType(path[i],l.left)&&dataType(l.target,l.right)&&
              <span style={{color:dataType(path[i],l.left)!==dataType(l.target,l.right)?"var(--amb4)":"var(--t2)"}}>
                {dataType(path[i],l.left)} → {dataType(l.target,l.right)}
                {dataType(path[i],l.left)!==dataType(l.target,l.right)&&" · Check key compatibility"}
              </span>}
            {(["left","right"] as const).map(side => <SelectField key={side} aria-label={"Join "+(i+1)+" "+side}
              value={l[side]} onChange={e=>change(links.map((x,k)=>i===k?{...l,[side]:e.target.value}:x))}>
              {columns(side==="left"?path[i]:l.target).map(c=><option key={c} value={c}>{c}</option>)}
            </SelectField>)}
          </>}
        </div>)}
        {links.length < 4 && missing.length > 0 && <label className="grid gap-1">Join from {current}
          <SelectField aria-label="Next relationship" value="none" onChange={e=>{
            const id=e.target.value;
            if (id === "none") return;
            const target=id.slice(4);
            const link = id.startsWith("new:") ? {target, relationship:"",left:columns(current)[0],right:columns(target)[0]}
              : available.find(l=>l.relationship===id.slice(4));
            if (link) change([...links,link]);
          }}>
            <option value="none">Choose a relationship…</option>
            {available.map(l=><option key={l.relationship} value={"rel:"+l.relationship}>{l.target+" · "+l.left+" = "+l.right}</option>)}
            {missing.map(n=><option key={n} value={"new:"+n}>{"Try other keys · "+n}</option>)}
          </SelectField>
        </label>}
        <Button disabled={busy||!links.length||links.some(l=>!l.left||!l.right)} onClick={()=>run("preview")}>{busy?"Checking…":"Simulate impact"}</Button>
        </>}
      </fieldset>
      <div hidden={!source} className="grid gap-3 min-w-0" style={{flex:"3 1 440px"}}>
        {error && <div role="alert" style={{color:"var(--red5)"}}>{error}</div>}
        <div style={card}>
          <div className="flex flex-wrap gap-2 items-center" aria-label="Join path">
            {path.map((n,i)=><div key={n} className="flex gap-2 items-center">
              {i>0 && <span style={subdued}>→</span>}
              <div className="px-2 py-1" style={{background:"var(--bg-2)",borderRadius:"var(--r2)"}}>
                <strong>{n}</strong>
                {stages[i] && <div className="aug-fs-xs" style={subdued}>{num(stages[i].rows)} rows</div>}
              </div>
            </div>)}
          </div>
          {!result && <p className="mt-4" style={subdued}>Choose a destination or add a join. Simulate to see which rows repeat or drop.</p>}
          {result && <>
            <div className="flex flex-wrap gap-3 mt-4 justify-between items-center">
              <div><span style={subdued}>{metric?.label || result.aggregate}</span>
                {last.extra !== "0" ? (
                  <dl aria-label="Repeated rows" className="flex flex-wrap gap-x-6 gap-y-2 mt-1">
                    <div>
                      <dt style={subdued}>Once per matched source</dt>
                      <dd className="aug-fs-h2 font-semibold">{num(last.once)} {metric?.unit}</dd>
                    </div>
                    <div>
                      <dt style={{color:"var(--amb4)"}}>All matches · includes repeats</dt>
                      <dd className="aug-fs-h2 font-semibold">{num(last.value)} {metric?.unit}</dd>
                    </div>
                  </dl>
                ) : <div className="aug-fs-h2 font-semibold">{value(stages[0])} → {value(last)} {metric?.unit}</div>}
              </div>
              <Button variant="outline" size="xs" aria-pressed={once} onClick={()=>setOnce(!once)}>
                {once?"Show all matches":"Count each source once"}
              </Button>
            </div>
            <p role="status" className="my-2" style={subdued}>
              {stages[0].rows === "0" ? "No source rows matched this measure." :
                last.rows === "0" ? "No rows matched through " + path[stages.findIndex(s => s.rows === "0")] + ". All source rows dropped." :
                once ? "Each matching source row contributes once. Unmatched rows still drop." :
                firstChange > 0 ? <strong style={{color:"var(--amb4)"}}>
                  First change at {path[firstChange]}. Final impact · Repeated {num(last.repeated)} · Dropped {num(last.lost)}
                </strong> : "Every step preserves the source rows."}
            </p>
            {last.multiple != null && <p className="my-2">
              {num(last.matched)} of {num(stages[0].rows)} source rows matched · {num(last.multiple)} matched more than once · Peak {num(last.peak)} matches per source row
            </p>}
            {previous && <p className="my-2" style={subdued}>
              Previous simulation with {previous.keys} · {num(previous.stage.matched)} source rows matched · Final value {value(previous.stage)}
            </p>}
            <div className="overflow-auto">
              <table className="w-full text-right" aria-label="Impact by relationship">
                <thead><tr>{["Through","Dropped","Extra",...(different ? ["Saved",result.compared?"Compared":"Live","Change"] : ["Value"])].map((n,i)=><th key={n} className={i?"py-2":"text-left"}>{n}</th>)}</tr></thead>
                <tbody>{stages.map((s,i)=><tr key={i} style={{borderTop:"1px solid var(--b1)"}}>
                  <th className="py-2 text-left font-normal">{path[i]}</th>
                  <td>{num(s.dropped)}</td><td>{num(s.extra)}</td>
                  {different && result.snapshot && <td>{value(result.snapshot[i])}</td>}
                  <td className="font-semibold">{value(s)}</td>
                  {different && <td>{delta(s)}</td>}
                </tr>)}</tbody>
              </table>
            </div>
            <div className="aug-fs-xs mt-2" style={subdued}>Dropped and extra rows are cumulative against {source}.</div>
            {!!result.predicate && <div className="mt-2">{result.predicate}</div>}
            {!!result.schedules.length && <div className="mt-2">Related schedules · {result.schedules.join(", ")}</div>}
          </>}
        </div>
        {!!links.length && <div style={card}>
          <JoinEvidence graph={graph} path={path} links={links} edges={edges} evidence={result?.evidence} change={switchKeys} busy={busy} />
        </div>}
        {links.length < 4 && available.length > 0 && <fieldset style={card} disabled={busy}>
          <JoinSuggestions key={JSON.stringify([connection,schema,additional,path])} graph={graph} edges={edges} path={path} incoming={links.at(-1)?.right}
            apply={steps => change([...links,...steps])} />
        </fieldset>}
        {result && <section style={card} className="grid gap-2" aria-label="Warehouse snapshots">
          <div className="flex justify-between gap-2 items-center">
            <strong>Snapshots · {result.versions.length}</strong>
            {result.compared?<strong>Historical comparison</strong>:connected?<span className="aug-tag aug-tag-gray">Current version saved</span>:
              <Button size="xs" variant="outline" disabled={busy} onClick={()=>run("save")}>Save snapshot</Button>}
          </div>
          <p style={subdued}>Encrypted match counts and measure totals for this path. No join keys or raw rows.</p>
          {result.versions.length>0 && <div className="flex flex-wrap items-center gap-2">
            <SelectField disabled={busy} aria-label="Saved snapshot" value={selected} onChange={e=>{setSelected(e.target.value);setCompare("");}}>
              {result.versions.map(v=><option key={v.id} value={v.id}>{formatTimestamp(v.captured)+" · "+v.id.slice(0,10)}</option>)}
            </SelectField>
            {result.versions.length>1 && <SelectField disabled={busy} aria-label="Compare against" value={compare||"live"}
              onChange={e=>setCompare(e.target.value==="live"?"":e.target.value)}>
              <option value="live">Live data</option>
              {result.versions.filter(v=>v.id!==selected).map(v=><option key={v.id} value={v.id}>{formatTimestamp(v.captured)+" · "+v.id.slice(0,10)}</option>)}
            </SelectField>}
            <Button size="xs" disabled={busy} onClick={()=>run("replay")}>{compare?"Compare snapshots":"Replay vs live"}</Button>
          </div>}
          {result.snapshot && <div role="status">
            <strong>{result.compared?"Saved "+result.replayed?.slice(0,10)+" → "+result.compared.slice(0,10):result.replayed===result.version?"Snapshot matches live":"Source distribution changed"}</strong>
            <div>{different ? <>Source {delta(stages[0])} · After joins {delta(last)}</> :
              <>Saved {value(result.snapshot[path.length-1])} · Live {value(last)}</>}</div>
          </div>}
        </section>}
      </div>
    </div>
  </div>;
}

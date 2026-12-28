"use client";

import { CostBreakdown, type RunCost } from "@/components/SqlCost";
import { Loading } from "@/components/ui/states";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Icon } from "@/components/ui/icon";
import { getApiBase } from "@/lib/config";
import { formatCount, formatDateTime, formatPreciseNumber } from "@/lib/format";
import { useOpenInQuery } from "@/lib/openInQuery";
import { HowCalculated, type Calculation } from "./Calculation";
import { QueryGraph } from "./QueryGraph";
import css from "./QueryHistory.module.css";

import { bytes, duration, type Operator, type Profile } from "./profileFormat";

type Run = {
  run_cost?:RunCost;
  calculation?:Calculation; schema_name?:string; engine?:string; bound?:number; id: string; sql: string; written: string; finished: string; source: string;
  status: string; ms: number; rows: number; available: boolean; profile?: Profile;
};
type Page = {after?:string; items: Run[]; withheld: boolean; more: boolean};
const source = (label: string) => label === "query_workbench" ? "SQL Editor" : label === "query_builder" ? "Visual builder" : label || "Other";

function useRuns(conn: string, params: string, refresh: number, active = true) {
  const key = conn + "?" + params + "&" + refresh;
  const [state, set] = useState<{key: string; page?: Page; error?: string}>();
  useEffect(() => {
    const controller = new AbortController();
    if (!conn || !active)return;
    const load = async () => {
      try {
        const post = params.startsWith("{");
        const res = await fetch(getApiBase() + "/query/history/" + encodeURIComponent(conn) + (post ? "" : "?" + params),
          { ...(post ? {method:"POST", headers:{"Content-Type":"application/json"}, body:params} : {}), cache:"no-store", signal:controller.signal });
        const data = await res.json();
        if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Query history unavailable.");
        if (!controller.signal.aborted) set({key, page:data});
      } catch (e) {
        if (!controller.signal.aborted) set({key, error:(e as Error).message});
      }
    };
    const timer = setTimeout(load,params.startsWith("{") && JSON.parse(params).search ? 200 : 0);
    return () => {clearTimeout(timer);controller.abort();};
  },[conn, key, params, active]);
  return state?.key === key ? state : undefined;
}

const count = (value?:number)=>value==null?"Unavailable":formatCount(value);

function Compare({conn,id,run}:{conn:string;id:string;run:Run}) {
  const state = useRuns(conn,"run_id="+encodeURIComponent(id),0);
  const base = state?.page?.items[0];
  if (!base) return <p role="status">{state?.error || (state ? "Baseline unavailable." : "Loading comparison…")}</p>;
  const p=base.profile, q=run.profile;
  if (!p || !q || p.engine!==q.engine || base.schema_name!==run.schema_name ||
      base.bound!==0 || run.bound!==0 || !base.sql || !run.sql)
    return <p>Comparison needs the same engine, known schema context and unbound statements.</p>;
  const cache = (v:Profile)=>v.cache==null?"Unknown":v.cache?"Hit":"Miss";
  const volume = (v:Profile)=>v.processed!=null?bytes(v.processed):count(v.scanned);
  const same = base.sql===run.sql;
  return <section>
    <h3>Baseline → selected · {p.engine}</h3>
    <Facts items={[["Finished",formatDateTime(base.finished)+" → "+formatDateTime(run.finished)],
      ["Warehouse cache",cache(p)+" → "+cache(q)],["Output rows",count(base.rows)+" → "+count(run.rows)],
      [p.engine==="BigQuery"?"Processed":"Rows scanned",volume(p)+" → "+volume(q)],
      ...(p.engine==="BigQuery" && q.engine==="BigQuery" && p.outside_stages!=null && q.outside_stages!=null ?
        [["Outside stages",duration(p.outside_stages)+" → "+duration(q.outside_stages)] as [string,string]] : []),
      ["Elapsed",duration(base.ms)+" → "+duration(run.ms)]]}/>
    {same && p.cache===q.cache ? <p>Same SQL · {duration(Math.abs(run.ms-base.ms))} {run.ms===base.ms?"difference":run.ms>base.ms?"slower":"faster"}. Result equivalence is unverified.</p>
      : <p>Different SQL or cache conditions. Review filters and dates before comparing times.</p>}
    {!same && <details><summary>Compare statements</summary><pre className={css.sql}>{base.sql}</pre><pre className={css.sql}>{run.sql}</pre></details>}
  </section>;
}

function Facts({items}: {items: [string,string][]}) {
  return <dl className={css.facts}>{items.map(([name,value]) =>
    <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}

function Cost({profile, pick}: {profile:Profile; pick:(n:Operator)=>void}) {
  const measured = profile.nodes.filter(n => Number.isFinite(n.ms) && n.ms >= 0);
  const largest = measured.reduce<Operator | undefined>((a,n) => !a || n.ms > a.ms ? n : a, undefined);
  const total = measured.reduce((sum,n) => sum+n.ms, 0);
  const stage = profile.engine === "BigQuery";
  return <>
    {largest && total > 0 && <div>
      <Button variant="link" size="xs" onClick={() => pick(largest)}>Largest measured cost · {largest.name}</Button>
      <div>{duration(largest.ms)} · {formatPreciseNumber(100*largest.ms/total,{maximumFractionDigits:1})}% of measured {stage ? "stage time" : "operator time"}</div>
    </div>}
    <p className={css.meta}>Work can overlap. {stage
      ? profile.outside_stages == null ? "Time outside stages unavailable." : "Engine time outside measured stages · "+duration(profile.outside_stages)
      : "Operator timings alone cannot show wall time outside operators."}</p>
  </>;
}

function NativeStatement({id,engine}:{id:string;engine:string}) {
  const [label, setLabel] = useState("Copy ID");
  return <div className={css.meta}>
    <span>{engine === "BigQuery" ? "Job ID" : "Source query ID"}</span>{" "}
    <code style={{overflowWrap:"anywhere"}}>{id}</code>{" "}
    <Button variant="link" size="xs" onClick={async()=>{
      try { await navigator.clipboard.writeText(id); setLabel("Copied"); }
      catch { setLabel("Copy unavailable"); }
    }}>{label}</Button>
  </div>;
}

function Summary({run, show, sql, expanded, pick}: {pick:(n:Operator)=>void; expanded:boolean; run:Run; show:(top:boolean)=>void; sql:()=>void}) {
  const p = run.profile;
  return <>
    <strong className={css.status} data-state={run.status}>{run.status}</strong>
    <div className={css.meta}>{source(run.source)} · {formatDateTime(run.finished)}</div>
    <div className={css.meta}>Pramanyx run · {run.id}</div>
    <pre className={css.snippet}>{run.sql || "Statement withheld"}</pre>
    {run.sql && <Button size="xs" variant="link" onClick={sql}>See query text</Button>}
    <h3>Statement duration · {duration(run.ms)}</h3>
    <div className={css.meta}>Measured by Pramanyx in the connector</div>
    {p && p.latency!=null && <>
      <div className={css.meter}><i style={{width: Math.min(100,100*p.latency/(run.ms || 1))+"%"}} /></div>
      <details><summary>Engine time · {duration(p.latency)}</summary>
        <p className={css.meta}>The statement timer covers execution and fetching in the connector. Operator CPU times may overlap across threads. Network and browser time are excluded.</p>
      </details>
    </>}
    <Facts items={[["Rows returned",formatCount(run.rows)],["Source",source(run.source)]]} />
    {p ? <>
      <h3>{p.engine}{p.cache ? " · Warehouse cache hit" : ""}</h3>
      {p.native_id && <NativeStatement key={p.native_id} id={p.native_id} engine={p.engine}/>}
      <Facts items={[
        ["Driver execute",duration(p.driver)], ["Connector fetch",duration(p.fetch)],
        ["Unattributed",p.latency==null && p.driver==null ? "Unavailable" :
          duration(Math.max(0,run.ms-(p.latency??p.driver??0)-(p.fetch??0)))],
        ["Rows scanned",count(p.scanned)],["CPU time",duration(p.cpu)],
        ["Bytes processed",bytes(p.processed)],["Slot time",duration(p.slots)],
        ["Bytes read",bytes(p.read)],["Bytes written",bytes(p.written)],
        ["Peak buffer memory",bytes(p.peak)],["Peak temp storage",bytes(p.spill)]
      ].filter((pair):pair is [string,string]=>pair[1]!=="Unavailable")} />
      {p.latency==null && <p className={css.meta}>Engine time unavailable.{p.driver!=null && " Driver time includes network and buffering."}</p>}
      {p.fetch==null && <p className={css.meta}>Fetch time was not measured separately.</p>}
      {p.nodes.length ? <>
        <div className={css.meta}>{p.engine} reported {p.engine==="BigQuery"?"execution stages":"physical operators"}</div>
        <Cost profile={p} pick={pick}/>
        {p.nodes.every(n=>n.ms!=null) && <p className={css.meta}>Summed {p.engine==="BigQuery"?"stage":"operator"} time · {duration(p.nodes.reduce((t,n)=>t+n.ms,0))}. Work may overlap.</p>}
        <Button variant="secondary" onClick={()=>show(true)}>{p.engine==="BigQuery"?"Rank stages":"Longest operations"}</Button>
        {!expanded && <Button className={css.viewProfile} onClick={()=>show(false)}><Icon name="graph" /> View query profile</Button>}
      </> : <p className={css.meta}>{p.cache ? "No execution stages for this cache hit." : p.engine==="PostgreSQL" ? "Physical stages unavailable. The PostgreSQL driver reports timings only." : "Physical stages unavailable for this run."}</p>}
    </> : <p className={css.meta}>{run.engine && !/duckdb|postgres|bigquery/i.test(run.engine) ?
      "Operator capture is unavailable for this connector." : "No operator profile was retained for this run."} Opening history never re-executes SQL.</p>}
  </>;
}

function family(name:string) {
  if (/JOIN|CROSS_PRODUCT/.test(name)) return "Join";
  if (/GROUP_BY|AGGREGATE/.test(name)) return "Aggregate";
  if (/SCAN/.test(name)) return "Scan";
  if (/SORT|ORDER_BY|TOP_N/.test(name)) return "Sort";
  return name.slice(0,1).toUpperCase()+name.slice(1).replaceAll("_", " ").toLowerCase();
}

function Ranking({nodes,pick,stage}:{stage:boolean;nodes:Operator[];pick:(op:Operator)=>void}) {
  const [group, setGroup] = useState("");
  const timed = nodes.some(n=>n.ms!=null);
  const [metric, setMetric] = useState<"ms"|"rows"|"bytes"|"peak">(timed?"ms":"rows");
  const groups = new Map<string,{count:number;ms:number}>();
  let total = 0;
  for (const n of nodes) {
    const key = family(n.name);
    if(n.ms==null) continue;
    const g = groups.get(key) || {count:0,ms:0};
    groups.set(key,{count:g.count+1,ms:g.ms+n.ms});
    total += n.ms;
  }
  const value = (n:Operator)=>n[metric] ?? 0;
  const ranked = nodes.filter(n=>n[metric]!=null && (!group || family(n.name)===group)).sort((a,b)=>value(b)-value(a));
  return <>
    {timed && <>
    <h3>Time by {stage?"stage":"operator type"}</h3>
    <p className={css.meta}>Share of measured time. Work can overlap across threads. Select a {stage?"stage":"type"} to filter.</p>
    <div className={css.ranks}>
      {[...groups].sort((a,b)=>b[1].ms-a[1].ms).map(([name,g])=>
        <Button key={name} variant={group===name?"secondary":"ghost"} aria-pressed={group===name}
          className={css.rank} onClick={()=>setGroup(group===name?"":name)}>
          <span>{name} ({g.count})</span>
          <strong>{duration(g.ms)} · {total ? (g.ms/total*100).toFixed(1)+"%" : "—"}</strong>
          <span className={css.meter}><i style={{width:100*g.ms/(total||1)+"%"}}/></span>
        </Button>)}
    </div>
    </>}
    <div className={css.row}>
      <strong>{group ||  (stage?"All stages":"All operators")} · {ranked.length}</strong>
      <SelectField aria-label={stage?"Rank stages by":"Rank operators by"} value={metric} onChange={e=>setMetric(e.target.value as typeof metric)}>
        {timed && <option value="ms">Time spent</option>}{nodes.some(n=>n.rows!=null) && <option value="rows">Rows out</option>}{nodes.some(n=>n.bytes!=null) && <option value="bytes">Output size</option>}
        {nodes.some(n=>n.peak!=null) && <option value="peak">Memory peak</option>}
      </SelectField>
    </div>
    <div className={css.ranks}>
      {ranked.map(n=><Button key={n.id} variant="ghost" className={css.rank} onClick={()=>pick(n)}>
        <span>#{n.id} {n.name}</span>
        <strong>{metric==="ms" ? duration(n.ms) : metric==="rows" ? formatCount(n.rows) : bytes(n[metric])}</strong>
        <span className={css.meter}><i style={{width:100*value(n)/(value(ranked[0]) || 1)+"%"}}/></span>
      </Button>)}
    </div>
  </>;
}

function RunPanel({conn, id, close, refresh, baseline, pin, editor}: {baseline?:string;pin?:(id:string)=>void;editor?:boolean;conn:string;id:string;close:()=>void;refresh:number}) {
  const [tab, setTab] = useState("Details");
  const [expanded, expand] = useState(!!editor);
  const openSql = useOpenInQuery();
  const [selected, select] = useState<Operator>();
  const [focus, jump] = useState<{id:number}>();
  const [copied, copy] = useState("");
  const [linkLabel, label] = useState("Copy link");
  const state = useRuns(conn, "run_id="+encodeURIComponent(id), refresh);
  const run = state?.page?.items[0];
  if (!run) return <aside className={css.aside}><Button onClick={close}>{editor?"Back to results":"Back to history"}</Button>
    <p role="status">{state?.error || (state ? "Query unavailable." : "Loading run…")}</p></aside>;
  const p = run.profile?.nodes.length ? run.profile : undefined;
  const top = p?.engine==="BigQuery"?"Top stages":"Top operators";
  const item = p?.engine==="BigQuery"?"Stage":"Operator";
  const open = (rank:boolean) => { expand(true); setTab(rank ? top : "Details"); };
  const choose = (n:Operator) => {select(n); setTab(item);};

  const focusNode = (n:Operator) => {expand(true);choose(n);jump({id:n.id});};
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(run,null,2)], {type:"application/json"}));
    const a = document.createElement("a");
    a.href = url; a.download = "query-"+id+".json"; a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  const details = <aside className={css.aside}>
    <div className={css.row}>
      <Button size="xs" variant="ghost" onClick={close}>{editor?"Back to results":"Back to history"}</Button>
      <Button size="xs" variant="ghost" onClick={async()=>{
        const url = new URL(window.location.pathname,window.location.origin);
        url.search = new URLSearchParams({tab:"query-history",conn,run:id}).toString();
        try {await navigator.clipboard.writeText(url.href);label("Link copied");}
        catch {label("Copy unavailable");}
      }}>{linkLabel}</Button>
      <Button size="xs" variant="ghost" onClick={download}><Icon name="download" /> JSON</Button>
    </div>
    <div className={css.row}>{["Details", ...(p ? [top] : []), ...(run.sql ? ["SQL"] : []), ...(selected ? [item] : [])].map(k =>
      <Button key={k} size="xs" variant={tab===k?"secondary":"ghost"} aria-pressed={tab===k} onClick={()=>setTab(k)}>{k}</Button>)}</div>
    {openSql && run.sql && <Button size="xs" variant="secondary" onClick={()=>{
      if(editor)close();
      openSql({mode:"sql",connId:conn,schemaName:run.schema_name??"",sql:run.written||run.sql,name:"History"});
    }}>Open SQL in new tab</Button>}
    {run.schema_name && <span className={css.meta}>Schema · {run.schema_name}</span>}
    {pin && run.profile && <Button variant="link" size="xs" onClick={()=>pin(baseline?"":run.id)}>{baseline?"Clear comparison":"Set as comparison baseline"}</Button>}
    {baseline && baseline!==id && <Compare conn={conn} run={run} id={baseline}/>}
    {tab==="Details" && run.run_cost && <CostBreakdown data={run.run_cost}/>}
    {tab==="Details" && run.calculation && <HowCalculated manual conn={conn} facts={run.calculation}/>}
    {tab==="Details" && <Summary pick={focusNode} expanded={expanded} run={run} sql={()=>setTab("SQL")} show={open}/>}
    {tab==="SQL" && <>
      <h3>Executed SQL</h3><pre className={css.sql}>{run.sql}</pre>
      <Button variant="secondary" onClick={async()=>{try {await navigator.clipboard.writeText(run.sql);copy("Copied");}catch{copy("Copy unavailable");}}}>{copied || "Copy SQL"}</Button>
      {run.written && run.written!==run.sql && <><h3>As written</h3><pre className={css.sql}>{run.written}</pre></>}
    </>}
    {tab===top && p && <Ranking stage={p.engine==="BigQuery"} nodes={p.nodes} pick={focusNode}/>}
    {tab===item && selected && <>
      <h3>#{selected.id} · {selected.name}</h3>
      <Facts items={[["Time spent",duration(selected.ms)],["Rows out",count(selected.rows)],
        [p?.engine==="BigQuery"?"Rows read":"Rows scanned",count(selected.scanned)],["Output size",bytes(selected.bytes)],
        ["Peak buffer", bytes(selected.peak)], ["Parent",selected.parents?.length ? selected.parents.map(x=>"#"+x).join(", ") : selected.parent!=null ? "#"+selected.parent : "Result"]]} />
      {Object.entries(selected.details).map(([k,v])=><div key={k}><strong>{k}</strong><pre className={css.sql}>{v}</pre></div>)}
    </>}
    {tab!=="Details" && p && !expanded && <Button onClick={()=>expand(true)}>View query profile</Button>}
    {p && expanded && <Button variant="ghost" onClick={()=>expand(false)}>Hide query profile</Button>}
  </aside>;
  return expanded && p ? <div className={css.expanded}>{details}
    <QueryGraph profile={p} selected={selected?.id} choose={choose} focus={focus} />
  </div> : details;
}

export function ResultProfile({conn,id}:{conn:string;id:string}){
  const [open,setOpen]=useState(false);
  const ref=useRef<HTMLDialogElement>(null);
  return <>
    <Button size="xs" variant="link" onClick={()=>{setOpen(true);ref.current?.showModal();}}>View query profile</Button>
    <dialog ref={ref} className={css.modal} aria-label="Query profile" onClose={()=>setOpen(false)}>
      {open && <RunPanel editor conn={conn} id={id} refresh={0} close={()=>ref.current?.close()}/>}
    </dialog>
  </>;
}

export function QueryHistory({conn,connections,onConnectionChange,onReturnToEditor,active=true}: {
  active?:boolean;
  onReturnToEditor?:()=>void;
  conn:string; connections:{id:string;name:string}[]; onConnectionChange:(id:string)=>void;
}) {
  const [id, select] = useState(()=>{
    const params = new URLSearchParams(window.location.search);
    return params.get("conn")===conn ? params.get("run") || "" : "";
  });
  function setId(value:string) {
    select(value);
    const url = new URL(window.location.href);
    if (value) url.searchParams.set("run",value);
    else url.searchParams.delete("run");
    if(value && !id) window.history.pushState({...window.history.state,historyDrawer:value},"",url);
    else window.history.replaceState(window.history.state,"",url);
  }
  function closeDrawer() {
    if (window.history.state?.historyDrawer===id) window.history.back();
    else setId("");
  }
  useEffect(()=>{
    function dismiss(e:KeyboardEvent) {
      if (e.key==="Escape" && !e.defaultPrevented && id && new URLSearchParams(window.location.search).get("run")===id) closeDrawer();
    }
    function restore() {
      const params=new URLSearchParams(window.location.search);
      if(params.get("tab")==="query-history") select(params.get("conn")===conn ? params.get("run")||"" : "");
    }
    window.addEventListener("popstate",restore);
    window.addEventListener("keydown",dismiss);
    return ()=>{window.removeEventListener("popstate",restore);window.removeEventListener("keydown",dismiss);};
  },[id,conn]);
  const [q, search] = useState("");
  const [status, filter] = useState("");
  const [origin, setOrigin] = useState("");
  const [minimum, setMinimum] = useState("");
  const [days, setDays] = useState("");
  const [slow, sort] = useState(false);
  const [baseline,pin] = useState("");
  const [from,setFrom]=useState("");
  const [to,setTo]=useState("");
  const [maximum,setMaximum]=useState("");
  const [refresh, reload] = useState(0);
  const [now,setNow]=useState(Date.now);
  const stamp=(ms:number)=>new Date(ms).toISOString().slice(0,19)+"Z";
  const start = days==="custom" ? (from?stamp(Date.parse(from)):"") : days?stamp(now-Number(days)*86400000):"";
  const end = days==="custom" && to ? stamp(Date.parse(to)+86400000) : "";
  const filters={search:q,source:origin,status,minimum:Math.max(0,Number(minimum)),maximum:maximum?Math.max(0,Number(maximum)):null,start,end,slow};
  const [stack,page]=useState<string[]>([]);
  const result = useRuns(conn,JSON.stringify({...filters,after:stack.at(-1)||""}),refresh,active);
  const visible = result?.page?.items || [];
  const filtered=!!(q||origin||status||minimum||maximum||days);
  const resetPage=()=>page([]);
  const max = Math.max(1,...visible.map(r=>r.ms));
  return <section className={css.page} aria-label="Query History">
      <div className={css.header}>
        {onReturnToEditor && <Button size="xs" variant="ghost" onClick={onReturnToEditor}>Back to SQL Editor</Button>}
        <span className={css.meta}>My runs</span>
        <SelectField aria-label="History connection" value={conn} onChange={e=>{setId("");onConnectionChange(e.target.value);}}>
          {!conn && <option value="">Choose a connection</option>}
          {connections.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
        </SelectField>
        <Button variant="ghost" size="xs" onClick={()=>{setId("");resetPage();setNow(Date.now());reload(n=>n+1);}}><Icon name="refresh" /> Refresh</Button>
      </div>
      <div className={css.body}>
        <div className={css.main}>
          <div className={css.row}>
            <Input type="search" maxLength={1024} aria-label="Search all runs" placeholder="SQL, run ID, source ID or source" value={q} onChange={e=>{resetPage();search(e.target.value);}} />
            <SelectField aria-label="Period" value={days} onChange={e=>{resetPage();setDays(e.target.value);}}>
              <option value="">Any date</option><option value="1">Last day</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="custom">Custom UTC dates</option>
            </SelectField>
            {days==="custom" && <>
              <Input type="date" aria-label="From UTC" value={from} onChange={e=>{resetPage();setFrom(e.target.value);}}/>
              <Input type="date" aria-label="Through UTC" value={to} onChange={e=>{resetPage();setTo(e.target.value);}}/>
            </>}
            <SelectField aria-label="Status" value={status} onChange={e=>{resetPage();filter(e.target.value);}}>
              <option value="">All statuses</option>{["Finished","Failed","Blocked"].map(s=><option key={s}>{s}</option>)}
            </SelectField>
            <SelectField aria-label="Source" value={origin} onChange={e=>{resetPage();setOrigin(e.target.value);}}>
              <option value="">All sources</option>{Array.from(new Set(["query_workbench","query_builder",...visible.map(r=>r.source).filter(Boolean), ...(origin ? [origin] : [])])).map(s=><option key={s} value={s}>{source(s)}</option>)}
            </SelectField>
            <Input type="number" min={0} placeholder="Min ms" aria-label="Minimum duration in ms" value={minimum} onChange={e=>{resetPage();setMinimum(e.target.value);}}/>
            <Input type="number" min={0} placeholder="Max ms" aria-label="Maximum duration in ms" value={maximum} onChange={e=>{resetPage();setMaximum(e.target.value);}}/>
            <Button variant="ghost" size="xs" onClick={()=>{resetPage();setMaximum("");setFrom("");setTo("");search("");filter("");setOrigin("");setMinimum("");setDays("");sort(false);}}>Reset filters</Button>
          </div>
          <p className={css.meta}>Page {stack.length+1} · {visible.length} {visible.length===1?"run":"runs"} · Application cache hits excluded.</p>
          {result?.page?.withheld && <p role="alert">Some statements are withheld by current policy.</p>}
          {!conn ? <p>Select a connection to see your queries.</p> : result?.error ? <p role="alert">{result.error}</p> : !result ? <Loading what="history" /> :
            !visible.length ? <p>{filtered ? "No matching runs." : "No runs recorded here yet. Run a statement in SQL Editor, then refresh."}</p> :
            <div className={css.scroll}><table className={css.table}>
              <thead><tr><th>Query</th><th>Finished</th><th><Button size="xs" variant="ghost" aria-pressed={slow} onClick={()=>{resetPage();sort(!slow);}}>Duration {slow ? "↓" : ""}</Button></th><th>Source</th><th>Rows</th></tr></thead>
              <tbody>{visible.map(r=><tr key={r.id} data-selected={id===r.id} onClick={()=>setId(r.id)}>
                <td><Button variant="link" className={css.pick} onClick={e=>{e.stopPropagation();setId(r.id);}}><span className={css.indicator} data-state={r.status} title={r.status} aria-label={r.status}>
                    {r.status==="Finished" ? "✓" : r.status==="Blocked" ? "−" : "×"}</span>
                  <code>{r.sql || "Withheld"}</code></Button></td>
                <td>{formatDateTime(r.finished)}</td><td><div className={css.timing}><span className={css.meter}><i style={{width:Math.max(1,100*r.ms/max)+"%"}}/></span>{duration(r.ms)}</div></td>
                <td>{source(r.source)}</td><td>{r.status==="Finished" ? formatCount(r.rows) : "—"}</td>
              </tr>)}</tbody>
            </table></div>}
          <div className={css.row}><Button size="xs" variant="secondary" disabled={!stack.length} onClick={()=>{page(stack.slice(0,-1));setId("");}}>Previous</Button>
            <Button size="xs" variant="secondary" disabled={!result?.page?.more} onClick={()=>{page([...stack,result?.page?.after||""]);setId("");}}>Next</Button></div>
        </div>
        {active && id && <RunPanel baseline={baseline} pin={pin} key={id} id={id} conn={conn} refresh={refresh} close={closeDrawer}/>}
      </div>
  </section>;
}

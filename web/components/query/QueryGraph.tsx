"use client";

import { useEffect, useMemo, useState } from "react";
import { Background, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow, ReactFlowProvider,
  useReactFlow, useStore, type Edge, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { formatCount } from "@/lib/format";
import { bytes, duration, type Operator, type Profile } from "./profileFormat";
import css from "./QueryHistory.module.css";

const modes = {ms:"Time spent",rows:"Rows",peak:"Memory peak",bytes:"Output size"};
type Mode = keyof typeof modes;
type Box = Node<{op: Operator; value:string; color:string; fraction:number; active:boolean; hit:boolean}, "operation">;
const pretty = (k:Mode,n:number) => k==="ms" ? duration(n) : k==="rows" ? formatCount(n) :
  bytes(n);
const label = (op:Operator) => op.name.replaceAll("_"," ");
const summary = (op:Operator) => ["Join Type","Conditions","Filters","Groups","Projections","Aggregates","Function","Type"]
  .map(key=>op.details[key]).filter(Boolean).join(" · ");

function Operation({data}: NodeProps<Box>) {
  const level = useStore(s=>s.transform[2]<0.58 ? 0 : s.transform[2]<0.98 ? 1 : 2);
  const {op,active,color,value,fraction,hit} = data;
  const icon = op.name.includes("JOIN") ? "graph" : op.name.includes("FILTER") ? "filter" :
    op.name.includes("SCAN") ? "catalog" : "activity";
  return <div className={css.node} data-active={active} data-hit={hit} data-level={level} style={{background:color}}>
    <Handle type="target" position={Position.Bottom} isConnectable={false} />
    <div className={css.nodeHead}><Icon name={icon} size={level ? 16 : 22}/><strong>{label(op)}</strong><span>#{op.id}</span></div>
    {level===2 && <div className={css.desc}>{summary(op) || (op.rows==null ? "" : formatCount(op.rows)+(op.rows===1?" row out":" rows out"))}</div>}
    {level>0 && <div className={css.timing}><span className={css.meter}><i style={{width:100*fraction+"%"}}/></span><strong>{value}</strong></div>}
    <Handle type="source" position={Position.Top} isConnectable={false} />
  </div>;
}
const nodeTypes = {operation:Operation};

// Allocate a lane per leaf and center the consumer over its input subtrees.
export function layout(ops: Operator[]) {
  const positions = new Map<number,{x:number;y:number}>();
  const children = new Map<number|null,Operator[]>();
  for (const op of ops) {
    const group = children.get(op.parent) || [];
    group.push(op);
    children.set(op.parent,group);
  }
  let next = 0;
  function place(op:Operator,depth:number):number {
    const xs = (children.get(op.id)||[]).map(child=>place(child,depth+1));
    const x = xs.length ? (xs[0]+xs[xs.length-1])/2 : (next++)*340;
    positions.set(op.id,{x,y:depth*174});
    return x;
  }
  for(const root of children.get(null)||[]) place(root,0);
  return positions;
}

type Props = {profile:Profile;selected?:number;choose:(op:Operator)=>void;focus?:{id:number}};
function View({profile,selected,choose,focus}:Props) {
  const [mode,setMode] = useState<Mode>(profile.nodes.some(n=>n.ms!=null)?"ms":"rows");
  const [q,search] = useState("");
  const [cursor,move] = useState(0);
  const {setCenter,fitView} = useReactFlow();
  const ops = profile.nodes;
  const positions = useMemo(()=>layout(ops),[ops]);
  const matches = ops.filter(n=>("#"+n.id+" "+n.name+" "+label(n)+" "+summary(n)).toLowerCase().includes(q.trim().toLowerCase()));
  const matchesIds = new Set(matches.map(n=>n.id));
  const maximum = Math.max(0,...ops.map(n=>n[mode]??0));
  const nodes:Box[] = ops.map(op=>{
    const v = op[mode];
    const fraction = maximum && v ? v/maximum : 0;
    const color = "color-mix(in srgb, var(--accent) "+(fraction*31)+"%,var(--bg-1))";
    return {id:String(op.id), type:"operation", position:positions.get(op.id)!, width:276,height:94,
      ariaLabel:"#"+op.id+" "+label(op)+" · "+duration(op.ms)+" · "+(op.rows==null?"Unavailable":formatCount(op.rows))+(op.rows===1?" row":" rows"),
      data:{op, fraction, color, active:selected===op.id, hit:!!q && matchesIds.has(op.id),
        value:v==null ? "Unavailable" : pretty(mode,v)}};
  });
  const edges:Edge[] = ops.flatMap(n=>(n.parents ?? (n.parent == null ? [] : [n.parent])).map(parent=>{
    const active = parent===selected || n.id===selected;
    const stroke = active ? "var(--accent)" : "var(--t3)";
    return {id:"e"+n.id+"-"+parent,source:String(n.id),target:String(parent),label:n.rows == null || (n.parents?.length ?? 0)>1 ? undefined : formatCount(n.rows)+(n.rows===1?" row":" rows"),
      style:{stroke,strokeWidth:active?2:1.2},labelStyle:{fill:"var(--t2)",fontSize:12},labelBgStyle:{fill:"var(--bg-1)"},
      markerEnd:{type:MarkerType.ArrowClosed,color:stroke}};
  }));
  useEffect(()=>{
    const point = focus && positions.get(focus.id);
    if (point) void setCenter(point.x+138,point.y+47,{zoom:1.15,duration:250});
  },[focus,positions,setCenter]);
  function next(){
    if(!matches.length) return;
    const op=matches[cursor%matches.length];
    move(cursor+1);choose(op);
    const point=positions.get(op.id)!;
    void setCenter(point.x+138,point.y+47,{zoom:1.15,duration:250});
  }
  return <section className={css.graph} aria-label="Physical query profile">
    <div className={css.tools}>
      <div className={css.row}>
        <Input aria-label={profile.engine==="BigQuery"?"Find stages":"Find operators"} type="search" value={q} placeholder={profile.engine==="BigQuery"?"Find stages or #ID":"Find operators or #ID"}
          onChange={e=>{search(e.target.value);move(0);}} onKeyDown={e=>{if(e.key==="Enter") next();}} />
        {q && <Button size="xs" variant="secondary" disabled={!matches.length} onClick={next}>Next · {matches.length}</Button>}
        <Button size="xs" variant="ghost" onClick={()=>void fitView({padding:0.12,duration:250})}>Fit plan</Button>
      </div>
      <div className={css.row}>{(Object.keys(modes) as Mode[]).filter(k=>ops.some(n=>n[k]!=null)).map(k=>
        <Button key={k} variant={k===mode?"secondary":"ghost"} size="xs" aria-pressed={k===mode} onClick={()=>setMode(k)}>{modes[k]}</Button>)}</div>
    </div>
    <div className={css.legend}>{ops.length} {(profile.engine==="BigQuery"?"stage":"operator")+(ops.length===1?"":"s")} · Inputs flow up
       · {pretty(mode,0)} <span/> {pretty(mode,maximum)}
      {profile.peak!=null && !ops.some(n=>n.peak!=null) && " · Only the query peak is reported ("+bytes(profile.peak)+")"}</div>
    <div className={css.canvas}>
      <ReactFlow<Box> nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={{padding:0.12,maxZoom:1.05,minZoom:0.015}}
        minZoom={0.015} maxZoom={2.4} nodesDraggable={false} nodesConnectable={false} deleteKeyCode={null}
        onNodeClick={(_,node)=>choose(node.data.op)} onNodeDoubleClick={(_,node)=>{
          void setCenter(node.position.x+138,node.position.y+47,{zoom:1.2,duration:220});}}
        onSelectionChange={({nodes})=>{if(nodes.length && nodes[0].data.op.id!==selected)choose(nodes[0].data.op);}}
        zoomOnDoubleClick={false}>
        <Background gap={18} color="var(--b1)" />
        <MiniMap pannable zoomable nodeColor={n=>n.data.color as string} nodeStrokeColor="var(--t3)" nodeStrokeWidth={3}
          maskColor="color-mix(in srgb,var(--bg-1) 75%, transparent)" style={{width:140,height:92,background:"var(--bg-2)"}}/>
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  </section>;
}

export function QueryGraph(props:Props) {
  return <ReactFlowProvider><View {...props}/></ReactFlowProvider>;
}

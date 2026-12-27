"use client";

import { HowCalculated } from "@/components/query/Calculation";
import { ResultProfile } from "@/components/query/QueryHistory";
import { Chart } from "@/components/Chart";
import { KeepOnDashboard } from "@/components/dashboards/KeepOnDashboard";
import { Button } from "@/components/ui/button";
import { useExperience } from "@/lib/profiles";
import { formatTimestampWithOffset } from "@/lib/format";
import { Discuss } from "./Discuss";
import { Watch } from "./Watch";
import { BriefingMetric } from "./BriefingMetric";
import { PointAnalysis, usePointSelection } from "./PointAnalysis";
import type { Post } from "./ChannelMessages";
import ui from "./ChannelThread.module.css";

export function SlackAnswer({post, analyze}: {post:Post; analyze?:()=>void}) {
  const {allows,canWrite,canAnalyze} = useExperience();
  const {origin, grid} = post;
  const selection = usePointSelection(grid,origin?.chart?.chart_type);
  if (!origin || post.failed || post.unverified) return null;
  const {chart, breakdown, versions} = origin;
  const revenue=origin.source==="Slack briefing" ? Number(versions?.Revenue) : 0;
  const reads=origin.reads?.filter(r=>r.metric==="revenue" && r.version===revenue)??[];
  const cuts=Object.entries(origin.filters??{}).map(([key,value])=>key+" = "+value);
  return <section className={ui.slackAnswer} aria-label="Saved Slack answer">
    <div className={ui.trace}>
      <strong>{origin.source}</strong>
      {origin.revision && <span>Revision {origin.revision}</span>}
      <time dateTime={origin.at}>{origin.at.endsWith(" UTC") ? origin.at : formatTimestampWithOffset(origin.at)}</time>
    </div>
    {origin.figures.length > 0 && <div className={ui.figures}>
      {origin.figures.map((f,i) => <div key={i}>
        <span>{origin.source==="Slack briefing" ? <BriefingMetric label={f.label}/> : f.label}</span>
        <strong>{f.value}</strong>{f.note && <span>{f.note}</span>}
      </div>)}
    </div>}
    {grid && grid.rows.length > 1 && chart?.chart_type !== "none" &&
      <Chart columns={grid.columns} rows={grid.rows} chartType={chart?.chart_type}
        chartConfig={chart?.chart_config} showLabels={false} heightScale={0.84} onSelect={selection.onSelect} />}
    {grid && <PointAnalysis post={post} grid={grid} {...selection} />}
    {!!breakdown?.length && <details><summary>{origin.focus?.replaceAll("_"," ")} by {origin.drill}</summary>
      <div className={ui.evidence}><table><thead><tr>
        <th>Group</th><th>Selected</th><th>Comparison</th><th>Change</th>
      </tr></thead><tbody>{breakdown.map(r=><tr key={r.label}>
        <td>{r.label}</td><td>{r.value}</td><td>{r.previous}</td><td>{r.change}</td>
      </tr>)}</tbody></table></div></details>}
    {!!revenue && allows("semantic") && <HowCalculated conn={origin.connection} facts={{
      groups:["Daily revenue · UTC",origin.question],filters:cuts.length?cuts:["See the saved scope and metric definition"],
      joins:reads.length ? Array.from(new Set(reads.flatMap(r=>r.paths))) : ["Historical path unavailable"],
      metrics:[{name:"revenue",version:revenue,schema:origin.schema}]
    }}>
      {allows("builder") && reads.map(r=>r.run_id && <div key={r.run_id}>
        <span>{r.start} to {r.stop} (exclusive)</span>
        <ResultProfile conn={origin.connection} id={r.run_id}/>
      </div>)}
    </HowCalculated>}
    {versions && <div className={ui.trace}>{Object.entries(versions).map(([key,v]) =>
      <span key={key}>{key} v{v}</span>)}</div>}
    <div className="flex flex-wrap items-center gap-2">
      {analyze && <Button size="xs" variant="outline" onClick={analyze}>Analyze privately</Button>}
      {post.agent && origin.source==="Slack briefing" && <Watch source={post.id} agent={post.agent}/>}
      {canWrite && canAnalyze && post.agent && <Discuss connection={origin.connection} agent={post.agent} answer={post.id} />}
      {canWrite && canAnalyze && allows("dashboards") && <KeepOnDashboard fromCollab
        question={origin.question} connectionId={origin.connection} schema={origin.schema} runId={origin.run || ""} />}
    </div>
  </section>;
}

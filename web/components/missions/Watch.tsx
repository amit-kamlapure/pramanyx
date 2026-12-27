"use client";

import { Dialog } from "@radix-ui/themes";
import { useContext, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { RecordError, watchThread } from "@/lib/record";
import { formatPreciseNumber, formatTimestampWithOffset } from "@/lib/format";
import { getActiveWorkspace } from "@/lib/workspace";
import { PointAnalysisContext } from "./PointAnalysis";
import ui from "./ChannelThread.module.css";

type Reading = {days:string[];values:string[];metric:string;version:number|string;notes:string[];
  change?:string|null;crossed?:boolean};
type Preview = {reading:Reading;preview:string;analyst:string;filters:Record<string,string>};
type Incident = {id:string;opened_revision:number;last_breach_revision:number;recovered_revision:number|null;
  acknowledged_revision?:number;correction_revision?:number};
type Handoff = {recipient:string|null;offer_revision:number|null;can_accept:boolean};
type Control = {incident_id?:string;correction?:string;recipient?:string;offer_revision?:number;confirmed?:boolean};
type Submit = (action:string,fields:Control)=>Promise<void>;
type Entry = {revision:number;kind:string;actor:string;received:string;reading?:Reading;baseline?:Reading;
  recipient?:string;from_owner?:string;offer_revision?:number;correction?:string;opened_revision?:number;breach_revision?:number;
  decision?:string;due?:string;goal?:string;target?:number;met?:boolean|null;automatic?:boolean;
  attempt?:number;incident?:{id:string;opened_revision:number;transition:"opened"|"continued"|"recovered"};
  binding?:{filters:Record<string,string>};analyst?:string;
  rule?:{direction:string;percent:number;quiet_from?:number|null;quiet_until?:number|null}};
type Review = {timeline:Entry[];revision:number;mine:boolean;owner:string;stage:string;available:boolean;
  handoff?:Handoff|null;
  incident?:Incident|null;status:{enabled?:boolean;due?:number|null;error?:string;delayed_day?:string;attempts?:number}};
type Props = {source:string;agent:string;revision?:number};
const label = (metric:string) => metric==="revenue" ? "Revenue" : "Session conversion";
const amount = (metric:string,v:string|number) => metric==="revenue"
  ? formatPreciseNumber(Number(v),{style:"currency",currency:"USD"},"en-US")
  : formatPreciseNumber(Number(v),{maximumFractionDigits:4},"en-US")+"%";
const hours = Array.from({length:24},(_,i)=><option key={i} value={i}>{String(i).padStart(2,"0")}:00</option>);
const scope = (filters:Record<string,string>) =>
  (filters.channel||"All acquisition channels")+" · "+(filters.country||"All countries");

function ReadingCard({data}:{data:Reading}) {
  const pair=data.values.length===2;
  return <div className={ui.analyze}>
    <strong>{label(data.metric)} · v{data.version} · UTC</strong>
    <div className={ui.figures}>{data.days.map((day,i)=><div key={day}>
      {day}<strong>{amount(data.metric,data.values[i])}</strong>
    </div>)}</div>
    {pair && <div>{data.change==null ? "No relative change available against zero" :
      (Number(data.change)>0?"+":"")+Number(data.change).toFixed(2)+"% · "+
      (data.crossed ? "Alert threshold reached" : "Outside the alert condition")}</div>}
    {data.notes.map((note,i)=><small key={i}>{note}</small>)}
  </div>;
}

function IncidentCard({incident,timeline,running,inspect,submit,busy}:{
  incident:Incident;timeline:Entry[];running:boolean;inspect:(revision:number)=>void;submit?:Submit;busy:boolean;
}) {
  const {opened_revision:opened,last_breach_revision:breach,recovered_revision:recovered}=incident;
  const acknowledged=timeline.find(e=>e.revision===incident.acknowledged_revision);
  const correction=timeline.find(e=>e.revision===incident.correction_revision);
  const [note,edit]=useState<string|null>(null);
  const evidence=(revision:number,title:string)=>{
    const day=timeline.find(e=>e.revision===revision)?.reading?.days.at(-1);
    return day && <Button size="xs" variant="outline" onClick={()=>inspect(revision)}>
      {title} · {day} UTC · #{revision}
    </Button>;
  };
  return <section aria-label="Incident evidence" className={ui.snapshot}>
    <strong>Incident #{opened} · {recovered?"Recovered":running?"Open":"No recovery recorded"}</strong>
    <div className={ui.trace}>
      {evidence(opened,"First breach")}
      {breach!==opened && evidence(breach,"Latest breach")}
      {recovered!=null && evidence(recovered,"Recovery")}
    </div>
    {acknowledged && <small>Acknowledged by {acknowledged.actor} · #{acknowledged.revision}</small>}
    {correction && <div><small>Correction by {correction.actor} · #{correction.revision}</small>
      <div>{correction.correction}</div></div>}
    {running && !recovered && <>
      <small>Only a fresh check can confirm recovery.</small>
      {submit && (note===null ? <div className={ui.trace}>
        {!acknowledged && <Button size="sm" disabled={busy}
          onClick={()=>void submit("acknowledge",{incident_id:incident.id})}>Acknowledge</Button>}
        <Button size="sm" variant="outline" disabled={busy} onClick={()=>edit("")}>Add correction</Button>
      </div> : <>
        <label>Correction to breach #{breach}
          <textarea rows={2} maxLength={500} disabled={busy} value={note} onChange={e=>edit(e.target.value)}/>
        </label>
        <small>This saves a note for existing watch readers. The source and the original reading stay unchanged.</small>
        <div className={ui.trace}>
          <Button size="sm" disabled={busy||!note.trim()} onClick={()=>void submit("correct",
            {incident_id:incident.id,correction:note.trim()})}>Save correction</Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={()=>edit(null)}>Cancel</Button>
        </div>
      </>)}
    </>}
  </section>;
}

function HandoffControls({handoff,mine,owner,submit,busy}:{
  handoff:Handoff;mine:boolean;owner:string;submit:Submit;busy:boolean;
}) {
  const [step,setStep]=useState<"idle"|"choose"|"confirm">("idle");
  const [member,setMember]=useState("");
  const recipient="user:"+member.trim().replace(/^user:/,"");
  const offer=handoff.offer_revision;
  if(!mine && !handoff.can_accept) return null;
  if(!offer && step==="idle") return <div>
    <Button size="sm" variant="outline" disabled={busy} onClick={()=>setStep("choose")}>Hand off watch</Button>
  </div>;
  return <section className={ui.snapshot} aria-label="Watch handoff">
    {offer ? <>
      <strong>Handoff pending · {owner} → {handoff.recipient}</strong>
      {mine ? <>
        <small>You keep control until the named member accepts.</small>
        <div><Button size="sm" variant="outline" disabled={busy}
          onClick={()=>void submit("cancel_handoff",{offer_revision:offer})}>Cancel handoff</Button></div>
      </> : step==="confirm" ? <>
        <div>You will control this watch and its decisions. Future checks will use your current access.</div>
        <div className={ui.trace}>
          <Button size="sm" disabled={busy}
            onClick={()=>void submit("accept_handoff",{offer_revision:offer,confirmed:true})}>Confirm takeover</Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={()=>setStep("idle")}>Cancel</Button>
        </div>
      </> : <div><Button size="sm" disabled={busy} onClick={()=>setStep("confirm")}>Review handoff</Button></div>}
    </> : <>
      {step==="choose" ? <label>Channel member’s sign-in ID
        <Input value={member} maxLength={254} disabled={busy} onChange={e=>setMember(e.target.value)}/>
      </label> : <strong>Offer control of this watch and its decisions to {recipient}?</strong>}
      <small>Both people must already have access. You keep control until they accept in this watch.
        The offer appears in watch history. No message is sent.</small>
      <div className={ui.trace}>
        {step==="choose" ? <Button size="sm" disabled={busy||recipient==="user:"||recipient===owner}
          onClick={()=>setStep("confirm")}>Review handoff</Button> :
          <Button size="sm" disabled={busy} onClick={()=>void submit("offer_handoff",{recipient,confirmed:true})}>
            Confirm offer</Button>}
        <Button size="sm" variant="ghost" disabled={busy} onClick={()=>setStep("idle")}>Cancel</Button>
      </div>
    </>}
  </section>;
}

export function Watch(props:Props) {
  const actions=useContext(PointAnalysisContext);
  if (!actions?.watch) return null;
  return <Dialog.Root>
    <Dialog.Trigger><Button size="xs" variant="outline">{props.revision ? "Review decision" : "Watch & decide"}</Button></Dialog.Trigger>
    <Dialog.Content maxWidth="590px">
      <Panel key={JSON.stringify([props.source,props.agent,actions.team,actions.watch])} {...props} {...actions.watch} team={actions.team}/>
    </Dialog.Content>
  </Dialog.Root>;
}

function Panel({source,agent,revision,connection,audience,workspace,team}:Props & {
  connection:string;audience:string;workspace:string;team:boolean;
}) {
  const [review,show]=useState<Review>();
  const history=useRef<HTMLDetailsElement>(null);
  const inspect=(revision:number)=>{
    const receipt=history.current?.querySelector<HTMLDetailsElement>(`details[data-revision="${revision}"]`);
    if(!history.current||!receipt) return;
    history.current.open=true;
    receipt.open=true;
    receipt.querySelector("summary")?.focus();
  };
  const [preview,see]=useState<Preview>();
  const [busy,wait]=useState(true);
  const [error,fail]=useState("");
  const [metric,measure]=useState("revenue");
  const [direction,direct]=useState("either");
  const [percent,setPercent]=useState("10");
  const [quiet,setQuiet]=useState(false);
  const [from,startHour]=useState("22");
  const [until,endHour]=useState("7");
  const [draft,edit]=useState("");
  const [goal,aim]=useState("at least");
  const [target,setTarget]=useState("");
  const [date,due]=useState("");
  const [drafting,compose]=useState(false);
  const [confirm,ask]=useState("");
  const rule={metric,direction,percent:Number(percent),quiet_from:quiet?Number(from):null,quiet_until:quiet?Number(until):null};
  const today=new Date().toISOString().slice(0,10);
  const send=async(action:string,fields?:Control)=>{
    wait(true);fail("");ask("");
    try {
      if(workspace!==getActiveWorkspace()) throw Error("Workspace changed. Reopen this thread.");
      const body={source,agent,audience,team,action,revision:review?.revision??0,...fields,
        ...(["preview","start"].includes(action)?{rule}:{}),
        ...(action==="start"?{preview:preview?.preview}:{}),
        ...(action==="propose"?{proposal:{decision:draft.trim(),due:date,target:Number(target),goal}}:{})};
      const result=await watchThread<Preview|Review>(connection,workspace,body);
      if(workspace!==getActiveWorkspace()) throw Error("Workspace changed. Reopen this thread.");
      if ("preview" in result) see(result);
      else {
        show(result);see(undefined);compose(false);
        if (action!=="open" && !fields) window.dispatchEvent(new Event("coworker-channel-change"));
      }
    } catch(e) {
      if(action==="open" || workspace!==getActiveWorkspace() || (e instanceof RecordError && [401,403,404].includes(e.status))) {
        show(undefined);compose(false);
      }
      fail(e instanceof Error?e.message:"Check failed.");see(undefined);
    }
    finally {wait(false);}
  };
  useEffect(()=>{void send("open");},[workspace,connection,audience,agent,source,team]);
  const timeline=review?.timeline??[];
  const watch=timeline.findLast(e=>e.kind==="Watch started");
  const latest=timeline.findLast(e=>e.kind==="Checked"||e.kind==="Watch started");
  const decision=timeline.findLast(e=>e.kind==="Proposed" && e.revision>(watch?.revision??0));
  const result=timeline.findLast(e=>["Progress","Measured"].includes(e.kind)&&e.revision>(decision?.revision??Infinity));
  const running=review?.status.enabled;
  const delayed=running && review?.status.delayed_day;
  const dueAt=running && review?.status.due!=null
    ? formatTimestampWithOffset(new Date(review.status.due*1000).toISOString()) : "";
  const unresolved=["Proposed","Approved"].includes(review?.stage??"");
  const configure=review?.mine&&!running&&!unresolved;
  const actionButton=(name:string,title:string,disabled=false)=>
    <Button size="sm" disabled={busy||disabled} onClick={()=>void send(name)}>{title}</Button>;
  return <div className={ui.share}>
    <Dialog.Title>Watch & decide</Dialog.Title>
    <Dialog.Description>Business Fabric · {team?"New readings and decisions will be visible to this channel.":"Private to this analyst thread."}</Dialog.Description>
    {error && <div role="alert">{error}</div>}
    {busy && <div role="status">Checking the evidence…</div>}
    {review && !review.available && <p>The background scheduler is offline.</p>}
    {delayed ? <div className={ui.snapshot} role="alert">
      <strong>Check delayed · {delayed} UTC</strong>
      <div>{review?.status.error}</div>
      <small>{review?.status.attempts!=null && <>Attempts · {review.status.attempts}</>}
        {dueAt && <> · Retry scheduled for {dueAt}</>}</small>
    </div> : review?.status.error && <div role="alert">{review.status.error}</div>}
    {watch?.rule && latest?.reading && <section>
      <div className={ui.heading}><strong>{running?"Watching":"Stopped"} · {watch.analyst}</strong>
        <span>Owner · {review?.mine?"You":review?.owner}</span></div>
      <div>{watch.rule.direction==="either"?"Either direction":watch.rule.direction} · {watch.rule.percent}% or more · {scope(watch.binding?.filters??{})}</div>
      {watch.rule.quiet_from!=null && <small>Quiet hours · {watch.rule.quiet_from}:00 – {watch.rule.quiet_until}:00 UTC</small>}
      {review?.incident && <IncidentCard key={review.revision} incident={review.incident} timeline={timeline}
        running={!!running} inspect={inspect} busy={busy} submit={review.mine&&!confirm&&!drafting?send:undefined}/>}
      {delayed && <small>Last recorded reading · #{latest.revision}</small>}
      <ReadingCard data={latest.reading}/>
      {!delayed && dueAt && <small>Next check · {dueAt}</small>}
    </section>}
    {decision?.baseline && <div className={ui.snapshot}>
      <strong>Decision · {review?.stage}</strong>
      <p>{decision.decision}</p>
      <div>Review {decision.due} UTC · {label(decision.baseline.metric)} {decision.goal} {amount(decision.baseline.metric,decision.target!)}</div>
      <small>Baseline · {amount(decision.baseline.metric,decision.baseline.values[1])} on {decision.baseline.days[1]}</small>
      <small>Approval records human intent only. No business action is executed.</small>
      {result?.reading && <><strong>{result.met==null?"Early reading · review day still open":result.met?"Target met":"Target missed"}</strong>
        <ReadingCard data={result.reading}/><small>Observed performance cannot establish the effect of this decision.</small></>}
      {review?.mine && review.stage==="Proposed" && !confirm && <div className={ui.trace}>
        <Button size="sm" disabled={busy} onClick={()=>ask("approve")}>Review approval</Button>
        <Button size="sm" variant="outline" disabled={busy} onClick={()=>ask("decline")}>Decline</Button></div>}
      {review?.mine && review.stage==="Approved" && !confirm && <div className={ui.trace}>
        {actionButton("review","Measure follow-up")}
        <Button size="sm" variant="ghost" disabled={busy} onClick={()=>ask("close")}>Close without verdict</Button>
      </div>}
      {review?.stage==="Closed" && <small>Closed without a verdict. Previous evidence and approval are preserved.</small>}
    </div>}
    {review?.mine && running && !confirm && !drafting && <div className={ui.trace}>
      {actionButton("check","Check now")}
      {!unresolved && <Button size="sm" variant="outline" disabled={busy} onClick={()=>{edit("");setTarget("");due(today);compose(true);}}>Propose decision</Button>}
      <Button size="sm" variant="ghost" disabled={busy} onClick={()=>ask("stop")}>Stop watch</Button>
    </div>}
    {team && running && review?.handoff && !confirm && !drafting &&
      <HandoffControls key={review.revision} handoff={review.handoff} mine={review.mine} owner={review.owner}
        submit={send} busy={busy}/>}
    {confirm && <div className={ui.analyze}>
      <p>{confirm==="stop"?"Stop future checks and notifications? Evidence remains available for manual review.":
        confirm==="close"?"End this review without a verdict? Its history stays in Business Fabric.":
        confirm==="approve"?"Record your approval? This will not execute an action.":"Decline this proposal?"}</p>
      <div className={ui.trace}>{actionButton(confirm,confirm==="stop"?"Confirm stop":confirm==="close"?"Close review":confirm==="approve"?"Record approval":"Confirm decline")}
        <Button variant="ghost" size="sm" onClick={()=>ask("")}>Cancel</Button></div>
    </div>}
    {drafting && latest?.reading && <fieldset disabled={busy} className={ui.share}>
      <strong>New decision · You own the follow-up</strong>
      <textarea aria-label="Proposed decision" rows={2} maxLength={500} placeholder="What should we decide, and why?" value={draft} onChange={e=>edit(e.target.value)}/>
      <div className={ui.choices}>
        <label>Review day · UTC<Input type="date" min={today} value={date} onChange={e=>due(e.target.value)}/></label>
        <label>Target<SelectField value={goal} onChange={e=>aim(e.target.value)}>
          <option>at least</option><option>at most</option>
        </SelectField></label>
        <label>{latest.reading.metric==="revenue"?"Revenue · USD":"Session conversion · %"}<Input type="number" step="any" value={target} onChange={e=>setTarget(e.target.value)}/></label>
      </div>
      <small>The watch checks the target after that UTC day closes. A proposal requires separate approval.</small>
      <div className={ui.trace}>{actionButton("propose","Save proposal",!draft.trim()||!date||!target)}
        <Button variant="ghost" size="sm" onClick={()=>compose(false)}>Cancel</Button></div>
    </fieldset>}
    {configure && !preview && <fieldset disabled={busy} className={ui.share}>
      <strong>{watch?"New watch":"What should the analyst flag?"}</strong>
      <div className={ui.choices}>
        <label>Measure<SelectField value={metric} onChange={e=>measure(e.target.value)}>
          <option value="revenue">Revenue · USD</option>
          <option value="session_to_purchase_conversion_rate">Session conversion · %</option>
        </SelectField></label>
        <label>Daily move<SelectField value={direction} onChange={e=>direct(e.target.value)}>
          <option value="either">Either direction</option><option value="rise">Increase</option><option value="fall">Decrease</option>
        </SelectField></label>
        <label>Relative change · %<Input type="number" value={percent} min="0.001" step="any" onChange={e=>setPercent(e.target.value)}/></label>
        <label>Notifications<SelectField value={quiet?"quiet":"any"} onChange={e=>setQuiet(e.target.value==="quiet")}>
          <option value="any">Any time</option><option value="quiet">Quiet hours</option>
        </SelectField></label>
        {quiet && <><label>Quiet from · UTC<SelectField value={from} onChange={e=>startHour(e.target.value)}>{hours}</SelectField></label>
          <label>Resume · UTC<SelectField value={until} onChange={e=>endHour(e.target.value)}>{hours}</SelectField></label></>}
      </div>
      <small>Compare the last two completed UTC days using this briefing’s filters. Preview runs a read-only query.</small>
      {actionButton("preview","Preview latest days",!(Number(percent)>0)||quiet&&from===until)}
    </fieldset>}
    {preview && <section>
      <strong>{preview.analyst} · {scope(preview.filters)}</strong>
      <ReadingCard data={preview.reading}/>
      <p>{direction==="either"?"Either direction":direction} · {percent}% or more{quiet?" · Quiet from "+from+":00 to "+until+":00 UTC":""}</p>
      <p>Checks daily at 01:00 UTC. Matching readings appear in this {team?"team channel":"private thread"}, including the first match. Quiet hours defer checks until they end.</p>
      <div className={ui.trace}>{actionButton("start",team?"Start channel watch":"Start private watch",!review?.available)}
        <Button size="sm" variant="outline" disabled={busy} onClick={()=>see(undefined)}>Edit rule</Button></div>
    </section>}
    {timeline.length>0 && <details ref={history} open={!!revision}><summary>Business Fabric history · {timeline.length}</summary>
      {[...timeline].reverse().map(e=><details key={e.revision} data-revision={e.revision} open={e.revision===revision}>
        <summary>#{e.revision} · {e.kind}
          {e.incident && <> · Incident #{e.incident.opened_revision} {e.incident.transition}</>}
          {e.attempt!=null && <> · Attempt {e.attempt}</>} · {formatTimestampWithOffset(e.received)}</summary>
        <small>{e.automatic?(e.kind==="Retry completed"?"Automatic retry":"Automatic check"):e.actor}</small>
        {e.breach_revision && <div>Incident #{e.opened_revision} · Breach #{e.breach_revision}</div>}
        {e.correction && <p>{e.correction}</p>}
        {e.recipient && <div>Recipient · {e.recipient}</div>}
        {e.from_owner && <div>{e.from_owner} → {e.actor}</div>}
        {e.offer_revision && <small>Handoff offer #{e.offer_revision}</small>}
        {e.decision && <p>{e.decision} · {e.goal} {e.target} by {e.due}</p>}
        {(e.baseline||e.reading) && <ReadingCard data={(e.baseline??e.reading)!}/>}
      </details>)}</details>}
    <div className={ui.heading}>
      <Button variant="ghost" size="sm" disabled={busy} onClick={()=>void send("open")}>Refresh</Button>
      <Dialog.Close><Button size="sm" variant="outline" disabled={busy}>Close</Button></Dialog.Close>
    </div>
  </div>;
}

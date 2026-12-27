"use client";

import { useState } from "react";
import { useReaderWorkspace } from "@/lib/useReaderWorkspace";
import type { UserAgent } from "@/lib/api";
import { formatTableNumber, formatTimestamp, formatTimestampWithOffset as stamp } from "@/lib/format";
import { instanceClient, type InstanceResult, type PublishedMetric, type ReaderCalculation } from "@/lib/record";
import { Gate, Section, useLoad } from "@/components/record/kit";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";

const row = { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" } as const;
function result(r: InstanceResult) {
  return [r.metric, formatTableNumber(r.value), r.unit].filter(Boolean).join(" · ");
}

function Publication({ entry, calculate }: {
  entry: PublishedMetric; calculate: (id: string) => Promise<ReaderCalculation>;
}) {
  const [latest, display] = useState<ReaderCalculation>();
  const [busy, wait] = useState(false);
  const [error, report] = useState("");
  const reading = latest ?? entry.calculation;
  async function refresh() {
    display(undefined);
    report("");
    wait(true);
    try { display(await calculate(entry.id)); }
    catch (e) { report(e instanceof Error ? e.message : "Could not calculate this metric."); }
    finally { wait(false); }
  }
  return <section className="aug-item grid gap-1" aria-label={entry.label}>
    <strong>{entry.label}</strong>
    <span>Published by {entry.publication_owner.replace(/^(user|local):/, "")} · {stamp(entry.published_at)}</span>
    {entry.original ? <span>Your archived result · {result(entry.original)} · Measured {stamp(entry.original.measured)}</span>
      : <div style={row}>
        {reading && !busy && !error && <span>{formatTableNumber(reading.value)} {reading.unit} · Calculated for you {stamp(reading.calculated_at)}</span>}
        <Button size="xs" variant="outline" disabled={busy} onClick={refresh}>
          {busy ? "Calculating…" : reading && !error ? "Recalculate" : "Calculate for me"}
        </Button>
      </div>}
    {error && <span role="alert">{error}</span>}
  </section>;
}

export function AgentInstances({ agent }: { agent: UserAgent }) {
  const workspace = useReaderWorkspace();
  if (workspace === null) return null;
  return <ReaderInstances key={JSON.stringify([workspace, agent.id, agent.connection_id, agent.config_rev])} agent={agent} />;
}

function ReaderInstances({ agent }: { agent: UserAgent }) {
  const api = instanceClient(agent.id, agent.connection_id);
  const load = useLoad(api.list, [agent.id, agent.connection_id, agent.config_rev]);
  const [name, setName] = useState("");
  const [selected, select] = useState("");
  const [metric, choose] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [steps, setSteps] = useState<{id: string; text: string}>();
  async function act(fn: () => Promise<unknown>, refresh = true) {
    setBusy(true); setError(""); setSteps(undefined);
    try { await fn(); if (refresh) load.reload(); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }
  return <Section label="Metric instances" meta={`Current revision ${agent.config_rev}`}>
    <Gate load={load.loading ? { ...load, data: null } : load} what="agent instances">{data => {
      const current = data.instances.find(i => i.id === selected) ?? data.instances[0];
      const choice = data.metrics.find(m => m.id === metric);
      return <div className="aug-fs-sm" style={{ display: "grid", gap: 10 }}>
        <div style={row}>
          <Input aria-label="Instance name" placeholder="Instance name" maxLength={100} value={name}
            style={{ maxWidth: 260 }} onChange={e => setName(e.target.value)} />
          <Button size="xs" variant="outline" disabled={busy || !name.trim()} onClick={() => act(async () => {
            select((await api.create(name, agent.config_rev)).id); setName("");
          })}>Pin new instance</Button>
        </div>
        {current && <>
          <SelectField aria-label="Instance" value={current.id} disabled={busy}
            onChange={e => { select(e.target.value); setSteps(undefined); setNote(""); }}>
            {data.instances.map(i => <option key={i.id} value={i.id}>{i.name} · {i.id} · {i.revision}</option>)}
          </SelectField>
          {current.revision !== agent.config_rev ? <span>Definition changed. Pin a new instance to run again.</span> :
            <div style={row}>
              <SelectField aria-label="Session task" value={metric} onChange={e => choose(e.target.value)}>
                <option value="">Count approved metrics in scope</option>
                {data.metrics.map(m => <option key={m.id} value={m.id}>{m.label} · {m.id}</option>)}
              </SelectField>
              {data.traces && <Input aria-label="Operator note" placeholder="Private operator note" value={note}
                style={{ maxWidth: 260 }} maxLength={500} onChange={e => setNote(e.target.value)} />}
              <Button size="xs" disabled={busy || (!!metric && !choice)} onClick={() => act(async () => {
                await api.run(current.id, metric, choice?.revision ?? "", note); setNote("");
              })}>Run session</Button>
            </div>}
          <span>Readers see your name and publication time. Each person calculates the metric with their own access.</span>
          {data.sessions.filter(s => s.instance === current.id).map(s => <div className="aug-item" key={s.id}>
            <div>{formatTimestamp(s.at)} · Session {s.id} · Revision {s.revision}</div>
            {s.result ? <div style={row}>
              <strong>{result(s.result)}</strong>
              {data.traces && <Button size="xs" variant="ghost" disabled={busy}
                onClick={() => act(async () => {
                  if (steps?.id !== s.id) setSteps({ id: s.id, text: (await api.transcript(s.id)).steps.join("\n") });
                }, false)}>{steps?.id === s.id ? "Hide transcript" : "Operator transcript"}</Button>}
              <Button size="xs" variant="outline" disabled={busy} onClick={() => act(() => api.publish(s.id))}>
                Publish result
              </Button>
            </div> : "Result withheld after a definition or access change."}
            {steps?.id === s.id && <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{steps.text}</pre>}
          </div>)}
        </>}
        <strong>Published to this workspace</strong>
        {data.publications.length === 0 && <span>No results visible under your current access and definition.</span>}
        {data.publications.map(r => <Publication key={r.id} entry={r} calculate={api.calculate} />)}
        {error && <span role="alert">{error}</span>}
      </div>;
    }}</Gate>
  </Section>;
}

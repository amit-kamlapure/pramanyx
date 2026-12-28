"use client";

import { DropdownMenu } from "@radix-ui/themes";
import { useMe } from "@/lib/useMe";

/**
 * Schedules & alerts — everything that runs by itself, on one page in the rail (audit R9, 2026-12-09; the owner: "one
 * Schedules & alerts page — yes").
 *
 * The 2026-12-08 audit's new user found six places for what runs on its own: Monitors, Admin ▸ Delivery, Agent Ops ▸
 * Automations, the Briefing's Schedule, an app's Subscribe and the coworker's schedules. This page lists them all, by
 * kind, from one read (`GET /schedules`): each with its state in words (on, paused and why, off, failed at its last run,
 * ended), when it runs in words with its clock named, its next run in the person's own clock, where it goes — and Edit,
 * which opens the page it is changed on. Those pages stay as they were: a feature moves, it never vanishes.
 *
 * A ledger leads with its list (CLARITY): one line of what it holds, the kinds as a filter, then the rows — Discover's
 * row, as everywhere. What could not be read is said.
 */
import { useEffect, useMemo, useState } from "react";

import { Chip, MUTED, Page, ROW, type Tone } from "@/components/clarity/kit";
import { Said } from "@/components/discover/parts";
import { askConfirm } from "@/components/ui/confirm";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { redactError } from "@/lib/notificationLog";
import { WAITING_CHANGED_EVENT } from "@/lib/record";
import { ScheduleHistory } from "./ScheduleHistory";
import { Button } from "@/components/ui/button";
import { Icon, type IconName } from "@/components/ui/icon";
import { Loading, ReadFailed } from "@/components/ui/states";
import { openInApp, useFromAddress } from "@/lib/addressOnce";
import { formatCount, formatTimestamp, relTime } from "@/lib/format";
import { executeSchedule, setScheduleEnabled, nextRunWords, openBriefScheduleNext, readSchedules, type ScheduleKind, type ScheduledThing, type Schedules } from "@/lib/schedules";

const ORDER: ScheduleKind[] = ["monitor", "automation", "briefing", "app_subscription", "delivery_trigger"];
const KIND_ICON: Record<ScheduleKind, IconName> = {
  monitor: "monitor", automation: "recurring", briefing: "brief", app_subscription: "apps", delivery_trigger: "send", operation: "recurring",
};
const STATE_TONE: Record<string, Tone> = { failed: "down", on: "up", muted: "amber", paused: "amber" };

/** Edit: the page it is changed on — a Briefing schedule's Briefing with its Schedule shown. */
function edit(r: ScheduledThing) {
  if (r.kind === "briefing") openBriefScheduleNext();
  openInApp(`/${r.edit}`);
}

const DELIVERY = "/?tab=operations&layer=actions";
const AUTOMATIONS = "/?tab=agentic-ops&layer=automations";

function Row({ r, canWrite, refresh }: { r: ScheduledThing; canWrite: boolean; refresh: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const enabled = r.state === "on" || r.state === "failed";
  const runLabel = r.state === "paused" ? "Source paused" : r.kind === "monitor" ? enabled ? "Run now" : "Check only"
    : r.kind === "automation" ? "Run now" : r.kind === "delivery_trigger" ? "Send test" : "Send now";
  async function act(run: boolean) {
    setBusy(true);
    try {
      if (run && !(await askConfirm({ title: `${runLabel} · ${r.name}?`, confirm: runLabel,
        body: r.kind === "monitor" && !enabled ? "This checks the rule without filing alerts."
          : `This can perform live actions and send messages. ${r.goes_to}` }))) return;
      setNote("");
      if (run) setNote(redactError(await executeSchedule(r)));
      else await setScheduleEnabled(r, !enabled);
      window.dispatchEvent(new Event(WAITING_CHANGED_EVENT));
      refresh();
    } catch (e) {
      setNote(redactError(e instanceof Error ? e.message : String(e)));
    } finally {
      setBusy(false);
    }
  }
  const href = !canWrite && r.kind === "monitor" ? "/?tab=monitors"
    : !canWrite && r.kind === "delivery_trigger" ? DELIVERY : `/${r.edit}`;
  const [preview, setPreview] = useState(false);
  const next = r.overdue ? "Overdue · " + formatTimestamp(r.next_run) : nextRunWords(r.next_run);
  const last = r.last_run_at ? `last ${relTime(r.last_run_at)} ago${r.last_status ? ` · ${r.last_status}` : ""}` : "";
  const line = [r.kind_words, r.connection_name, r.said, next, r.historical_error ? "" : last].filter(Boolean).join(" · ");
  const below = [r.goes_to && `Goes to: ${r.goes_to}`, r.origin, r.last_error && `Last error: ${redactError(r.last_error)}`].filter(Boolean).join(" · ");
  return (
    <div data-testid="schedule-row" data-kind={r.kind} data-state={r.state}>
      <div className="aug-discover-row has-citation">
        <a href={href} title={`${r.kind_words} · ${r.name}`} onClick={(e) => { e.preventDefault(); if (canWrite) edit(r); else openInApp(href); }}>
          <span className="k"><Icon name={KIND_ICON[r.kind]} size={15} /></span>
          <span className="main">
            <span className="n aug-fs-chrome">{r.name}</span>
            <span className="d aug-fs-sm">{line}</span>
            {below && <span className="d aug-fs-sm" style={MUTED} title={below}>{below}</span>}
          </span>
          <span className="meta aug-fs-xs">
            <Chip tone={STATE_TONE[r.state] ?? "plain"} title={r.state_words}>{r.state_words}</Chip>
          </span>
        </a>
        <Button size="xs" variant="ghost" aria-expanded={preview} onClick={() => setPreview(v => !v)}>{r.diagnosis || r.overdue ? "Diagnosis" : "Preview"}</Button>
        <Button size="xs" variant="secondary" aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>Logs</Button>
        {canWrite && <Button size="xs" variant="outline" disabled={busy} title={r.edit_words} aria-label={r.edit_words} onClick={() => edit(r)}>Edit</Button>}
        {canWrite && r.state !== "ended" && r.state !== "approval" && <DropdownMenu.Root>
          <DropdownMenu.Trigger>
            <Button size="xs" variant="outline" disabled={busy} aria-label={`Manage ${r.name}`}>{busy ? "Working…" : "Manage"}</Button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Content align="end" size="2">
            <DropdownMenu.Item disabled={r.state === "paused" || (!enabled && r.kind !== "monitor")} onSelect={() => void act(true)}>{runLabel}</DropdownMenu.Item>
            <DropdownMenu.Item onSelect={() => void act(false)}>{enabled ? "Turn off" : r.state === "off" ? "Turn on" : "Resume"}</DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Root>}
      </div>
      {note && <div className="aug-fs-sm" role="status" style={{ padding: 8, overflowWrap: "anywhere" }}>{note}</div>}
      {preview && <section aria-label={r.name + " details"} className="aug-fs-sm" style={{padding:12}}>
        <strong>{r.name}</strong> · {r.connection_name} · {r.said}
        {r.diagnosis && <div>{r.historical_error ? "Past error" : "Last error"} · {r.diagnosis}</div>}
        <div>Last attempt · {r.attempted_at || r.last_run_at ? formatTimestamp(r.attempted_at || r.last_run_at) : "No attempt recorded"}</div>
        {r.last_check_at && <div>Scheduler check · {formatTimestamp(r.last_check_at)}</div>}
        <div>Next eligible run · {r.next_run ? formatTimestamp(r.next_run) : r.state === "on" || r.state === "failed" ? "When conditions match" : "None scheduled"}</div>
        {r.goes_to && <div>{r.goes_to}</div>}
      </section>}
      {expanded && <ScheduleHistory row={r} />}
    </div>
  );
}

export function SchedulesPage({ workspaceId, selectedId }: { workspaceId?: string; selectedId?: string | null }) {
  // A slow or failed switch must never leave the previous workspace's rows actionable.
  return <WorkspaceSchedules key={JSON.stringify([workspaceId,selectedId])} workspaceId={workspaceId} selectedId={selectedId} />;
}

function WorkspaceSchedules({ workspaceId, selectedId }: { workspaceId?: string; selectedId?: string | null }) {
  const canWrite = !!useMe()?.permissions.includes("resource.write");
  const [creating,create]=useState(false);
  useFromAddress(["newSchedule"],({newSchedule})=>create(newSchedule==="1"));
  const [got, setGot] = useState<Schedules | null>(null);
  const [failed, setFailed] = useState("");
  const [tries, setTries] = useState(0);
  const [kind, setKind] = useState("");
  const [query, setQuery] = useState("");
  const [state, setState] = useState("");
  const params = new URLSearchParams(typeof window === "undefined" ? "" : window.location.search);
  const origin = params.get("from");
  const source = origin === "pipelines" || origin === "catalog" ? params.get("conn") : null;
  const [connection, setConnection] = useState(source || "");
  const selected = selectedId ?? params.get("id");
  const pipelineSource = connection || params.get("conn");
  const pipelines = "/pipelines?" + new URLSearchParams({
    ...(workspaceId && {workspace_id: workspaceId}),
    ...(pipelineSource && {conn: pipelineSource}),
    ...(origin === "pipelines" && params.get("view") === "products" && {view: "products"}),
  });
  const refresh = () => setTries(n => n + 1);
  useEffect(() => {
    let live = true;
    readSchedules(workspaceId)
      .then((s) => { if (live) { setGot(s); setFailed(""); } })
      .catch((e) => { if (live) setFailed(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [workspaceId, tries]);
  const connections = useMemo(() => new Map(got?.items.filter(r => r.connection_id)
    .map(r => [r.connection_id, r.connection_name || r.connection_id] as const)), [got]);
  const needle = query.trim().toLowerCase();
  const matching = got?.items.filter(r => (!connection || r.connection_id === connection)
    && (!state || (state === "overdue" && r.overdue) || (state === "past" && r.historical_error) || r.state === state || (state === "on" && r.state === "failed" && r.enabled !== false) || (state === "paused" && (r.state === "muted" || r.enabled === false)))
    && (!needle || [r.name, r.kind_words, r.connection_name, r.goes_to, r.said, r.origin, r.state_words]
      .join(" ").toLowerCase().includes(needle))) ?? [];

  const kindOf = (r: ScheduledThing) => r.category || r.kind;
  const rows = matching.filter(r => !kind || kindOf(r) === kind)
    .sort((a,b) => Number(b.id === selected) - Number(a.id === selected));
  if (failed && !got) return <Page testId="schedules"><ReadFailed what="what runs by itself" error={failed} onRetry={() => setTries((n) => n + 1)} /></Page>;
  if (!got) return <Page testId="schedules"><Loading what="what runs by itself" /></Page>;
  const total = got.items.length;
  return (
    <Page testId="schedules">
      {source && origin === "catalog" && <a href={"/?" + new URLSearchParams({tab:"catalog",conn:source})}>← Back to source</a>}
      {source && origin === "pipelines" && params.get("view") === "products" && <a href={pipelines}>← Back to daily revenue products</a>}
      {source && origin === "pipelines" && params.get("view") !== "products" && <a href={"/pipelines?" + new URLSearchParams({view:"ingest",conn:source,...(selected && {pipeline:selected})})}>← Back to pipeline and checkpoint</a>}
      <div style={ROW}>
        <p className="aug-fs-ui" data-testid="schedules-head" style={{ margin: 0, color: "var(--t2)" }}>
          {total ? [got.on ? `${formatCount(got.on)} on` : "None enabled", got.failed ? `${formatCount(got.failed)} failed last run` : ""].filter(Boolean).join(" · ")
            : got.not_read.length ? "Some schedules could not be loaded" : "No schedules or alerts yet"}
        </p>
        <div style={{ ...ROW, marginLeft: "auto" }}>
          {origin !== "pipelines" && <Button size="xs" variant="outline" onClick={() => openInApp(pipelines)}>Pipelines</Button>}
          <Button size="xs" variant="outline" onClick={() => openInApp("/?tab=monitors")}>Review alerts</Button>
          <Button size="xs" variant="outline" onClick={() => openInApp("/?tab=schedules&layer=checks")}>Check a metric</Button>
          <Button size="xs" variant="outline" onClick={() => openInApp(DELIVERY)}>Open Delivery</Button>
          <Button size="xs" variant="outline" onClick={() => openInApp(AUTOMATIONS)}>Agent Ops automations</Button>
          <Button size="xs" variant="outline" onClick={refresh}>Refresh</Button>
          {canWrite && <DropdownMenu.Root open={creating} onOpenChange={create}>
            <DropdownMenu.Trigger><Button size="sm"><Icon name="plus" size={12} />Create</Button></DropdownMenu.Trigger>
            <DropdownMenu.Content align="end" size="2">
              <DropdownMenu.Item onSelect={() => openInApp("/?tab=monitors&newMonitor=1")}>Monitor</DropdownMenu.Item>
              <DropdownMenu.Item onSelect={() => openInApp(AUTOMATIONS)}>Automation</DropdownMenu.Item>
              <DropdownMenu.Item onSelect={() => openInApp(DELIVERY + "&newTrigger=1")}>Delivery trigger</DropdownMenu.Item>
              <DropdownMenu.Item onSelect={() => { openBriefScheduleNext(); openInApp("/?tab=intelligence&schedule=1"); }}>Briefing schedule</DropdownMenu.Item>
              <DropdownMenu.Item onSelect={() => openInApp("/?tab=intelligence&layer=dashboards")}>App subscription</DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu.Root>}
        </div>
      </div>
      {failed && <ReadFailed what="updated schedules" error={failed} onRetry={refresh} />}
      {got.not_read.length > 0 && <Said lines={[`Not read: ${got.not_read.map((k) => got.kind_words[k as ScheduleKind] ?? k).join(", ")}.`]} />}
      {total > 0 && <div style={{ ...ROW, marginBlock: 8 }}>
        <Input type="search" aria-label="Search schedules" placeholder="Search names, destinations or timing" value={query}
          style={{ flex: "1 1 230px" }} onChange={e => setQuery(e.target.value)} />
        <SelectField aria-label="Schedule type" value={kind} onChange={e => setKind(e.target.value)}>
          <option value="">All types ({formatCount(matching.length)})</option>
          {ORDER.filter(k => got.counts[k] > 0).map(k =>
            <option key={k} value={k}>{got.kind_words[k]}s ({formatCount(matching.filter(r => r.kind === k).length)})</option>)}
          {Array.from(new Set(got.items.map(r => r.category).filter((c): c is string => !!c))).sort().map(c =>
            <option key={c} value={c}>{c} ({formatCount(matching.filter(r => r.category === c).length)})</option>)}
        </SelectField>
        <SelectField aria-label="Schedule status" value={state} onChange={e => setState(e.target.value)}>
          <option value="">All states</option><option value="on">On</option><option value="failed">Failed last run</option><option value="past">Past error</option><option value="overdue">Overdue</option>
          <option value="approval">Needs approval</option><option value="paused">Paused</option><option value="off">Off</option><option value="ended">Ended</option>
        </SelectField>
        <SelectField aria-label="Schedule connection" value={connection} onChange={e => setConnection(e.target.value)}>
          <option value="">All connections</option>
          {connection && !connections.has(connection) && <option value={connection}>Selected source</option>}
          {Array.from(connections, ([id, name]) => <option key={id} value={id}>{name}</option>)}
        </SelectField>
        {(kind || state || connection || query) && <Button size="xs" variant="ghost"
          onClick={() => { setKind(""); setQuery(""); setState(""); setConnection(""); }}>Clear filters</Button>}
      </div>}
      {total === 0 ? canWrite && <div><Button size="sm" onClick={() => openInApp(AUTOMATIONS)}>Set up an automation</Button></div>
        : <section aria-label="What runs by itself">
          {!rows.length && <p className="aug-fs-sm" style={MUTED}>No schedules match these filters.</p>}
          {rows.map(r => r.kind === "operation" ? (
            <div key={r.category + r.id} style={{...ROW,padding:"14px 0",borderBottom:"1px solid var(--card-edge)",background:selected === r.id ? "var(--bg-2)" : undefined}}>
              <div style={{flex:1}}><strong>{r.name}</strong> · {r.state_words}
                <div style={MUTED}>{[r.category,r.connection_name,"Yours",r.said].filter(Boolean).join(" · ")}</div>
                {r.last_status && <div>{r.last_status} {r.last_run_at && formatTimestamp(r.last_run_at)}</div>}
              </div>
              {r.next_run && <span>Next {formatTimestamp(r.next_run)}</span>}
              <a href={r.edit}>Review {r.category}</a>
            </div>
          ) : <Row canWrite={canWrite && !failed} refresh={refresh} key={`${r.kind}:${r.id}`} r={r} />)}
        </section>}
    </Page>
  );
}

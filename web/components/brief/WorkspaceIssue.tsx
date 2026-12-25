"use client";

import { useEffect, useState } from "react";
import {
  getGroups, putMyPreference, readBriefingEdition, readBriefingGuide, writeWorkspaceEdition,
  type AccessGroup, type BriefingEdition as Edition, type BriefingGuideResponse,
} from "@/lib/api";
import { fromServerReader, readerOptions, toServerReader } from "@/lib/briefingEdition";
import { onBriefScheduleAsked, wantsBriefSchedule } from "@/lib/schedules";
import { useExperience } from "@/lib/profiles";
import { usePageChrome, ChromeToolbar, ChromeActions, useInShell } from "@/components/shell/PageChrome";
import { Button } from "@/components/ui/button";
import { Segmented } from "@/components/ui/segmented";
import { toast } from "@/components/ui/toast";
import type { BriefRecipe } from "@/components/dashboards/EditionReport";
import { RangeControl } from "./BriefRange";
import { BriefingEdition } from "./BriefingEdition";
import { useEditionDay } from "./useEditionDay";
import { rankContributions } from "./workspaceSources";
import type { BriefingSource } from "./workspaceSources";

type Range = BriefRecipe["range"];
type Contribution = { source: BriefingSource; edition: Edition; guide: BriefingGuideResponse | null };
type Issue = { items: Contribution[]; failed: string[] };
const keyOf = (s: BriefingSource) => JSON.stringify([s.connectionId, s.schema]);
const label = (s: BriefingSource) => s.name + " · " + s.schema;
export type IssuePart = Contribution & {
  lead: boolean; follow: boolean; schedule: boolean; range: Range; reader: string; groups: AccessGroup[];
  openRange: (next: Range) => void;
  metrics: HTMLElement; overview: HTMLElement; priorities: HTMLElement;
  active: boolean; activate: () => void;
  navigation: React.ReactNode; openGuide: () => void; showGuide: boolean; closeGuide: () => void;
  refresh: () => void;
};

type Props = {
  sources: BriefingSource[]; workspaceId?: string;
  onDeepAnalysis: (question: string, connection: string) => void;
};

export function WorkspaceIssue({ sources, workspaceId, onDeepAnalysis }: Props) {
  const { profile, allows } = useExperience();
  const [range, setRange] = useState<Range>({ preset: "yesterday" });
  const [asked, ask] = useState<string>();
  const [groups, setGroups] = useState<AccessGroup[]>([]);
  const [loadedIssue, setIssue] = useState<Issue & { request: string }>();
  const [refresh, retry] = useState(0);
  const [busy, setBusy] = useState(false);
  const [active, select] = useState("");
  const [guides, showGuides] = useState(false);
  const [schedule, setSchedule] = useState(wantsBriefSchedule);
  useEffect(() => onBriefScheduleAsked(setSchedule), []);
  const [metrics, setMetrics] = useState<HTMLDivElement | null>(null);
  const [overview, setOverview] = useState<HTMLDivElement | null>(null);
  const [priorities, setPriorities] = useState<HTMLDivElement | null>(null);
  const day = useEditionDay(true);
  const inShell = useInShell();
  const request = JSON.stringify([sources, workspaceId, range, asked, day, refresh]);
  const issue = loadedIssue?.request === request ? loadedIssue : undefined;

  useEffect(() => {
    let live = true;
    getGroups().then(g => { if (live) setGroups(g.groups); }).catch(() => {
      if (live) toast.error("Couldn’t load the reader list.");
    });
    return () => { live = false; };
  }, []);

  useEffect(() => {
    let live = true;
    const reader = asked === undefined ? undefined : toServerReader(asked);
    void Promise.allSettled(sources.map(async source => {
      const { connectionId, schema } = source;
      const [edition, guide] = await Promise.all([
        readBriefingEdition(connectionId, range, reader, schema, workspaceId),
        readBriefingGuide(connectionId, schema).catch(() => null),
      ]);
      return { source, edition, guide };
    })).then(results => {
      if (!live) return;
      const loaded: Issue = { items: [], failed: [] };
      results.forEach((result, i) => {
        if (result.status === "rejected") loaded.failed.push(label(sources[i]));
        else if (!result.value.edition.off) loaded.items.push(result.value);
      });
      select("");
      showGuides(false);
      setIssue({ ...loaded, request });
    });
    return () => { live = false; };
  }, [sources, workspaceId, range, asked, request]);

  const items = rankContributions(issue?.items ?? [], profile.focus);
  const first = items[0]?.edition;
  const reader = asked ?? fromServerReader(typeof first?.reader === "string" ? first.reader : first?.reader?.group_id);
  const written = items.filter(i => i.edition.built);
  const writable = items.filter(i => i.guide?.available);
  const current = active || (items.length ? keyOf(items[0].source) : "");
  const incomplete = items.filter(i => !i.edition.built || !i.guide?.available || i.edition.drawn_by_code);
  const run = first?.workspace_issue;
  const mixed = written.length > 1 && (!run || run.size !== sources.length ||
    written.some(i => i.edition.workspace_issue?.id !== run.id));
  const period = first?.period.period ?? "day";
  const heading = ({week:"Next week’s priorities", month:"Next month’s priorities", year:"Strategic priorities"} as Record<string,string>)[period] ?? "Today’s priorities";

  usePageChrome({ title: profile.labels.intelligence || "The Briefing",
    status: busy ? { label: "Writing…" } : written.length && written.every(i => !i.edition.drawn_by_code)
      ? { label: "Model driven", tone: "success" } : undefined });

  async function write() {
    if (busy || !issue) return;
    setBusy(true);
    try {
      if (!workspaceId) throw new Error("Choose a workspace first.");
      await writeWorkspaceEdition(workspaceId, range, toServerReader(reader));
      retry(n => n + 1);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Couldn’t write the workspace edition.");
    } finally { setBusy(false); }
  }

  const controls = <>
    <RangeControl value={range} presets={["yesterday","last_week","last_month","last_year"]} disabled={busy}
      onChange={r => { if (r.preset !== "standing") setRange(r as Range); }} />
    <div className="aug-toolbar-scope"><span className="aug-fs-xs">Reading as</span>
      <Segmented label="Reading as" value={reader} disabled={busy} options={readerOptions(groups)}
        onChange={v => {
          ask(v);
          if (!profile.briefing_group) putMyPreference("briefing_reader", toServerReader(v))
            .catch(() => toast.error("Your reader could not be kept for the next visit."));
        }} />
    </div>
  </>;
  const actions = <>
    {allows("schedules") && <Button size="sm" variant="ghost" disabled={!items.length}
      onClick={() => { showGuides(false); setSchedule(true); }}>Schedule</Button>}
    <Button size="sm" variant="ghost" disabled={!items.length} onClick={() => { setSchedule(false); showGuides(true); }}>Sources &amp; guide</Button>
    {!!writable.length && <Button size="sm" disabled={busy || writable.length !== sources.length} onClick={() => void write()}>
      {busy ? "Writing…" : "Write workspace edition · uses the model"}
    </Button>}
  </>;
  return <article aria-label="Workspace briefing" style={{height:"100%", overflowY:"auto", padding:"16px 22px 48px"}}>
    {inShell ? <><ChromeToolbar>{controls}</ChromeToolbar><ChromeActions>{actions}</ChromeActions></>
      : <div className="flex flex-wrap items-center gap-2">{controls}{actions}</div>}
    {!issue ? <p role="status">Reading the workspace edition…</p> : <>
      {!!issue.failed.length && <p role="status">Couldn’t read {issue.failed.join(", ")}.{" "}
        <Button size="xs" variant="secondary" onClick={() => retry(n => n + 1)}>Retry</Button></p>}
      {!items.length && !issue.failed.length && <p>No sources are on for Analysis.</p>}
      {mixed && <p role="status">These sources were written separately. Write the workspace edition to rank them together.</p>}
      {!!incomplete.length && <p role="status">Incomplete coverage · {incomplete.map(i => label(i.source)).join(", ")}. See Sources &amp; guide.</p>}
    </>}
    <div aria-label="Lead story" role="group" ref={setOverview} />
    <div ref={setMetrics} />
    <section className="mt-4 empty:hidden" aria-label={heading}>
      {items.some(i => i.edition.blocks?.some(b => b.type === "decision")) && <h2 className="aug-label mb-2">{heading}</h2>}
      <div className="flex flex-col" ref={setPriorities} />
    </section>
    {overview && metrics && priorities && items.map((item, i) => {
      const {source} = item;
      const key = keyOf(source);
      return <BriefingEdition key={JSON.stringify([key, range, reader, item.edition.generated_at])}
        connectionId={source.connectionId} workspaceId={workspaceId} schema={source.schema}
        onDeepAnalysis={q => onDeepAnalysis(q, source.connectionId)}
        part={{ ...item, lead: i === 0, range, groups, reader, overview, metrics, priorities,
          openRange: next => { if (!busy) setRange(next); },
          follow: items.findIndex(i => i.source.connectionId === source.connectionId) === i,
          schedule: schedule && current === key,
          active: current === key, activate: () => select(key),
          navigation: <nav aria-label="Workspace sources" className="flex flex-wrap gap-2 mb-3">{items.map(({source:s}) =>
            <Button key={keyOf(s)} size="xs" aria-pressed={current === keyOf(s)} variant={current===keyOf(s) ? "secondary" : "ghost"}
              onClick={() => select(keyOf(s))}>{label(s)}</Button>)}</nav>,
          openGuide: () => { select(key); showGuides(true); },
          showGuide: guides && current === key, closeGuide: () => { showGuides(false); setSchedule(false); }, refresh: () => retry(n => n+1) }} />;
    })}
  </article>;
}

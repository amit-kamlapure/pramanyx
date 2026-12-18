"use client";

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

import { Chip, Empty, MUTED, Page, ROW, type Tone } from "@/components/clarity/kit";
import { Said } from "@/components/discover/parts";
import { Button } from "@/components/ui/button";
import { Icon, type IconName } from "@/components/ui/icon";
import { Loading, ReadFailed } from "@/components/ui/states";
import { openInApp } from "@/lib/addressOnce";
import { formatCount, relTime } from "@/lib/format";
import { nextRunWords, openBriefScheduleNext, readSchedules, type ScheduleKind, type ScheduledThing, type Schedules } from "@/lib/schedules";

const ORDER: ScheduleKind[] = ["monitor", "automation", "briefing", "app_subscription", "delivery_trigger"];
const KIND_ICON: Record<ScheduleKind, IconName> = {
  monitor: "monitor", automation: "recurring", briefing: "brief", app_subscription: "apps", delivery_trigger: "send",
};
const STATE_TONE: Record<string, Tone> = { failed: "down", on: "up", muted: "amber", paused: "amber" };

/** Edit: the page it is changed on — a Briefing schedule's Briefing with its Schedule shown. */
function edit(r: ScheduledThing) {
  if (r.kind === "briefing") openBriefScheduleNext();
  openInApp(`/${r.edit}`);
}

function Row({ r, canWrite }: { r: ScheduledThing; canWrite: boolean }) {
  const next = nextRunWords(r.next_run);
  const last = r.last_run_at ? `last ${relTime(r.last_run_at)} ago${r.last_status ? ` · ${r.last_status}` : ""}` : "";
  const line = [r.kind_words, r.connection_name, r.said, next, last].filter(Boolean).join(" · ");
  const below = [r.goes_to && `Goes to: ${r.goes_to}`, r.origin, r.last_error && `Last error: ${r.last_error}`].filter(Boolean).join(" · ");
  return (
    <div className="aug-discover-row" data-testid="schedule-row" data-kind={r.kind} data-state={r.state}>
      <a href={`/${r.edit}`} title={`${r.kind_words} · ${r.name}`} onClick={(e) => { e.preventDefault(); edit(r); }}>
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
      {canWrite && <Button size="xs" variant="outline" title={r.edit_words} onClick={() => edit(r)}>{r.edit_words}</Button>}
    </div>
  );
}

export function SchedulesPage({ workspaceId }: { workspaceId?: string }) {
  // A slow or failed switch must never leave the previous workspace's rows actionable.
  return <WorkspaceSchedules key={workspaceId} workspaceId={workspaceId} />;
}

function WorkspaceSchedules({ workspaceId }: { workspaceId?: string }) {
  const canWrite = !!useMe()?.permissions.includes("resource.write");
  const [got, setGot] = useState<Schedules | null>(null);
  const [failed, setFailed] = useState("");
  const [tries, setTries] = useState(0);
  const [kind, setKind] = useState<ScheduleKind | "">("");
  useEffect(() => {
    let live = true;
    readSchedules(workspaceId)
      .then((s) => { if (live) { setGot(s); setFailed(""); } })
      .catch((e) => { if (live) setFailed(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [workspaceId, tries]);
  const rows = useMemo(() => (got ? got.items.filter((r) => !kind || r.kind === kind) : []), [got, kind]);

  if (failed && !got) return <Page testId="schedules"><ReadFailed what="what runs by itself" error={failed} onRetry={() => setTries((n) => n + 1)} /></Page>;
  if (!got) return <Page testId="schedules"><Loading what="what runs by itself" /></Page>;
  const total = got.items.length;
  return (
    <Page testId="schedules">
      <p className="aug-fs-ui" data-testid="schedules-head" style={{ margin: 0, color: "var(--t2)" }}>
        {total ? [got.on ? `${formatCount(got.on)} on` : "None enabled", got.failed ? `${formatCount(got.failed)} failed last run` : ""].filter(Boolean).join(" · ")
          : got.not_read.length ? "Some schedules could not be loaded" : "No schedules or alerts yet"}
      </p>
      {got.not_read.length > 0 && <Said lines={[`Not read: ${got.not_read.map((k) => got.kind_words[k as ScheduleKind] ?? k).join(", ")}.`]} />}
      {total > 0 && <div role="tablist" aria-label="Kinds" style={{ ...ROW, gap: 4, flexWrap: "wrap" }}>
        <Button role="tab" size="xs" variant={kind === "" ? "secondary" : "ghost"} aria-selected={kind === ""} onClick={() => setKind("")}>
          {`All ${formatCount(total)}`}
        </Button>
        {ORDER.map((k) => (
          <Button key={k} role="tab" size="xs" variant={kind === k ? "secondary" : "ghost"} aria-selected={kind === k}
            data-testid={`schedules-kind-${k}`} onClick={() => setKind(k)}>
            {`${got.kind_words[k]}s${got.counts[k] ? ` ${formatCount(got.counts[k])}` : ""}`}
          </Button>
        ))}
      </div>}
      {total === 0 ? <div style={{ ...ROW, gap: 8, flexWrap: "wrap" }}>
        {canWrite && <Button size="sm" onClick={() => openInApp("/?tab=agentic-ops&layer=automations")}>Set up an automation</Button>}
        <Button size="sm" variant="outline" onClick={() => openInApp("/?tab=monitors")}>Open monitors</Button>
      </div> : <section aria-label="What runs by itself">
        {rows.length === 0
          ? <Empty>{kind && got.not_read.includes(kind) ? "This list could not be loaded."
            : kind === "delivery_trigger" ? <Button size="sm" variant="outline" onClick={() => openInApp("/?tab=operations&layer=actions")}>Open Delivery</Button>
            : "No schedules match this filter."}</Empty>
          : rows.map((r) => <Row canWrite={canWrite} key={`${r.kind}:${r.id}`} r={r} />)}
      </section>}
    </Page>
  );
}

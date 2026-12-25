"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { rankContributions, workspaceSources, type BriefingConnection } from "@/components/brief/workspaceSources";
import { measureRange, readBriefingEdition } from "@/lib/api";
import { utcDayWords } from "@/lib/format";
import { useEditionDay } from "@/components/brief/useEditionDay";
import { dailyFigures, headline } from "@/components/brief/dailyFigures";
import { inPlace } from "@/components/discover/parts";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { openInApp } from "@/lib/addressOnce";
import { KIND_ICON, readDiscoverItems, type DiscoverItem } from "@/lib/discover";
import { withUniqueKeys } from "@/lib/listKeys";
import { type Profile, useExperience } from "@/lib/profiles";
import { openBriefScheduleNext } from "@/lib/schedules";
import { searchVisibility, useSearchVisibility } from "@/lib/searchVisibility";
import styles from "./Home.module.css";

type Pin = Profile["pins"][number];
const destination = { canvas: "canvases", dashboard: "dashboards", agent: "agentic-ops" } as const;
const types = { canvas: "Data Canvas", dashboard: "Dashboard", agent: "Agent" };
const row = { flex: "1 1 100%", minWidth: 0, display: "flex", alignItems: "center", flexWrap: "wrap", gap: 6 } as const;
const pinKey = (p: Pin) => JSON.stringify([p.kind, p.conn, p.id]);

// A profile can be assigned across workspaces. Resolve against this reader's visible assets
// before showing any label. Dashboard ids in Discover include owner and connection.
function matches(pin: Pin, item: DiscoverItem) {
  if (item.kind !== pin.kind || (pin.conn && item.connection_id !== pin.conn)) return false;
  if (pin.kind === "dashboard") {
    if (!pin.conn) return false;
    const target = new URLSearchParams(item.href.split("?")[1]).get("dashboard");
    return target === pin.id;
  }
  return item.id === pin.id && (pin.kind !== "agent" || item.state === "on");
}

export function useHomePins(active: boolean) {
  const { workspace, profile } = useExperience();
  const access = useSearchVisibility();
  const targets = useMemo(() => active && profile.widgets.includes("pins")
    ? profile.pins.filter(p => Object.hasOwn(destination, p.kind) && access.kind(p.kind))
    : [], [active, profile, access]);
  const scope = JSON.stringify([workspace, access.key, targets]);
  const [resolved, setResolved] = useState<{ scope: string; found: Map<string, string> }>();
  const available = resolved?.scope === scope ? resolved.found : undefined;

  useEffect(() => {
    if (!targets.length) return;
    let live = true;
    const found = new Map<string, string>();
    async function resolve(kind: Pin["kind"]) {
      const wanted = targets.filter(p => p.kind === kind);
      let cursor = 0;
      while (live) {
        const page = await readDiscoverItems({ kind, workspaceId: workspace, cursor, limit: 200 });
        for (const pin of wanted) {
          const item = page.items.find(item => matches(pin, item));
          if (item) found.set(pinKey(pin), item.connection_name);
        }
        if (!page.next_cursor || page.next_cursor <= cursor || wanted.every(p => found.has(pinKey(p)))) break;
        cursor = page.next_cursor;
      }
    }
    Promise.allSettled([...new Set(targets.map(p => p.kind))].map(resolve))
      .then(() => { if (live) setResolved({ scope, found }); });
    return () => { live = false; };
  }, [targets, workspace, scope]);

  const shown = targets.filter(p => available?.has(pinKey(p)));
  return { shown, available, total: targets.length,
    isPinned: (item: DiscoverItem) => shown.some(pin => matches(pin, item)) };
}

export function Pinned({ shown, available, total }: ReturnType<typeof useHomePins>) {
  if (!total) return null;
  const address = (pin: Pin) => {
    const params = new URLSearchParams({ tab: destination[pin.kind] });
    if (pin.conn) params.set("conn", pin.conn);
    if (pin.kind === "canvas") params.set("tab", "canvas-workspace");
    if (pin.kind === "agent") {
      params.set("layer", "agents");
      params.set("kind", "custom");
    }
    params.set(pin.kind, pin.id);
    return `/?${params}`;
  };


  return (
    <section aria-label="Pinned" aria-busy={!available} className={styles.pins}>
      <div className={styles.heading}>
        <Icon name="pin" size={16} />
        <h2 className="aug-section-title">Pinned</h2>
        {shown.length < total && <span role="status" className="aug-fs-xs" style={{ color: "var(--t3)" }}>
          {available ? "Some pins are unavailable here." : "Checking pins…"}
        </span>}
      </div>
      <div className={styles.shortcuts}>
        {withUniqueKeys(shown, pinKey).map(([key, p]) => {
          const href = address(p);
          const title = [p.label, types[p.kind], available?.get(pinKey(p))].filter(Boolean).join(" · ");
          return (
            <a key={key} className={styles.pin} data-kind={p.kind} href={href}
              title={title} aria-label={title}
              onClick={e => inPlace(e, () => openInApp(href))}>
              <span className={styles.symbol}><Icon name={KIND_ICON[p.kind]} size={18} /></span>
              <span className={`aug-fs-chrome ${styles.name}`}>{p.label}</span>
              <Icon name="chevr" size={14} />
            </a>
          );
        })}
      </div>
    </section>
  );
}

// A single link on Home, scoped to the signed-in reader. Leave the whole edition in Briefing.
function DailyHeadline({ connections, workspace }: { connections: BriefingConnection[]; workspace: string }) {
  // Keyed by workspace membership and reader below, not the shell's latest array instance.
  const members = useRef(connections);
  const { profile } = useExperience();
  const [summary, setSummary] = useState("");
  useEffect(() => {
    let live = true;
    const day = { preset: "yesterday" } as const;
    async function load() {
      const { sources } = await workspaceSources(members.current);
      if (!live) return;
      const results = await Promise.allSettled(sources.map(async source => ({
        source, edition: await readBriefingEdition(source.connectionId, day, undefined, source.schema, workspace),
      })));
      if (!live) return;
      const items = results.flatMap(r => r.status === "fulfilled" && !r.value.edition.off ? [r.value] : []);
      const first = rankContributions(items, profile.focus)[0];
      if (!first) return;
      const { edition, source: { connectionId, schema } } = first;
      if (sources.length > 1) {
        const count = items.filter(i => i.edition.built).length;
        setSummary(count + " of " + sources.length + " sources ready");
        return;
      }
      if (edition.built) {
        setSummary(`Edition ready · ${utcDayWords(edition.period.start)}`);
        return;
      }
      const read = await measureRange(connectionId, day, schema, workspace, true);
      if (!live) return;
      const lead = dailyFigures(read)[0];
      if (!lead) return;
      const label = read.daily && !read.daily.published ? "Draft guide · " : "";
      setSummary(label + utcDayWords(read.period.start) + " · " + headline(lead) +
        (lead.status !== "final" ? " (preliminary)" : "") +
        (read.daily?.business ? " · " + read.daily.business : ""));
    }
    load().catch(() => { /* The link still opens the full status in Briefing. */ });
    return () => { live = false; };
  }, [profile.focus, workspace]);
  return summary ? <span className="aug-fs-chrome" style={{flex: "1 1 300px"}}>{summary}</span> : null;
}

export function ProfileBriefing({ connections, onDraft }: {
  connections: BriefingConnection[]; onDraft: (q: string) => void;
}) {
  const experience = useExperience();
  const { profile, ready, allows } = experience;
  const day = useEditionDay(ready && !!connections.length && allows("intelligence"));
  if (!ready || !allows("intelligence")) return null;
  const configured = profile.widgets.includes("briefing");
  const access = searchVisibility(experience);
  const topics = [...new Set(profile.subscriptions.map(t => t.trim()).filter(Boolean))];
  const openBriefing = () => openInApp("/?tab=intelligence&layer=briefing");
  return (
    <section aria-label="Briefing" className={styles.briefing}>
      <div style={row}>
        <Button size="xs" variant="secondary" onClick={openBriefing}>
          <Icon name="brief" size={13} />{profile.labels.intelligence || "Daily briefing"}
        </Button>
        {!!connections.length && <DailyHeadline key={JSON.stringify([experience.scope, connections, day])} connections={connections} workspace={experience.workspace} />}
        {configured && profile.focus.length > 0 && <span className="aug-fs-sm" style={{ color: "var(--t2)", overflowWrap: "anywhere" }}>
          {profile.focus.join(" · ")}
        </span>}
        {configured && !!connections.length && allows("schedules") && (
          <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} onClick={() => { openBriefScheduleNext(); openBriefing(); }}>
            Schedule Briefing
          </Button>
        )}
      </div>
      {configured && topics.length > 0 && <div style={row}>
        <span className="aug-label">Suggested topics</span>
        {topics.map(topic => {
          const question = `What changed in ${topic} this week?`;
          return access.chat && !access.blocked(question) ? (
            <Button key={topic} size="xs" variant="outline" title="Draft a question" style={{ maxWidth: "100%" }}
              onClick={() => onDraft(question)}><span className="truncate">{topic}</span></Button>
          ) : <span key={topic} className="aug-fs-sm">{topic}</span>;
        })}
      </div>}
    </section>
  );
}

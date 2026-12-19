"use client";

import { useEffect, useMemo, useState } from "react";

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

export function ProfileBriefing({ connectionId, onDraft }: {
  connectionId: string; onDraft: (q: string) => void;
}) {
  const experience = useExperience();
  const { profile, ready, allows } = experience;
  if (!ready || !profile.widgets.includes("briefing") || !allows("intelligence")) return null;
  const access = searchVisibility(experience);
  const topics = [...new Set(profile.subscriptions.map(t => t.trim()).filter(Boolean))];
  const openBriefing = () => openInApp("/?tab=intelligence");
  return (
    <section aria-label="Briefing" className={styles.briefing}>
      <div style={row}>
        <Button size="xs" variant="secondary" onClick={openBriefing}>
          <Icon name="brief" size={13} />{profile.labels.intelligence || "Briefing"}
        </Button>
        {profile.focus.length > 0 && <span className="aug-fs-sm" style={{ color: "var(--t2)", overflowWrap: "anywhere" }}>
          {profile.focus.join(" · ")}
        </span>}
        {connectionId && allows("schedules") && (
          <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} onClick={() => { openBriefScheduleNext(); openBriefing(); }}>
            Schedule Briefing
          </Button>
        )}
      </div>
      {topics.length > 0 && <div style={row}>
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

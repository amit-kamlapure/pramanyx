"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { openInApp } from "@/lib/addressOnce";
import { KIND_ICON, readDiscoverItems, type DiscoverItem } from "@/lib/discover";
import { withUniqueKeys } from "@/lib/listKeys";
import { type Profile, useExperience } from "@/lib/profiles";
import { openBriefScheduleNext } from "@/lib/schedules";
import { searchVisibility } from "@/lib/searchVisibility";

type Pin = Profile["pins"][number];
const destination = { canvas: "canvases", dashboard: "dashboards", agent: "agentic-ops" } as const;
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

function Pinned({ pins: configured, workspace }: { pins: Pin[]; workspace: string }) {
  // The parent keys this list by visibility and pin contents, including the order.
  const [pins] = useState(configured);
  const [available, setAvailable] = useState<Set<string>>();
  useEffect(() => {
    let live = true;
    const found = new Set<string>();
    async function resolve(kind: Pin["kind"]) {
      const wanted = pins.filter(p => p.kind === kind);
      let cursor = 0;
      while (live) {
        const page = await readDiscoverItems({ kind, workspaceId: workspace, cursor, limit: 200 });
        for (const pin of wanted) {
          if (page.items.some(item => matches(pin, item))) found.add(pinKey(pin));
        }
        if (!page.next_cursor || page.next_cursor <= cursor || wanted.every(p => found.has(pinKey(p)))) break;
        cursor = page.next_cursor;
      }
    }
    Promise.allSettled([...new Set(pins.map(p => p.kind))].map(resolve))
      .then(() => { if (live) setAvailable(found); });
    return () => { live = false; };
  }, [pins, workspace]);

  const launch = (pin: Pin) => {
    const params = new URLSearchParams({ tab: destination[pin.kind] });
    if (pin.conn) params.set("conn", pin.conn);
    if (pin.kind === "canvas") params.set("tab", "canvas-workspace");
    if (pin.kind === "agent") {
      params.set("layer", "agents");
      params.set("kind", "custom");
    }
    params.set(pin.kind, pin.id);
    if (pin.kind === "canvas") window.location.assign(`/?${params}`);
    else openInApp(`/?${params}`);
  };

  const shown = pins.filter(p => available?.has(pinKey(p)));
  return (
    <section aria-label="Pinned" style={row}>
      <span className="aug-label">Pinned</span>
      {withUniqueKeys(shown, pinKey).map(([key, p]) => (
        <Button key={key} size="xs" variant="outline" onClick={() => launch(p)}
          style={{ maxWidth: "100%" }} title={p.label}>
          <Icon name={KIND_ICON[p.kind]} size={13} /><span className="truncate">{p.label}</span>
        </Button>
      ))}
      {shown.length < pins.length && <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
        {available ? "Some pins are unavailable here." : "Checking pins…"}
      </span>}
    </section>
  );
}

export function ProfileWidgets({ widget, connectionId, onDraft }: {
  widget: "pins" | "briefing"; connectionId: string; onDraft: (q: string) => void;
}) {
  const experience = useExperience();
  const { profile, ready, allows, workspace } = experience;
  if (!ready || !profile.widgets.includes(widget)) return null;
  const access = searchVisibility(experience);
  if (widget === "pins") {
    const pins = profile.pins.filter(p => Object.hasOwn(destination, p.kind) && access.kind(p.kind));
    return pins.length ? <Pinned key={JSON.stringify([access.key, pins])} workspace={workspace} pins={pins} /> : null;
  }
  if (!allows("intelligence")) return null;
  const topics = [...new Set(profile.subscriptions.map(t => t.trim()).filter(Boolean))];
  const openBriefing = () => openInApp("/?tab=intelligence");
  return (
    <section aria-label="Briefing" style={row}>
      <Button size="xs" variant="secondary" onClick={openBriefing}>
        <Icon name="brief" size={13} />{profile.labels.intelligence || "Briefing"}
      </Button>
      {profile.focus.length > 0 && <span className="aug-fs-sm" style={{ color: "var(--t2)", overflowWrap: "anywhere" }}>
        {profile.focus.join(" · ")}
      </span>}
      {topics.length > 0 && <>
        <span className="aug-label">Suggested topics</span>
        {topics.map(topic => {
          const question = `What changed in ${topic} this week?`;
          return access.chat && !access.blocked(question) ? (
            <Button key={topic} size="xs" variant="outline" title="Draft a question" style={{ maxWidth: "100%" }}
              onClick={() => onDraft(question)}><span className="truncate">{topic}</span></Button>
          ) : <span key={topic} className="aug-fs-sm">{topic}</span>;
        })}
      </>}
      {connectionId && allows("schedules") && (
        <Button size="xs" variant="ghost" onClick={() => { openBriefScheduleNext(); openBriefing(); }}>
          Schedule Briefing
        </Button>
      )}
    </section>
  );
}

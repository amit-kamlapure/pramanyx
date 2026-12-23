"use client";

/**
 * Find anything Discover lists by its name or by what it means (`GET /discover/search`, the plan's D3). One finder for
 * every place that picks a thing: a Definition's related assets, and "Add to this Area" on an Area's page (D4).
 */
import { useEffect, useState } from "react";

import { MUTED } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { useSearchVisibility } from "@/lib/searchVisibility";
import { KIND_ICON, KIND_WORDS, readDiscoverSearch, type DiscoverItem } from "@/lib/discover";

export function DiscoverFinder({ label, placeholder, onPick, onClose, taken, connectionId = "", kind, note, testId = "discover-finder" }: {
  /** The search box's name, as a reader of the page hears it. */
  label: string;
  placeholder: string;
  onPick: (item: DiscoverItem) => void;
  onClose: () => void;
  /** What is already there, left out of what is found. */
  taken?: (item: DiscoverItem) => boolean;
  connectionId?: string;
  kind?: DiscoverItem["kind"];
  /** What a found thing says beside its kind, when the place picking it has something to add ("in Returns"). */
  note?: (item: DiscoverItem) => string;
  testId?: string;
}) {
  const [q, setQ] = useState("");
  const access = useSearchVisibility();
  const search = access.can("discover") && !access.blocked(q) && q.trim() ? q : "";
  const scope = JSON.stringify([access.key, connectionId, search, kind]);
  const [result, setFound] = useState<{ scope: string; items: DiscoverItem[] } | null>(null);
  const found = result?.scope === scope ? result.items : null;
  useEffect(() => {
    if (!search) return;
    let alive = true;
    const t = window.setTimeout(() => {
      readDiscoverSearch({ q: search, connectionId, kind, limit: 8 }).then((r) => { if (alive) setFound({ scope, items: r.items }); })
        .catch(() => { if (alive) setFound({ scope, items: [] }); });
    }, 250);
    return () => { alive = false; window.clearTimeout(t); };
  }, [search, connectionId, scope, kind]);
  if (!access.can("discover")) return null;
  const shown = (found ?? []).filter((i) => (!kind || kind === i.kind) && access.item(i) && !taken?.(i));
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4, maxWidth: 640 }} data-testid={testId}>
      <Input bespoke autoFocus aria-label={label} placeholder={access.blocked(placeholder) ? "Search by name or meaning" : placeholder}
        value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") onClose(); }} />
      {shown.map((i) => (
        <Button key={`${i.kind}:${i.id}`} size="xs" variant="ghost" style={{ justifyContent: "flex-start", gap: 8, height: "auto", padding: "4px 6px" }}
          onClick={() => { onPick(i); setQ(""); }}>
          <Icon name={KIND_ICON[i.kind]} size={13} /><span>{i.name}</span>
          <span className="aug-fs-xs" style={MUTED}>
            {KIND_WORDS[i.kind][0]}{i.connection_name ? ` · ${i.connection_name}` : ""}{note?.(i) ? ` · ${note(i)}` : ""}
          </span>
        </Button>
      ))}
      {(found || (q.trim() && !search)) && !shown.length && <span className="aug-fs-xs" style={MUTED}>Nothing found by that name or meaning.</span>}
      <div><Button size="xs" variant="link" onClick={onClose}>Done</Button></div>
    </div>
  );
}

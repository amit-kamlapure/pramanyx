"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Loading } from "@/components/ui/states";
import {
  KIND_TITLES, OTHER, mayPlace, readDiscoverItems,
  type DiscoverAreaPage, type DiscoverItem, type DiscoverItems, type DiscoverKind,
} from "@/lib/discover";
import { countNoun } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";
import { useSearchVisibility } from "@/lib/searchVisibility";
import { Field, errorText } from "./authoring";

// /discover/placement accepts tables, metrics and semantic.areas.ARTIFACT_KINDS.
// Definitions choose their own Area. Saved queries have no placement API.
const placeable = [
  "agent", "metric", "table", "dashboard", "canvas", "schedule", "document", "sheet", "trusted_query",
] as const satisfies readonly DiscoverKind[];
type Kind = typeof placeable[number];

interface PickerProps {
  page: DiscoverAreaPage;
  connectionId: string;
  workspaceId?: string;
  busy: boolean;
  onPick: (item: DiscoverItem) => void;
}

// Discover also returns workspace agents and documents with no connection,
// and shared spreadsheets on the platform's dedicated sheets connection.
function inScope(item: DiscoverItem, connectionId: string) {
  return item.connection_id === connectionId ||
    (!item.connection_id && (item.kind === "agent" || item.kind === "document")) ||
    (item.kind === "sheet" && item.connection_id === "sheets");
}

export function DomainAssetPicker(props: PickerProps) {
  const access = useSearchVisibility();
  const choices = placeable.filter(access.kind);
  const [kind, setKind] = useState<Kind>(choices[0]);
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  if (!choices.length) return <span>Your profile has no asset types available to add.</span>;
  const q = query.trim();
  return <>
    <Field label="Asset type">
      <SelectField aria-label="Asset type" disabled={props.busy} value={kind} onChange={e => {
        setKind(e.target.value as Kind); setCursor(0); setQuery("");
      }}>
        {choices.map(k => <option key={k} value={k}>{KIND_TITLES[k]}</option>)}
      </SelectField>
    </Field>
    <Field label="Find by name or description">
      <Input type="search" maxLength={200} disabled={props.busy} value={query}
        onChange={e => { setQuery(e.target.value); setCursor(0); }} />
    </Field>
    {q && access.blocked(q) ? <span>This search is unavailable in your profile.</span> :
      <Matches key={JSON.stringify([kind, q, cursor])} {...props} kind={kind} q={q} cursor={cursor} go={setCursor} />}
  </>;
}

const limit = 20;
function Matches({ page, connectionId, workspaceId, kind, q, cursor, go, busy, onPick }: PickerProps & {
  kind: Kind; q: string; cursor: number; go: (cursor: number) => void;
}) {
  const access = useSearchVisibility();
  const [result, setResult] = useState<DiscoverItems>();
  const [problem, setProblem] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [chosen, choose] = useState<DiscoverItem>();
  useEffect(() => {
    let live = true;
    const timer = window.setTimeout(() => {
      readDiscoverItems({ kind, connectionId, workspaceId, q, sort: "name", cursor, limit })
        .then(r => { if (live) setResult(r); })
        .catch(e => { if (live) setProblem(errorText(e)); });
    }, q ? 250 : 0);
    return () => { live = false; window.clearTimeout(timer); };
  }, [connectionId, workspaceId, kind, q, cursor, attempt]);

  if (problem) return <div role="alert">{problem} <Button variant="outline" onClick={() => {
    setProblem(""); setAttempt(n => n + 1);
  }}>Retry</Button></div>;
  if (!result) return <Loading inline what={KIND_TITLES[kind]} />;

  const visible = result.items.filter(i => i.kind === kind && inScope(i, connectionId) && access.item(i));
  const candidates = visible.filter(i => !i.detail?.page_id && i.area !== page.area.id && mayPlace(page, i));
  // A metric's placement is shared across datasets with the same connection/name.
  const rows = new Map(candidates.map(i => [i.id, i]));
  const next = result.next_cursor;
  const withheld = result.withheld[kind] ?? 0;
  return <>
    {kind === "document" && <span>Choose an uploaded file here. To move a published page, change its domain in Pages.</span>}
    {!page.can_curate && <span>Only assets you own can be added here.</span>}
    {kind === "metric" && <span>Placement applies to every dataset with the same metric name on this connection.</span>}
    {withUniqueKeys(result.said, s => s).map(([key, s]) => <span key={key} role="status">{s}</span>)}
    {withheld > 0 && <span>{countNoun(withheld, "asset")} withheld by access rules.</span>}
    {visible.length < result.items.length && <span>Some results are outside this scope or profile.</span>}
    {visible.some(i => i.area === page.area.id) && <span>Assets already here are omitted.</span>}
    {!rows.size && <span>No eligible matches on this page.</span>}
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: 4, maxHeight: 280, overflowY: "auto" }}>
      {Array.from(rows.values(), item =>
        <Button key={item.id} variant={chosen === item ? "secondary" : "ghost"} aria-pressed={chosen === item}
          disabled={busy} onClick={() => choose(item)}
          style={{ justifyContent: "flex-start", height: "auto", padding: 6, textAlign: "left", whiteSpace: "normal" }}>
          <span style={{ overflowWrap: "anywhere" }}>{item.name}
            <span className="aug-fs-xs" style={{ display: "block", color: "var(--t2)" }}>
              {[item.connection_name || "Workspace", item.owner, kind === "metric" ? item.id : item.line].filter(Boolean).join(" · ")}
            </span>
          </span>
        </Button>)}
    </div>
    {(cursor > 0 || next != null) && <div style={{ display: "flex", gap: 8 }}>
      <Button variant="outline" disabled={busy || !cursor} onClick={() => go(Math.max(0, cursor - limit))}>Previous</Button>
      <Button variant="outline" disabled={busy || next == null} onClick={() => next != null && go(next)}>Next</Button>
    </div>}
    {chosen && <>
      {chosen.area && chosen.area !== OTHER && <span>This moves {chosen.name} from {chosen.area} to {page.area.name}.</span>}
      <Button disabled={busy} onClick={() => onPick(chosen)}>{busy ? "Adding…" : "Add selected asset"}</Button>
    </>}
  </>;
}

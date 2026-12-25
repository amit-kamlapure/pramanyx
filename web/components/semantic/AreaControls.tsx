"use client";

/**
 * The organisation's word on its areas (the ontology study, Phase 1, 2026-11-17): who owns an area and where it sits,
 * a new area a curator declares, and where a person places a table. The server decides who may — a curator declares
 * and owns, anyone who edits the semantic layer places — and its refusal is said here.
 */
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { IconPicker } from "@/components/ui/icon-picker";
import { Input } from "@/components/ui/input";
import { PeopleField } from "@/components/ui/people-field";
import { SelectField } from "@/components/ui/select";
import {
  declarationsOf, placeInArea, readSuggestedAreas, saveAreas, setNotAnArea,
  type AreaPlaced, type BusinessArea, type SuggestedArea,
} from "@/lib/areas";
import { AREA_ICON_PICKER, areaIcon, findAreaIcons } from "@/lib/areaIcons";
import { saveDiscoverArea } from "@/lib/discover";
import { countNoun } from "@/lib/format";

const MUTED = { color: "var(--t2)" };

/** An area's owners and place, set by a curator; saved as the organisation's whole declaration. */
export function AreaOwnersEditor({ connId, schema, areas, area, onSaved }: {
  connId: string; schema?: string; areas: BusinessArea[]; area: BusinessArea; onSaved: (areas: BusinessArea[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [business, setBusiness] = useState<string[]>(area.business_owners);
  const [technical, setTechnical] = useState<string[]>(area.technical_owners);
  const [parent, setParent] = useState(area.parent);
  const [icon, setIcon] = useState(areaIcon(area.icon));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!open) return <Button size="xs" variant="outline" onClick={() => setOpen(true)}>Contacts and place</Button>;
  const save = async () => {
    setBusy(true); setError("");
    try {
      const rest = declarationsOf(areas).filter((d) => d.id !== area.id);
      const mine = { id: area.id, ...(area.source === "organisation" ? { name: area.name, question: area.question } : {}),
                     parent, business_owners: business, technical_owners: technical };
      let saved = await saveAreas(connId, [...rest, mine], schema);
      if (icon !== areaIcon(area.icon)) {
        // the icon is curated on the Area's own page, and the list save keeps what is stored there — so it is saved
        // through that page's door, which holds the same rule of who may (its contacts, else an admin)
        await saveDiscoverArea(area.id, { icon });
        saved = saved.map((a) => (a.id === area.id ? { ...a, icon } : a));
      }
      onSaved(saved);
      setOpen(false);
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  return (
    <div style={{ display: "grid", gridTemplateColumns: "160px 1fr", gap: 8, alignItems: "center", margin: "6px 0" }} data-testid="area-owners-editor">
      <span className="aug-fs-sm" style={MUTED}>Icon</span>
      <span>
        <IconPicker value={icon} onChange={setIcon} groups={AREA_ICON_PICKER} find={findAreaIcons} label={`Icon for ${area.name}`}
          testId={`area-icon-${area.id}`} />
      </span>
      <label className="aug-fs-sm" htmlFor={`owners-${area.id}`} style={MUTED}>Business contacts</label>
      <PeopleField acceptTypedContact id={`owners-${area.id}`} label="Business contacts" value={business} onChange={setBusiness}
        placeholder="who answers for what it means — a name or an email" />
      <label className="aug-fs-sm" htmlFor={`tech-${area.id}`} style={MUTED}>Technical contacts</label>
      <PeopleField acceptTypedContact id={`tech-${area.id}`} label="Technical contacts" value={technical} onChange={setTechnical}
        placeholder="who answers for its data — a name or an email" />
      <label className="aug-fs-sm" htmlFor={`parent-${area.id}`} style={MUTED}>Sits under</label>
      <SelectField id={`parent-${area.id}`} value={parent} onChange={(e) => setParent(e.target.value)}>
        <option value="">nothing — at the top</option>
        {areas.filter((a) => a.id !== area.id).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
      </SelectField>
      <span />
      <span style={{ display: "inline-flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
        <Button size="xs" disabled={busy} onClick={() => void save()}>Save</Button>
        <Button size="xs" variant="ghost" disabled={busy} onClick={() => setOpen(false)}>Cancel</Button>
        {error && <span className="aug-fs-xs" role="alert" style={{ color: "var(--red4)" }}>{error}</span>}
      </span>
    </div>
  );
}

/** A curator declares an area the industry's map does not have. Opened by its own button, or — given `open` — by a
 *  menu elsewhere (the Coverage section's ⋯, 2026-11-20), when it draws nothing until opened. */
export function DeclareArea({ connId, schema, areas, onSaved, open: given, onOpenChange }: {
  connId: string; schema?: string; areas: BusinessArea[]; onSaved: (areas: BusinessArea[]) => void;
  open?: boolean; onOpenChange?: (open: boolean) => void;
}) {
  const [own, setOwn] = useState(false);
  const open = given ?? own;
  const setOpen = (v: boolean) => { if (given === undefined) setOwn(v); onOpenChange?.(v); };
  const [name, setName] = useState("");
  const [question, setQuestion] = useState("");
  const [parent, setParent] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!open) return given === undefined ? <Button size="xs" variant="ghost" onClick={() => setOpen(true)}>Declare an area</Button> : null;
  const id = name.trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60);
  const save = async () => {
    setBusy(true); setError("");
    try {
      onSaved(await saveAreas(connId, [...declarationsOf(areas), { id, name: name.trim(), question: question.trim(), parent }], schema));
      setOpen(false); setName(""); setQuestion(""); setParent("");
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  return (
    <span style={{ display: "inline-flex", gap: 6, alignItems: "center", flexWrap: "wrap" }} data-testid="declare-area">
      <Input aria-label="Area name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Its name" style={{ width: 180 }} />
      <Input aria-label="Its question" value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="The question it answers" style={{ width: 240 }} />
      <SelectField aria-label="Sits under" value={parent} onChange={(e) => setParent(e.target.value)}>
        <option value="">at the top</option>
        {areas.map((a) => <option key={a.id} value={a.id}>under {a.name}</option>)}
      </SelectField>
      <Button size="xs" disabled={busy || !id} onClick={() => void save()}>Declare</Button>
      <Button size="xs" variant="ghost" disabled={busy} onClick={() => setOpen(false)}>Cancel</Button>
      {error && <span className="aug-fs-xs" role="alert" style={{ color: "var(--red4)" }}>{error}</span>}
    </span>
  );
}

/** Where a person places one table: an area of the connection, or none (left to the evidence). */
export function AreaPlacement({ connId, schema, table, areas, placed, onPlaced }: {
  connId: string; schema?: string; table: string; areas: BusinessArea[]; placed: AreaPlaced | null;
  onPlaced: (area: string | null) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const change = async (area: string) => {
    setBusy(true); setError("");
    try { onPlaced(await placeInArea(connId, { kind: "table", ref: table, area, schema_name: schema ?? "" })); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  return (
    <span style={{ display: "inline-flex", gap: 6, alignItems: "center" }} data-testid="area-placement">
      <SelectField aria-label={`The area ${table} serves`} disabled={busy} value={placed?.area ?? ""}
        title={placed ? `Placed by ${placed.by.replace(/^user:/, "")}` : "Placed by its name and the metrics that read it, until a person places it"}
        onChange={(e) => void change(e.target.value)}>
        <option value="">Area: by evidence</option>
        {areas.map((a) => <option key={a.id} value={a.id}>Area: {a.name}</option>)}
      </SelectField>
      {error && <span className="aug-fs-xs" role="alert" style={{ color: "var(--red4)" }}>{error}</span>}
    </span>
  );
}

/**
 * The areas the model suggests from its own labels for the data (punch list 87, 2026-11-18): what the ontology's enricher
 * called each entity's business area, where no area answers to it yet. A curator declares one — it is then an area like
 * any other — or says it is not one, and it is not suggested again. Nothing here is an area until a person says so.
 */
export function SuggestedAreas({ connId, schema, areas, onSaved }: {
  connId: string; schema?: string; areas: BusinessArea[]; onSaved: (areas: BusinessArea[]) => void;
}) {
  const [suggested, setSuggested] = useState<SuggestedArea[] | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    readSuggestedAreas(connId, schema).then((s) => { if (live) setSuggested(s); }).catch(() => { if (live) setSuggested([]); });
    return () => { live = false; };
  }, [connId, schema]);
  if (!suggested?.length) return null;
  const gone = (label: string) => setSuggested((was) => (was ?? []).filter((s) => s.label !== label));
  const declare = async (s: SuggestedArea) => {
    setBusy(s.label); setError("");
    try {
      onSaved(await saveAreas(connId, [...declarationsOf(areas), { id: s.id, name: s.label, question: "", parent: "" }], schema));
      gone(s.label);
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(""); }
  };
  const notOne = async (s: SuggestedArea) => {
    setBusy(s.label); setError("");
    try { await setNotAnArea(connId, s.label); gone(s.label); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(""); }
  };
  return (
    <div data-testid="suggested-areas" style={{ display: "flex", flexDirection: "column", gap: 6, margin: "0 0 12px" }}>
      <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
        Suggested by the model, from what it called the data. An area only once you declare it.
      </span>
      {suggested.map((s) => (
        <span key={s.id} data-testid="suggested-area" style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <span className="aug-fs-chrome" style={{ color: "var(--t1)", fontWeight: 500 }}>{s.label}</span>
          <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>
            {countNoun(s.tables.length, "table")}{s.tables.length ? `: ${s.tables.slice(0, 4).join(", ")}${s.tables.length > 4 ? "…" : ""}` : ""}
          </span>
          <Button size="xs" variant="outline" disabled={!!busy} onClick={() => void declare(s)}>Declare it</Button>
          <Button size="xs" variant="ghost" disabled={!!busy} onClick={() => void notOne(s)}>Not an area</Button>
        </span>
      ))}
      {error && <span className="aug-fs-xs" role="alert" style={{ color: "var(--red4)" }}>{error}</span>}
    </div>
  );
}

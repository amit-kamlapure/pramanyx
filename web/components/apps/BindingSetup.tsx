"use client";

import { withUniqueKeys } from "@/lib/listKeys";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { type DeclaredAction, getDeclaredActions } from "@/lib/objects";
import { addRow, createBlank, isWithheld, listSheets, readSheet, type Sheet, type SheetColumn } from "@/lib/sheets";
import { type AppBinding, type AppEdits, type AppSetting } from "@/lib/apps/edits";
import styles from "./LiveData.module.css";

export function SheetChoice({ value, onPick }: { value: string; onPick: (id: string) => void }) {
  const [options, setOptions] = useState<{ id: string; name: string }[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    listSheets().then(r => {
      if (live) setOptions(r.sheets.flatMap(s => isWithheld(s) ? [] : [{ id: s.id, name: s.name }]));
    }, e => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, [value]);
  return <label>Source sheet
    <SelectField aria-label="Source sheet" value={value} onChange={e => onPick(e.target.value)}>
      <option value="">Choose a sheet</option>
      {value && !options.some(s => s.id === value) && <option value={value}>Linked sheet</option>}
      {options.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
    </SelectField>
    {error && <span role="alert">{error}</span>}
  </label>;
}

function matches(s: AppSetting, c: SheetColumn) {
  return typeof s.fallback === "number" ? ["number","money"].includes(c.kind)
    : typeof s.fallback === "boolean" ? c.kind === "yesno" : ["text","choice"].includes(c.kind);
}

export function BindingSetup({ connectionId, appId, settings, draft, onDraft }: {
  connectionId: string; appId: string; settings: AppSetting[]; draft: AppEdits; onDraft: (next: AppEdits) => void;
}) {
  const b = draft.binding ?? { sheet: "", fields: [], settings: {}, action: "" };
  const [open, setOpen] = useState(!!draft.binding);
  const [sheet, setSheet] = useState<Sheet>();
  const [actions, setActions] = useState<DeclaredAction[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const unique = [...new Map(settings.map(s => [s.name, s])).values()].slice(0,32);
  const put = (patch: Partial<AppBinding>) => {
    const next = { ...b, ...patch };
    onDraft({ ...draft, binding: next.sheet || next.action ? next : undefined });
  };
  useEffect(() => {
    if (!open) return;
    let live = true;
    getDeclaredActions(connectionId).then(all => {
      if (live) setActions(Object.values(all).filter(a => a.kind !== "query"));
    }, e => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, [connectionId, open]);
  useEffect(() => {
    if (!b.sheet) return;
    let live = true;
    readSheet(b.sheet).then(s => { if (live) setSheet(s); }, e => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, [b.sheet]);
  const choose = async (id: string) => {
    setError("");
    if (!id) { put({sheet:"", fields:[], settings:{}}); return; }
    setBusy(true);
    try {
      const s = await readSheet(id);
      const fields = s.columns.filter(c => !c.hidden).slice(0,8).map(c => c.id);
      if (!fields.length) throw new Error("This sheet has no visible fields.");
      setSheet(s);
      put({ sheet:id, fields, settings:{} });
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };
  const create = async () => {
    setBusy(true); setError("");
    let created = "";
    try {
      const s = (await createBlank(name, unique.map(v => ({ name:v.label || v.name,
        kind:typeof v.fallback === "number" ? "number" : typeof v.fallback === "boolean" ? "yesno" : "text" })))).sheets[0];
      created = s.name;
      await addRow(s.id, Object.fromEntries(unique.map((v,i) => [s.columns[i].id, draft.settings[v.name] ?? v.fallback])));
      setSheet(s);
      put({ sheet:s.id, fields:s.columns.map(c => c.id), settings:Object.fromEntries(unique.map((v,i) => [v.name,s.columns[i].id])) });
      setName("");
    } catch (e) { setError((created ? "Created " + created + ". Could not initialize its inputs. " : "") + String(e)); }
    finally { setBusy(false); }
  };
  const columns = sheet?.id === b.sheet ? sheet.columns.filter(c => !c.hidden) : [];
  return <div className={styles.setup}>
    <Button size="sm" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide live data" : "Link live data"}</Button>
    {open && <fieldset disabled={busy} className={styles.stack}>
      <SheetChoice value={b.sheet} onPick={choose} />
      {!b.sheet && unique.length > 0 && <>
        <label>Or create a workspace sheet for these inputs
          <Input maxLength={80} value={name} placeholder={appId + " inputs"} aria-label="New input sheet" onChange={e => setName(e.target.value)} />
        </label>
        <span>Creates a sheet immediately with default sharing and one row of current settings. Keep the app changes to retain the link.</span>
        <Button size="xs" disabled={!name.trim()} onClick={create}>Create and link inputs</Button>
      </>}
      {b.sheet && <>
        <strong>Fields in the app</strong>
        <div className={styles.fields}>{columns.map(c => <label key={c.id}>
          <input type="checkbox" checked={b.fields.includes(c.id)}
            disabled={b.fields.includes(c.id) ? b.fields.length === 1 : b.fields.length >= 32}
            onChange={e => put(e.target.checked ? { fields:[...b.fields,c.id] } : {
              fields:b.fields.filter(f => f !== c.id), settings:Object.fromEntries(Object.entries(b.settings).filter(([,v]) => v !== c.id))
            })} /> {c.name}{c.role !== "stored" && " · read only"}</label>)}</div>
        {withUniqueKeys(unique, item => item.name).map(([key, s]) => <label key={key}>{s.label || s.name}
          <SelectField aria-label={"Link " + s.name} value={b.settings[s.name] || ""} onChange={e => {
            const settings = { ...b.settings };
            if (e.target.value) settings[s.name] = e.target.value; else delete settings[s.name];
            put({settings});
          }}>
            <option value="">Use app default</option>
            {columns.filter(c => b.fields.includes(c.id) && matches(s,c)).map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </SelectField></label>)}
        <span>Only linked settings reach the page. Saving a record updates the sheet. Each reader needs sheet access.</span>
      </>}
      <label>Governed action
        <SelectField aria-label="Governed action" value={b.action} onChange={e => put({action:e.target.value})}>
          <option value="">No action</option>
          {actions.map(a => <option key={a.id} value={a.id}>{a.display_name || a.id} · {a.risk}</option>)}
        </SelectField>
      </label>
      {!actions.length && <span>Declare an action on this connection to enable source updates.</span>}
      {error && <span role="alert">{error}</span>}
    </fieldset>}
  </div>;
}

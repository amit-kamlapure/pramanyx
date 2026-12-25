import { Loading } from "@/components/ui/states";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Segmented } from "@/components/ui/segmented";
import { getCanvases, getConnections, getWorkspace, listDashboards, listUserAgents, standingDashboards } from "@/lib/api";
import type { Profile } from "@/lib/profiles";
import { Action, Arrows, move } from "./Controls";
import s from "./ProfileEditor.module.css";

type Pin = Profile["pins"][number];
type Kind = Pin["kind"];
export const destinations = { canvas: "canvases", dashboard: "dashboards", agent: "agentic-ops" };
const names = { canvas: "Canvas", dashboard: "Dashboard", agent: "Agent" };
const keyFor = (p: Pin) => JSON.stringify([p.kind, p.id, p.kind === "dashboard" ? p.conn : ""]);

async function connections(workspace: string) {
  const [all, space] = await Promise.all([getConnections(), workspace ? getWorkspace(workspace) : null]);
  const ids = space && (space.accessible_connection_ids ?? space.connection_ids);
  return ids ? all.filter(item => ids.includes(item.id)) : all;
}

async function resources(kind: Kind, workspace: string, conn: string): Promise<Pin[]> {
  if (kind === "canvas") return (await getCanvases(workspace)).filter(c => c.access !== "" && !c.refusal)
    .map(c => ({ kind, id: c.id, label: c.name, conn: c.scopes[0]?.connection_id ?? "" }));
  if (kind === "dashboard") return standingDashboards(await listDashboards(conn))
    .map(d => ({ kind, id: d.id, label: d.title, conn }));
  const [agents, visible] = await Promise.all([listUserAgents(), workspace ? connections(workspace) : null]);
  return agents.filter(a => a.enabled && (!a.connection_id || !visible || visible.some(c => c.id === a.connection_id)))
    .map(a => ({ kind, id: a.id, label: a.name, conn: a.connection_id || "" }));
}

type PickerProps = { kind: Kind; workspace: string; pins: Pin[]; add: (pin: Pin) => void };

// The parent keys each list by scope. A late response cannot populate another workspace or tool.
function Results({ kind, workspace, conn = "", pins, add }: PickerProps & { conn?: string }) {
  const [items, setItems] = useState<Pin[] | null>();
  const [query, setQuery] = useState("");
  useEffect(() => {
    let live = true;
    resources(kind, workspace, conn).then(rows => { if (live) setItems(rows); })
      .catch(() => { if (live) setItems(null); });
    return () => { live = false; };
  }, [kind, workspace, conn]);
  if (items === undefined) return <Loading inline />;
  if (items === null) return <span role="alert">Couldn’t load resources. Reopen Pins to retry.</span>;
  const shown = items.filter(item => item.label.toLowerCase().includes(query.trim().toLowerCase()));
  return <div className={s.field}>
    <Input aria-label="Find resource" placeholder={`Find a ${names[kind].toLowerCase()}…`}
      value={query} onChange={e => setQuery(e.target.value)} />
    <div className={s.results}>
      {!shown.length && <span className={s.muted}>{query ? "No matches." : "No resources available here."}</span>}
      {shown.map(item => {
        const pinned = pins.some(pin => keyFor(pin) === keyFor(item));
        return <div className={s.row} key={keyFor(item)}>
          <span className={`${s.cut} ${s.fill}`} title={item.label}>{item.label}</span>
          <Button type="button" variant="outline" disabled={pinned || pins.length >= 40} aria-label={`Pin ${item.label}`}
            onClick={() => add(item)}>{pinned ? "Pinned" : pins.length >= 40 ? "Limit reached" : "Pin"}</Button>
        </div>;
      })}
    </div>
  </div>;
}

function DashboardPicker(props: PickerProps) {
  const [all, setAll] = useState<{ id: string; name: string }[] | null>();
  const [selected, setSelected] = useState("");
  const { workspace } = props;
  useEffect(() => {
    let live = true;
    connections(workspace).then(rows => { if (live) setAll(rows); }).catch(() => { if (live) setAll(null); });
    return () => { live = false; };
  }, [workspace]);
  if (all === undefined) return <Loading inline what="connections" />;
  if (!all) return <span role="alert">Couldn’t load connections. Reopen Pins to retry.</span>;
  if (!all.length) return <span className={s.muted}>No connections available.</span>;
  const conn = selected || all[0].id;
  return <>
    <SelectField value={conn} aria-label="Dashboard connection" onChange={e => setSelected(e.target.value)}>
      {all.map(c => <option value={c.id} key={c.id}>{c.name}</option>)}
    </SelectField>
    <Results key={conn} {...props} conn={conn} />
  </>;
}

export function Pins({ value, workspace, kinds, change }: {
  value: Profile; workspace: string; kinds: Kind[]; change: (pins: Pin[]) => void;
}) {
  const [choice, setChoice] = useState<Kind>();
  const kind = choice && kinds.includes(choice) ? choice : kinds[0];
  const { pins } = value;
  const props = { kind, workspace, pins, add: (item: Pin) => change([...pins, item]) };
  return <div className={s.stack}>
    <div>
      <strong>Home pins</strong>
      {!value.widgets.includes("pins") && <div className={s.muted}>The Pins widget is off on Home.</div>}
      {pins.map((pin, i) => {
        const available = kinds.includes(pin.kind);
        const name = available ? pin.label : "Unavailable pin";
        return <div key={i} className={s.row}>
          <span className={`${s.fill} ${s.cut}`} title={name}>{name}</span>
          {available && <span className={s.muted}>{names[pin.kind]}</span>}
          <Arrows label={name} up={i ? () => change(move(pins, i, i - 1)) : undefined}
            down={i + 1 < pins.length ? () => change(move(pins, i, i + 1)) : undefined} />
          <Action label={`Unpin ${name}`} icon="close" onClick={() => change(pins.filter((_, j) => j !== i))} />
        </div>;
      })}
    </div>
    {kind ? <>
      <div className={s.line}><Segmented label="Resource type" value={kind} onChange={setChoice}
        options={kinds.map(value => ({ value, label: names[value] }))} /></div>
      {kind === "dashboard" ? <DashboardPicker key={workspace} {...props} />
        : <Results key={JSON.stringify([workspace, kind])} {...props} />}
    </> : <span className={s.muted}>No visible tools support pins in this layout.</span>}
  </div>;
}

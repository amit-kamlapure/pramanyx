"use client";

import { useState } from "react";
import { Field, FIELDS } from "@/components/settings/parts";
import { Icon, type IconName } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { TabStrip } from "@/components/ui/tab-strip";
import { useExperience, type Profile } from "@/lib/profiles";
import { aliases, searchVisibility } from "@/lib/searchVisibility";
import { labelFor, Navigation, protectedItem, tools } from "./Navigation";
import { destinations, Pins } from "./Pins";
import { Assignment, HomeFields, widgets } from "./ProfileFields";
import s from "./ProfileEditor.module.css";

type Props = {
  value: Profile;
  onChange: (p: Profile) => void;
  groups: { id: string; name: string }[];
  workspace: string;
  usage: Record<string, number>;
  personal?: boolean;
};
type Panel = "navigation" | "home" | "pins" | "assignment";
type Kind = Profile["pins"][number]["kind"];
const modes = [
  { value: "locked", label: "Locked" },
  { value: "flexible", label: "Flexible" },
  { value: "personal", label: "Personal" },
] as const;
const hints = {
  locked: "Only administrators can change this layout.",
  flexible: "People can reorder tools, hide optional ones and edit pins.",
  personal: "People can also regroup and rename their assigned tools.",
};

function Preview({ value: p, kinds, visible, homeFirst }: {
  value: Profile; kinds: Kind[]; visible: Set<string>; homeFirst: boolean;
}) {
  const [query, setQuery] = useState("");
  const check = searchVisibility({ profile: p, ready: true, allows: id => id === "settings" || visible.has(id) });
  const term = query.trim().toLowerCase();
  const hits = term && !check.blocked(term) ? [...visible, "settings"].filter(id =>
    [id, tools.get(id)?.label, p.labels[id], ...(aliases[id] ?? [])].some(text => text?.toLowerCase().includes(term))) : [];
  const home = <div className={s.field}>
    <strong className="aug-label">{labelFor(p, "home")}</strong>
    {p.onboarding && <div>{p.onboarding}</div>}
    {p.perspective && <span className={s.muted}>{p.perspective}</span>}
    {p.widgets.map(id => {
      if (id === "briefing" && !visible.has("intelligence")) return null;
      if (id === "pins") return p.pins.filter(pin => kinds.includes(pin.kind)).map((pin, i) =>
        <div className={s.row} key={`pin-${i}`}><Icon name="pin" size={13} /><span className={s.cut}>{pin.label}</span></div>);
      return <div key={id}>
        <div className={s.row}>
          <Icon name={id === "recent" ? "history" : id === "needs" ? "inbox" : "brief"} size={14} />
          {id === "briefing" ? labelFor(p, "intelligence") : widgets[id]}
        </div>
        {id === "briefing" && <div className={s.muted}>
          {p.focus.join(" · ")}
          {!!p.subscriptions.length && <div>Topics · {p.subscriptions.join(" · ")}</div>}
        </div>}
      </div>;
    })}
  </div>;
  const menu = <div>
    {p.sections.map((section, i) => {
      const ids = section.items.filter(id => visible.has(id));
      return ids.length > 0 && <div key={i}>
        <div className={`aug-label ${s.heading}`}>{section.label}</div>
        {ids.map(id => <div key={id} className={`${s.row} ${id === p.landing ? s.active : ""}`}>
          <Icon name={tools.get(id)?.icon as IconName} size={14} />
          <span className={`${s.cut} ${s.fill}`} title={labelFor(p, id)}>{labelFor(p, id)}</span>
          {id === p.landing && <span title="Landing page"><Icon name="target" size={13} /></span>}
        </div>)}
      </div>;
    })}
  </div>;
  return <aside className={`${s.preview} ${s.stack}`} aria-label="Live preview">
    <strong className={s.line}><Icon name="eye" size={15} />Live preview</strong>
    <Input aria-label="Preview navigation search" placeholder="Find a shortcut" value={query}
      onChange={event => setQuery(event.target.value)} />
    {term && <div role="status" className={s.field}>{hits.length
      ? hits.map(id => <div key={id}>{id === "settings" ? "Settings" : labelFor(p, id)}</div>)
      : <span className={s.muted}>No visible shortcuts</span>}</div>}
    {homeFirst ? home : menu}
    <div className={s.section}>{homeFirst ? menu : home}</div>
  </aside>;
}

export default function ProfileEditor({ value, onChange, groups, workspace, usage, personal = false }: Props) {
  const { ready, allows } = useExperience();
  const [panel, setPanel] = useState<Panel>("navigation");
  if (!ready) return <span role="status">Loading profile…</span>;
  if (personal && value.mode === "locked") return <span>Your administrator manages this layout.</span>;

  const visible = new Set(value.sections.flatMap(section => section.items).filter(id =>
    tools.has(id) && (protectedItem(value, id) || !value.hidden.includes(id))));
  // Dashboard and agent lists use the active workspace header. Never mix their
  // results with a draft assigned to a different workspace.
  const otherWorkspace = !personal && !!value.workspace && value.workspace !== workspace;
  const kinds = (Object.keys(destinations) as Kind[]).filter(kind =>
    !otherWorkspace && visible.has(destinations[kind]) && allows(destinations[kind]));
  function update(patch: Partial<Profile>) {
    const next = { ...value, ...patch };
    if (!personal) {
      next.required = [...new Set(["home", "inbox", ...next.required])];
      next.widgets = [...new Set(["needs", ...next.widgets])];
    }
    next.hidden = next.hidden.filter(id => !protectedItem(next, id));
    onChange(next);
  }

  return <div className={`${s.editor} ${s.stack} aug-fs-sm`}>
    {!personal && <div style={FIELDS}>
      <Field label="Profile name">
        <Input maxLength={160} aria-label="Profile name" value={value.name} placeholder="Profile name"
          onChange={e => update({ name: e.target.value })} />
      </Field>
      <Field label="Shortcut controls">
        <Segmented<Profile["mode"]> label="Shortcut controls" size="2" options={modes} value={value.mode}
          onChange={mode => update({ mode })} />
        <span className={s.muted}>{hints[value.mode]}</span>
      </Field>
    </div>}
    <TabStrip<Panel> label="Profile editor" size="1" value={panel} onChange={setPanel}
      tabs={personal ? [{ id: "navigation", label: "Navigation" }, { id: "pins", label: "Pins" }] : [
        { id: "navigation", label: "Navigation" }, { id: "home", label: "Home" },
        { id: "pins", label: "Pins" }, { id: "assignment", label: "Assignment" },
      ]} />
    <div className={s.layout}>
      {panel === "navigation" && <Navigation value={value} personal={personal} usage={usage} update={update} />}
      {panel === "home" && !personal && <HomeFields value={value} update={update} />}
      {panel === "pins" && (otherWorkspace
        ? <span className={s.muted}>Save the draft and switch to the assigned workspace to choose pins.</span>
        : <Pins value={value} workspace={workspace} kinds={kinds} change={pins => {
          const enable = !personal && pins.length > value.pins.length && !value.widgets.includes("pins");
          update(enable ? { pins, widgets: [...value.widgets, "pins"] } : { pins });
        }} />)}
      {panel === "assignment" && !personal && <Assignment value={value} update={update} groups={groups} workspace={workspace} />}
      <Preview value={value} kinds={kinds} visible={visible} homeFirst={panel === "home" || panel === "pins"} />
    </div>
  </div>;
}

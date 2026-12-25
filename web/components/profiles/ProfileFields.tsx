import { useEffect, useState } from "react";
import { Field, FIELDS } from "@/components/settings/parts";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { PeopleField } from "@/components/ui/people-field";
import { SelectField } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { getWorkspaces } from "@/lib/api";
import { personWords } from "@/lib/people";
import type { Profile } from "@/lib/profiles";
import { Arrows, move, toggle } from "./Controls";
import s from "./ProfileEditor.module.css";

type Fields = { value: Profile; update: (patch: Partial<Profile>) => void };
export const widgets: Record<string, string> = {
  recent: "Recent work", needs: "Needs you", pins: "Pins", briefing: "Briefing",
};

function Lines({ label, placeholder, items, change }: {
  label: string; placeholder: string; items: string[]; change: (next: string[]) => void;
}) {
  const [text, setText] = useState(items.join("\n"));
  return <Field label={label} meta="One per line">
    <Textarea aria-label={label} rows={3} value={text} placeholder={placeholder} onChange={e => {
      setText(e.target.value);
      change([...new Set(e.target.value.split("\n").map(line => line.trim()).filter(Boolean))]);
    }} />
  </Field>;
}

export function HomeFields({ value: p, update }: Fields) {
  const order = [...p.widgets, ...Object.keys(widgets).filter(id => !p.widgets.includes(id))];
  return <div className={s.stack}>
    <Field label="Home widgets">
      {order.map((id, i) => <div className={s.row} key={id}>
        <label className={`${s.line} ${s.fill}`}>
          <Checkbox checked={p.widgets.includes(id)} disabled={id === "needs"}
            onChange={() => update({ widgets: toggle(p.widgets, id) })} />{widgets[id]}
        </label>
        {id === "needs" && <span className={s.muted}>Required</span>}
        {id !== "needs" && p.widgets.includes(id) && <Arrows label={widgets[id]}
          up={i > 1 ? () => update({ widgets: move(p.widgets, i, i - 1) }) : undefined}
          down={i + 1 < p.widgets.length ? () => update({ widgets: move(p.widgets, i, i + 1) }) : undefined} />}
      </div>)}
    </Field>
    <Field label="Welcome message">
      <Textarea maxLength={1200} aria-label="Welcome message" rows={2} placeholder="Where should a new teammate start?"
        value={p.onboarding} onChange={e => update({ onboarding: e.target.value })} />
    </Field>
    <Field label="Perspective">
      <Input maxLength={600} aria-label="Perspective" value={p.perspective} placeholder="Weekly review for regional sales leads"
        onChange={e => update({ perspective: e.target.value })} />
    </Field>
    <div style={FIELDS}>
      <Lines label="Focus metrics" placeholder={"Net revenue\nCustomer retention"} items={p.focus} change={focus => update({ focus })} />
      <Lines label="Recommended subscriptions" placeholder={"Pipeline changes\nRenewal risks"}
        items={p.subscriptions} change={subscriptions => update({ subscriptions })} />
    </div>
  </div>;
}

export function Assignment({ value: p, groups, workspace, update }: Fields & {
  groups: { id: string; name: string; function?: boolean }[]; workspace: string;
}) {
  const [spaces, setSpaces] = useState<{ id: string; name: string }[] | null>();
  useEffect(() => {
    let live = true;
    getWorkspaces().then(rows => { if (live) setSpaces(rows); }).catch(() => { if (live) setSpaces(null); });
    return () => { live = false; };
  }, []);
  const known = spaces ?? [];
  const extra = [...new Set([workspace, p.workspace])].filter(id => id && !known.some(w => w.id === id));
  const missing = p.groups.filter(id => !groups.some(g => g.id === id));
  return <div className={s.stack}>
    <div style={FIELDS}>
      <Field label="Workspace">
        <SelectField aria-label="Workspace" value={p.workspace} onChange={e => update({ workspace: e.target.value })}>
          <option value="">Organization-wide</option>
          {known.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}
          {extra.map(id => <option key={id} value={id}>{id}</option>)}
        </SelectField>
        {spaces === null && <span role="alert">Couldn’t load all workspaces.</span>}
      </Field>
      <Field label="Priority" meta="Higher wins">
        <Input aria-label="Priority" type="number" min={-100000} max={100000} step={1} value={p.priority}
          onChange={e => update({ priority: Math.trunc(Number(e.target.value)) })} />
      </Field>
    </div>
    <label className={s.line}><Checkbox checked={p.is_default} onChange={() => update({ is_default: !p.is_default })} />
      {p.workspace ? "Default for this workspace" : "Default for the organization"}</label>
    <Field label="Briefing team">
      <SelectField aria-label="Briefing team" value={p.briefing_group ?? ""} onChange={e => update({ briefing_group: e.target.value })}>
        <option value="">Use reader preferences and memberships</option>
        {groups.filter(g => g.function).map(g => <option key={g.id} value={g.id}>{g.name}</option>)}
      </SelectField>
    </Field>
    {p.briefing_group && <>
      <span className={s.muted}>Published guidance and focus metrics inform the shared team edition. Use team information only. Access stays the same.</span>
      {([["designation", "Job title"], ["business_scope", "Business area and markets"], ["responsibilities", "Responsibilities"], ["priorities", "Strategic priorities"], ["authority", "Decisions this team owns"], ["escalation", "Escalate when and to whom"]] as const).map(([field, label]) =>
        <Field key={field} label={label}>
          <Input aria-label={label} maxLength={400} value={p[field] ?? ""} onChange={e => update({ [field]: e.target.value })} />
        </Field>)}
    </>}
    <Field label="Users">
      <PeopleField label="Users" value={p.users.map(id => id.startsWith("user:") ? id : `user:${id}`)}
        onChange={refs => update({ users: refs.map(personWords) })} />
    </Field>
    <Field label="Groups">
      <div className={s.line}>
        {groups.map(group => <label key={group.id} className={s.line}>
          <Checkbox checked={p.groups.includes(group.id)} onChange={() => update({ groups: toggle(p.groups, group.id) })} />
          {group.name}
        </label>)}
        {!groups.length && <span className={s.muted}>No groups available.</span>}
        {missing.map(id => <Button key={id} type="button" variant="outline"
          onClick={() => update({ groups: toggle(p.groups, id) })}>Remove unavailable group · {id}</Button>)}
      </div>
    </Field>
  </div>;
}

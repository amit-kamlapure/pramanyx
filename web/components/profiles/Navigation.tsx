import { Field } from "@/components/settings/parts";
import { Checkbox } from "@/components/ui/checkbox";
import { SelectField } from "@/components/ui/select";
import { formatCount } from "@/lib/format";
import { catalog, fixedSections, type Profile } from "@/lib/profiles";
import { destinations } from "./Pins";
import s from "./ProfileEditor.module.css";

export const tools = new Map(catalog.map(item => [item.id, item]));
export const labelFor = (id: string) => tools.get(id)?.label || id;
const groups = fixedSections(tools.keys());

// Administrators assign a set of tools. The same product order applies to every set.
export function ToolAvailability({ value, update, usage }: {
  value: Profile; update: (patch: Partial<Profile>) => void; usage: Record<string, number>;
}) {
  const assigned = new Set(value.sections.flatMap(section => section.items));
  const pinned = new Set(value.pins.map(pin => destinations[pin.kind]));
  function toggle(id: string) {
    const ids = new Set(assigned);
    if (ids.has(id)) ids.delete(id);
    else ids.add(id);
    update({ sections: fixedSections(ids), required: value.required.filter(key => ids.has(key)) });
  }
  return <div className={s.stack}>
    <Field label="Start page">
      <SelectField aria-label="Start page" value={value.landing} onChange={e => update({ landing: e.target.value })}>
        {catalog.filter(t => assigned.has(t.id)).map(t => <option key={t.id} value={t.id}>{t.label}</option>)}
      </SelectField>
    </Field>
    <span className={s.muted}>Choose which tools this profile includes. Everyone sees them in the same order.</span>
    {groups.map(group => <div key={group.items[0]} className={s.section}>
      <div className={`aug-label ${s.heading}`}>{group.label || "General"}</div>
      {group.items.map(id => {
        const reason = id === "home" || id === "inbox" ? "Required"
          : id === value.landing ? "Start page" : pinned.has(id) ? "Used by a pin" : "";
        return <div className={s.row} key={id}>
          <label className={`${s.line} ${s.fill}`}>
            <Checkbox checked={assigned.has(id)} disabled={!!reason} onChange={() => toggle(id)} />
            {labelFor(id)}
          </label>
          <span className={s.muted}>{reason || (usage[id] ? formatCount(usage[id]) + (usage[id] === 1 ? " visit" : " visits") : "")}</span>
        </div>;
      })}
    </div>)}
  </div>;
}

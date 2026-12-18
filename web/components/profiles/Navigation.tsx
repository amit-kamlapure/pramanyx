import { useState, type DragEvent } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Icon, type IconName } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatCount } from "@/lib/format";
import { catalog, type Profile } from "@/lib/profiles";
import { Action, Arrows, move, toggle } from "./Controls";
import { destinations } from "./Pins";
import s from "./ProfileEditor.module.css";

export const tools = new Map(catalog.map(item => [item.id, item]));
export const labelFor = (p: Profile, id: string) => p.labels[id]?.trim() || tools.get(id)?.label || id;
export const protectedItem = (p: Profile, id: string) =>
  id === "home" || id === "inbox" || id === p.landing || p.required.includes(id);

type Position = { section: number; index?: number };

export function Navigation({ value: p, update, personal, usage }: {
  value: Profile; update: (patch: Partial<Profile>) => void; personal: boolean; usage: Record<string, number>;
}) {
  const [drag, setDrag] = useState<Position | null>(null);
  const [over, setOver] = useState("");
  const regroup = !personal || p.mode === "personal";
  const assigned = p.sections.flatMap(section => section.items);
  const available = personal ? [] : catalog.filter(t => !assigned.includes(t.id));
  const hidden = (id: string) => !protectedItem(p, id) && p.hidden.includes(id);
  const used = (id: string) => usage[id] ?? 0;
  const byUsage = (a: string, b: string) => used(b) - used(a);
  const hasUsage = Object.keys(usage).some(id => tools.has(id) && (!personal || assigned.includes(id)));
  const hasPins = (id: string) => !personal && p.pins.some(pin => destinations[pin.kind] === id);
  const unused = assigned.filter(id => !hidden(id) && !protectedItem(p, id) && !hasPins(id) && used(id) === 0);
  const popular = [...assigned.filter(hidden), ...available.map(t => t.id)].filter(id => used(id) > 0).sort(byUsage);
  const ranked = p.sections.map(section => ({ ...section, items: [...section.items].sort(byUsage) }));
  const canRank = ranked.some((section, i) => section.items.some((id, j) => id !== p.sections[i].items[j]));
  const setSection = (i: number, patch: Partial<Profile["sections"][number]>) =>
    update({ sections: p.sections.map((section, n) => n === i ? { ...section, ...patch } : section) });

  function add(id: string, to: number) {
    if (personal || !available.some(t => t.id === id)) return;
    const sections = p.sections.length ? p.sections.slice() : [{ label: "Menu", items: [] }];
    sections[to] = { ...sections[to], items: [...sections[to].items, id] };
    update({ sections, hidden: p.hidden.filter(t => t !== id) });
  }

  function remove(id: string) {
    if (protectedItem(p, id) || hasPins(id)) return;
    if (personal) return update({ hidden: toggle(p.hidden, id) });
    const labels = { ...p.labels };
    delete labels[id];
    update({ sections: p.sections.map(section => ({ ...section, items: section.items.filter(t => t !== id) })),
      labels, hidden: p.hidden.filter(t => t !== id) });
  }

  function relocate(from: Position, to: Position) {
    if (!regroup && from.section !== to.section) return;
    if (from.index == null) {
      if (regroup) update({ sections: move(p.sections, from.section, to.section) });
      return;
    }
    const sections = p.sections.map(section => ({ ...section, items: [...section.items] }));
    const [id] = sections[from.section].items.splice(from.index, 1);
    const target = sections[to.section].items;
    target.splice(to.index ?? target.length, 0, id);
    update({ sections });
  }

  function grip(position: Position) {
    return <span className={s.grip} draggable title="Drag to move" onDragStart={e => {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", "Move");
      setDrag(position);
    }} onDragEnd={() => { setDrag(null); setOver(""); }}><Icon name="grip" size={14} /></span>;
  }

  function drop(to: Position) {
    const key = `${to.section}-${to.index}`;
    if (!drag || (!regroup && to.section !== drag.section)) return {};
    return {
      "data-over": over === key || undefined,
      onDragOver(e: DragEvent) { e.preventDefault(); setOver(key); },
      onDrop(e: DragEvent) {
        e.preventDefault();
        relocate(drag, to);
        setDrag(null);
        setOver("");
      },
    };
  }

  return <div className={s.stack}>
    <div className={s.line}>
      {!personal && <>
        <span className="aug-label">Open first</span>
        <SelectField aria-label="Landing page" value={p.landing} onChange={e => update({ landing: e.target.value })}>
          {assigned.filter(id => !hidden(id)).map(id => <option key={id} value={id}>{labelFor(p, id)}</option>)}
        </SelectField>
      </>}
      {regroup && <Button type="button" variant="outline" disabled={p.sections.length >= 40} style={{ marginLeft: "auto" }}
        onClick={() => update({ sections: [...p.sections, { label: "New section", items: [] }] })}>
        <Icon name="plus" size={13} />Section
      </Button>}
    </div>
    {hasUsage && <details>
      <summary className={s.summary}>Usage suggestions · {formatCount(unused.length)} unused</summary>
      {canRank && <Button type="button" variant="outline" onClick={() => update({ sections: ranked })}>
        Put most visited first in each section
      </Button>}
      <div className={s.results}>
        {popular.map(id => <div className={s.row} key={id}>
          <span className={s.fill}>{labelFor(p, id)} · {formatCount(used(id))} visits</span>
          <Button type="button" variant="outline" onClick={() => hidden(id) ? update({ hidden: toggle(p.hidden, id) }) : add(id, 0)}>
            {hidden(id) ? "Show" : "Add to first section"}</Button>
        </div>)}
        {unused.map(id => <div className={s.row} key={id}>
          <span className={s.fill}>{labelFor(p, id)} · No recorded visits</span>
          <Button type="button" variant="outline" onClick={() => remove(id)}>{personal ? "Hide" : "Remove"}</Button>
        </div>)}
        {!canRank && !popular.length && !unused.length && <span className={s.muted}>All used tools are visible.</span>}
      </div>
    </details>}
    {!personal && <span className={s.muted}>Check a tool to require it. Home, Inbox and the landing page always stay visible.
      {p.pins.length > 0 && " Remove pins before removing their tool."}</span>}
    {p.sections.map((section, i) => {
      const title = section.label || "Untitled section";
      const shift = (to: number) => () => relocate({ section: i }, { section: to });
      return <section className={s.section} key={i}>
        <div className={`${s.row} ${s.heading}`} {...drop({ section: i })}>
          {regroup ? <>
            {grip({ section: i })}
            <Input bespoke className={s.fill} aria-label={`Section ${i + 1} name`} value={section.label} maxLength={80}
              placeholder="Section name" onChange={e => setSection(i, { label: e.target.value })} />
            <Arrows label={title} up={i ? shift(i - 1) : undefined} down={i + 1 < p.sections.length ? shift(i + 1) : undefined} />
            <Action label={section.items.length ? "Move tools out to delete this section" : `Delete ${title}`}
              disabled={!!section.items.length} icon="trash" onClick={() => update({ sections: p.sections.filter((_, j) => j !== i) })} />
          </> : <strong>{title}</strong>}
        </div>
        {section.items.map((id, j) => {
          const name = labelFor(p, id);
          const tool = tools.get(id);
          const pos = { section: i, index: j };
          const fixed = id === "home" || id === "inbox";
          const pinned = protectedItem(p, id) || hasPins(id);
          const up = j ? { section: i, index: j - 1 } : regroup && i ? { section: i - 1 } : null;
          const down = j + 1 < section.items.length ? { section: i, index: j + 1 }
            : regroup && i + 1 < p.sections.length ? { section: i + 1, index: 0 } : null;
          return <div key={id} className={s.row} {...drop(pos)}>
            {grip(pos)}
            <span className={s.optional} title={tool?.label}><Icon name={(tool?.icon ?? "panel") as IconName} size={15} /></span>
            {regroup ? <Input bespoke className={s.fill} aria-label={`Label for ${tool?.label ?? id}`}
              placeholder={tool?.label ?? id} maxLength={160} value={p.labels[id] ?? ""} onChange={e => {
                const labels = { ...p.labels };
                if (e.target.value.trim()) labels[id] = e.target.value;
                else delete labels[id];
                update({ labels });
              }} /> : <span className={`${s.fill} ${s.cut}`}>{name}</span>}
            {id === p.landing && <span title="Landing page" className={s.optional}><Icon name="target" size={14} /></span>}
            {!personal && hidden(id) && <Action icon="eyeoff" label={`Show ${name}`}
              onClick={() => update({ hidden: toggle(p.hidden, id) })} />}
            {hasUsage && <span className={`${s.muted} ${s.optional}`} title="Recorded visits">{formatCount(used(id))}</span>}
            {!personal && <Checkbox aria-label={`Require ${name}`} title="Required" checked={fixed || p.required.includes(id)}
              disabled={fixed} onChange={() => update({ required: toggle(p.required, id) })} />}
            <Arrows label={name} up={up ? () => relocate(pos, up) : undefined} down={down ? () => relocate(pos, down) : undefined} />
            <Action disabled={pinned} icon={pinned ? "lock" : !personal ? "close" : hidden(id) ? "eyeoff" : "eye"}
              label={pinned ? `${name} always visible` : `${!personal ? "Remove" : hidden(id) ? "Show" : "Hide"} ${name}`}
              onClick={() => remove(id)} />
          </div>;
        })}
        {available.length > 0 && <SelectField bespoke aria-label={`Add tool to ${title}`} value="" onChange={e => add(e.target.value, i)}>
          <option value="">+ Add tool</option>
          {available.map(t => <option key={t.id} value={t.id}>{t.label}</option>)}
        </SelectField>}
        {!section.items.length && <span className={s.muted}> Drop a tool here or move one with the arrows.</span>}
      </section>;
    })}
  </div>;
}

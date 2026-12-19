import { DropdownMenu } from "@radix-ui/themes";
import { useRef, useState, type DragEvent, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatCount } from "@/lib/format";
import { catalog, type Profile } from "@/lib/profiles";
import { move, toggle } from "./Controls";
import { destinations } from "./Pins";
import s from "./Navigation.module.css";

export const tools = new Map(catalog.map(item => [item.id, item]));
export const labelFor = (p: Profile, id: string) => p.labels[id]?.trim() || tools.get(id)?.label || id;
export const protectedItem = (p: Profile, id: string) =>
  id === "home" || id === "inbox" || id === p.landing || p.required.includes(id);

type Position = { section: number; index?: number };

const sectionName = (section: Profile["sections"][number], i: number) =>
  section.label.trim() || `Section ${formatCount(i + 1)}`;
const visits = (n: number) => `${formatCount(n)} ${n === 1 ? "visit" : "visits"}`;

function Options({ name, up, down, children }: {
  name: string; up?: () => void; down?: () => void; children: ReactNode;
}) {
  return <DropdownMenu.Root>
    <DropdownMenu.Trigger>
      <Button type="button" size="icon-xs" variant="ghost" data-move="" aria-label={`Options for ${name}`}
        title="More options · Alt + ↑ or ↓ to move" aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
        onKeyDownCapture={e => {
          if (!e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
          e.preventDefault();
          e.stopPropagation();
          if (e.key === "ArrowUp") up?.();
          else down?.();
        }}>
        <Icon name="more" size={16} />
      </Button>
    </DropdownMenu.Trigger>
    <DropdownMenu.Content size="1" align="end">
      <DropdownMenu.Item disabled={!up} aria-label={`Move ${name} up`} onSelect={up}>Move up</DropdownMenu.Item>
      <DropdownMenu.Item disabled={!down} aria-label={`Move ${name} down`} onSelect={down}>Move down</DropdownMenu.Item>
      {children}
    </DropdownMenu.Content>
  </DropdownMenu.Root>;
}

function EditableName({ label, value, fallback, change, limit }: {
  label: string; value: string; fallback: string; change: (text: string) => void; limit: number;
}) {
  const before = useRef("");
  const [draft, setDraft] = useState<string | null>(null);
  return <Input bespoke className={s.name} aria-label={label} title={value || fallback}
    value={draft ?? (value.trim() || fallback)} placeholder={fallback} maxLength={limit}
    onFocus={e => {
      before.current = value;
      setDraft(value);
      e.currentTarget.select();
    }}
    onBlur={() => setDraft(null)}
    onChange={e => { setDraft(e.target.value); change(e.target.value); }}
    onKeyDown={e => {
      if (e.nativeEvent.isComposing || (e.key !== "Escape" && e.key !== "Enter")) return;
      e.preventDefault();
      e.stopPropagation();
      if (e.key === "Escape") change(before.current);
      e.currentTarget.blur();
    }} />;
}

function ToolPicker({ available, title, add, usage }: {
  available: typeof catalog; title: string; add: (id: string) => void; usage: Record<string, number>;
}) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const terms = query.toLowerCase().trim().split(/\s+/);
  const matches = available.filter(t => {
    const text = [t.label, t.id, t.help, t.blurb].join(" ").toLowerCase();
    return terms.every(term => text.includes(term));
  }).sort((a, b) => (usage[b.id] ?? 0) - (usage[a.id] ?? 0));
  function choose(id: string) {
    add(id);
    setQuery("");
    search.current?.focus();
  }
  function close() {
    setOpen(false);
    setQuery("");
    trigger.current?.focus();
  }
  return <div className={s.picker} onKeyDown={e => {
    if (open && e.key === "Escape") { e.stopPropagation(); close(); }
  }}>
    <Button type="button" ref={trigger} variant="outline" aria-label={open ? "Done adding tools" : `Add tool to ${title}`}
      aria-expanded={open} onClick={() => open ? close() : setOpen(true)}>
      {open ? "Done" : "Add tool"}
    </Button>
    {open && <div className={s.finder}>
      <Input autoFocus ref={search} type="search" onKeyDown={e => {
          if (e.key === "Enter" && !e.nativeEvent.isComposing) {
            e.preventDefault();
            if (matches.length === 1) choose(matches[0].id);
          }
        }} aria-label="Find a tool" value={query}
        placeholder={`Search ${formatCount(available.length)} available tools`}
        leading={<Icon name="search" size={14} />} onChange={e => setQuery(e.target.value)} />
      <div className={s.results}>
        {matches.map(t => <div key={t.id} className={s.suggestion}>
          <div className={s.fill}>
            <strong>{t.label}</strong>{usage[t.id] > 0 && <span className={s.muted}> · {visits(usage[t.id])}</span>}
            <div className={s.muted}>{t.help}</div>
          </div>
          <Button type="button" variant="outline" aria-label={`Add ${t.label} to ${title}`}
            onClick={() => choose(t.id)}>Add</Button>
        </div>)}
        {!matches.length && <span role="status" className={s.muted}>No available tools match. Try another name.</span>}
      </div>
    </div>}
  </div>;
}

export function Navigation({ value: p, update, personal, usage }: {
  value: Profile; update: (patch: Partial<Profile>) => void; personal: boolean; usage: Record<string, number>;
}) {
  const [drag, setDrag] = useState<Position | null>(null);
  const [over, setOver] = useState("");
  const [notice, announce] = useState("");
  const root = useRef<HTMLDivElement>(null);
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
    announce(`${labelFor(p, id)} added to ${sectionName(sections[to], to)}.`);
    if (available.length === 1) requestAnimationFrame(() =>
      root.current?.querySelectorAll("section")[to]?.querySelectorAll<HTMLInputElement>("[data-tool] input")[sections[to].items.length - 1]?.focus());
    update({ sections, hidden: p.hidden.filter(t => t !== id) });
  }

  function remove(id: string) {
    if (protectedItem(p, id) || hasPins(id)) return;
    announce(`${labelFor(p, id)} ${!personal ? "removed" : hidden(id) ? "shown" : "hidden"}.`);
    if (personal) return update({ hidden: toggle(p.hidden, id) });
    const labels = { ...p.labels };
    delete labels[id];
    update({ sections: p.sections.map(section => ({ ...section, items: section.items.filter(t => t !== id) })),
      labels, hidden: p.hidden.filter(t => t !== id) });
  }

  function relocate(from: Position, to: Position) {
    if (!regroup && from.section !== to.section) return;
    // Follow the same row when moving between sections remounts the menu trigger.
    const focusMoved = (index?: number) => {
      if (drag) return;
      requestAnimationFrame(() => {
        const section = root.current?.querySelectorAll("section")[to.section];
        const row = index == null ? section?.querySelector("header") : section?.querySelectorAll("[data-tool]")[index];
        row?.querySelector<HTMLButtonElement>("[data-move]")?.focus();
      });
    };
    if (from.index == null) {
      focusMoved();
      announce(`${sectionName(p.sections[from.section], from.section)} moved to position ${formatCount(to.section + 1)}.`);
      if (regroup) update({ sections: move(p.sections, from.section, to.section) });
      return;
    }
    const sections = p.sections.map(section => ({ ...section, items: [...section.items] }));
    const [id] = sections[from.section].items.splice(from.index, 1);
    const target = sections[to.section].items;
    target.splice(to.index ?? target.length, 0, id);
    focusMoved(target.indexOf(id));
    announce(`${labelFor(p, id)} moved to ${sectionName(sections[to.section], to.section)}, position ${formatCount(target.indexOf(id) + 1)}.`);
    update({ sections });
  }

  function grip(position: Position) {
    return <span className={s.grip} draggable title="Drag to move" onDragStart={e => {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", "Move");
      setDrag(position);
    }} onDragEnd={() => { setDrag(null); setOver(""); }}><Icon name="grip" size={14} /></span>;
  }

  function drop(to: Position, end = false) {
    const key = `${to.section}-${end ? "end" : to.index}`;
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

  const visibleCount = assigned.filter(id => !hidden(id)).length;
  return <div className={s.stack} ref={root}>
    <span className="sr-only" role="status">{notice}</span>
    <div className={s.line}>
      {!personal && <>
        <span className={s.muted}>Open first</span>
        <SelectField bespoke className={s.landing} aria-label="Landing page" value={p.landing} onChange={e => update({ landing: e.target.value })}>
          {assigned.filter(id => !hidden(id)).map(id => <option key={id} value={id}>{labelFor(p, id)}</option>)}
        </SelectField>
      </>}
      {personal && <strong>{formatCount(visibleCount)} visible · {formatCount(assigned.length - visibleCount)} hidden</strong>}
      {regroup && <Button type="button" variant="outline" disabled={p.sections.length >= 40} style={{ marginLeft: "auto" }}
        onClick={() => {
          update({ sections: [...p.sections, { label: "New section", items: [] }] });
          requestAnimationFrame(() => root.current?.querySelectorAll<HTMLInputElement>("section header input")[p.sections.length]?.focus());
        }}>
        <Icon name="plus" size={13} />New section
      </Button>}
    </div>
    {hasUsage && <details>
      <summary className={s.summary}>Usage · {formatCount(unused.length)} unused optional {unused.length === 1 ? "tool" : "tools"}{popular.length > 0 && ` · ${formatCount(popular.length)} to consider`}</summary>
      <p className={s.muted}>Visits are recorded for this profile. Sorting keeps tools in their current sections.</p>
      {canRank && <Button type="button" variant="outline" onClick={() => update({ sections: ranked })}>
        Put most visited first in each section
      </Button>}
      <div className={s.results}>
        {popular.map(id => <div className={s.suggestion} key={id}>
          <span className={s.fill}>{labelFor(p, id)} · {visits(used(id))}</span>
          <Button type="button" variant="outline" onClick={() => hidden(id) ? update({ hidden: toggle(p.hidden, id) }) : add(id, 0)}>
            {hidden(id) ? "Show" : "Add to first section"}</Button>
        </div>)}
        {unused.map(id => <div className={s.suggestion} key={id}>
          <span className={s.fill}>{labelFor(p, id)} · No recorded visits</span>
          <Button type="button" variant="outline" onClick={() => remove(id)}>{personal ? "Hide" : "Remove"}</Button>
        </div>)}
        {!canRank && !popular.length && !unused.length && <span className={s.muted}>All used tools are visible.</span>}
      </div>
    </details>}
    <div className="sr-only">Drag to reorder or use the row menu. Required tools stay visible.</div>
    {p.sections.map((section, i) => {
      const title = sectionName(section, i);
      const shift = (to: number) => () => relocate({ section: i }, { section: to });
      return <section className={s.section} key={i} aria-label={title}>
        <header className={s.heading} {...drop({ section: i })}>
          {regroup ? <>
            {grip({ section: i })}
            <EditableName label={`Section ${i + 1} name`} value={section.label} fallback={`Section ${formatCount(i + 1)} (unnamed)`} limit={80}
              change={label => setSection(i, { label })} />
          </> : <strong className={s.fill}>{title}</strong>}
          {available.length > 0 && <ToolPicker title={title} available={available} usage={usage} add={id => add(id, i)} />}
          {regroup && <Options name={title} up={i ? shift(i - 1) : undefined} down={i + 1 < p.sections.length ? shift(i + 1) : undefined}>
            <DropdownMenu.Separator />
            <DropdownMenu.Item disabled={!!section.items.length} color="red"
              onSelect={() => update({ sections: p.sections.filter((_, j) => j !== i) })}>
              {section.items.length ? "Move tools out before deleting" : "Delete section"}
            </DropdownMenu.Item>
          </Options>}
        </header>
        {!!section.items.length && <div className={s.columns}>
          <span className={s.fill}>{regroup ? "Tool label" : "Tool"}</span>
          {hasUsage && <span className={s.visits}>Visits</span>}
          <span className={s.state}>{personal ? "Visibility" : "Required"}</span>
        </div>}
        {section.items.map((id, j) => {
          const name = labelFor(p, id);
          const tool = tools.get(id);
          const original = tool?.label ?? id;
          const pos = { section: i, index: j };
          const fixed = id === "home" || id === "inbox";
          const pinned = protectedItem(p, id) || hasPins(id);
          const reason = id === p.landing ? "Opens first" : fixed ? "Always visible" : hasPins(id) ? "Pinned" : "";
          const up = j ? { section: i, index: j - 1 } : regroup && i ? { section: i - 1 } : null;
          const down = j + 1 < section.items.length ? { section: i, index: j + 1 }
            : regroup && i + 1 < p.sections.length ? { section: i + 1, index: 0 } : null;
          const rename = (text: string) => {
            const labels = { ...p.labels };
            if (text.trim() && text !== original) labels[id] = text;
            else delete labels[id];
            update({ labels });
          };
          return <div key={id} className={s.row} data-tool={id} data-hidden={hidden(id) || undefined} {...drop(pos)}>
            {grip(pos)}
            <div className={s.fill}>
              {regroup ? <EditableName label={`Label for ${original}`} value={p.labels[id] ?? original}
                fallback={original} limit={160} change={rename} />
                : <span className={s.readonly}>{name}</span>}
              {(name !== original || reason || hidden(id)) && <div className={s.note}>
                {[name !== original && original, reason, hidden(id) && "Hidden"].filter(Boolean).join(" · ")}
              </div>}
            </div>
            {hasUsage && <span className={s.visits} title={visits(used(id))}>{formatCount(used(id))}</span>}
            <div className={s.state}>
              {personal ? pinned ? <span className={s.muted}>Required</span> :
                <Button type="button" size="xs" variant="link" aria-label={`${hidden(id) ? "Show" : "Hide"} ${name}`}
                  onClick={() => remove(id)}>{hidden(id) ? "Show" : "Hide"}</Button>
                : <Checkbox aria-label={`Require ${name}`} title={fixed ? "Always required" : "Keep visible in My shortcuts"}
                  checked={fixed || p.required.includes(id)} disabled={fixed}
                  onChange={() => update({ required: toggle(p.required, id) })} />}
            </div>
            <Options name={name} up={up ? () => relocate(pos, up) : undefined} down={down ? () => relocate(pos, down) : undefined}>
              {regroup && p.sections.length > 1 && <DropdownMenu.Sub>
                <DropdownMenu.SubTrigger>Move to section</DropdownMenu.SubTrigger>
                <DropdownMenu.SubContent>
                  {p.sections.map((target, n) => n !== i && <DropdownMenu.Item key={n}
                    onSelect={() => relocate(pos, { section: n })}>{sectionName(target, n)}</DropdownMenu.Item>)}
                </DropdownMenu.SubContent>
              </DropdownMenu.Sub>}
              {regroup && p.labels[id] && <DropdownMenu.Item onSelect={() => rename("")}>Restore “{original}”</DropdownMenu.Item>}
              {!personal && <>
                <DropdownMenu.Separator />
                {hidden(id) && <DropdownMenu.Item onSelect={() => update({ hidden: toggle(p.hidden, id) })}>Show tool</DropdownMenu.Item>}
                <DropdownMenu.Item disabled={pinned} color="red" onSelect={() => remove(id)}>
                  {fixed ? "Always visible" : id === p.landing ? "Change the landing page first" : hasPins(id) ? "Remove pins first"
                    : pinned ? "Clear Required first" : "Remove tool"}
                </DropdownMenu.Item>
              </>}
            </Options>
          </div>;
        })}
        {(!section.items.length || (drag?.index != null && (regroup || drag.section === i))) && <div className={s.drop} {...drop({ section: i }, true)}>
          {drag?.index != null ? "Drop here" : regroup ? "Drag a tool here or move one from another section." : "No tools assigned."}
        </div>}
      </section>;
    })}
  </div>;
}

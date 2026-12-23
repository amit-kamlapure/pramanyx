"use client";

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { CompactEmoji } from "emojibase";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatCount } from "@/lib/format";
import styles from "./PageEmoji.module.css";

const categories = [
  "Smileys & emotion", "People & body", "Components", "Animals & nature", "Food & drink",
  "Travel & places", "Activities", "Objects", "Symbols", "Flags",
];
const tones = [
  ["🏻", "Light"], ["🏼", "Medium-light"], ["🏽", "Medium"], ["🏾", "Medium-dark"], ["🏿", "Dark"],
];
const pageSize = 60;

function normalize(text: string) {
  return text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f\ufe0f]/g, "").replaceAll("_", " ");
}

function indexEmoji(emoji: CompactEmoji) {
  const name = normalize(emoji.label);
  const terms = normalize([emoji.unicode, name, emoji.tags, emoji.emoticon].flat().join(" "));
  // Regional indicators have no group. Keep them with the other components.
  return { emoji, group: emoji.group ?? 2, name, terms };
}

type Catalog = ReturnType<typeof indexEmoji>[];
let catalog: Promise<Catalog> | undefined;

function loadCatalog() {
  return catalog ??= import("emojibase-data/en/compact.json")
    .then(({ default: data }) => data.map(indexEmoji).sort((a,b) => (a.emoji.order ?? Infinity) - (b.emoji.order ?? Infinity)))
    .catch(error => { catalog = undefined; throw error; });
}

function variant(emoji: CompactEmoji, tone: string, second: string) {
  if (!tone || !emoji.skins) return emoji;
  // Some pairs use one modifier for matching tones, others use two. Order varies by emoji.
  const partner = emoji.skins.length > 5 && second ? second : tone;
  return emoji.skins.find(skin => {
    const [first, last = first] = skin.unicode.match(/\p{Emoji_Modifier}/gu) ?? [];
    return first === tone && last === partner;
  }) ?? emoji;
}

export function PageEmoji({ onPick }: { onPick: (symbol: string) => void }) {
  const [data, setData] = useState<Catalog>();
  const [failed, setFailed] = useState(false);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [tone, setTone] = useState("");
  const [second, setSecond] = useState("");
  const [active, setActive] = useState(0);
  const instructions = useId();
  const grid = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const focusResult = useRef(false);

  useEffect(() => {
    if (failed) return;
    let mounted = true;
    loadCatalog().then(
      items => { if (mounted) setData(items); },
      () => { if (mounted) setFailed(true); },
    );
    return () => { mounted = false; };
  }, [failed]);

  const matches = useMemo(() => {
    const text = normalize(query.trim().replace(/^:(.+):$/, "$1"));
    const words = text.split(/\s+/);
    const filtered = (data ?? []).filter(item =>
      (!category || item.group === Number(category)) && (!text || words.every(word => item.terms.includes(word))));
    // Put exact names first without disturbing Unicode order among other results.
    if (text) filtered.sort((a, b) => Number(b.name === text) - Number(a.name === text));
    return filtered;
  }, [data, category, query]);

  const start = Math.floor(active / pageSize) * pageSize;
  const shown = matches.slice(start, start + pageSize).map(item => variant(item.emoji, tone, second));
  const end = start + shown.length;
  const pairs = useMemo(() => matches.some(item => (item.emoji.skins?.length ?? 0) > 5), [matches]);

  useLayoutEffect(() => {
    if (grid.current) grid.current.scrollTop = 0;
  }, [start, query, category]);

  useLayoutEffect(() => {
    if (focusResult.current) {
      focusResult.current = false;
      grid.current?.querySelector<HTMLElement>('[tabindex="0"]')?.focus();
    }
  }, [active]);

  function move(index: number) {
    const next = Math.max(0, Math.min(matches.length - 1, index));
    if (next === active) grid.current?.querySelector<HTMLElement>('[tabindex="0"]')?.focus();
    else {
      focusResult.current = true;
      setActive(next);
    }
  }

  function navigate(event: KeyboardEvent<HTMLDivElement>) {
    const columns = getComputedStyle(event.currentTarget).gridTemplateColumns.split(" ").length;
    const target = {
      ArrowLeft: active - 1, ArrowRight: active + 1, ArrowUp: active - columns, ArrowDown: active + columns,
      Home: start, End: end - 1, PageUp: active - pageSize, PageDown: active + pageSize,
    }[event.key];
    if (target === undefined) return;
    event.preventDefault();
    if (event.key === "ArrowUp" && target < 0) search.current?.focus();
    else move(target);
  }

  if (failed) return <>
    <span role="alert">Couldn’t load emoji.</span>
    <Button type="button" size="xs" variant="ghost" onClick={() => setFailed(false)}>Try again</Button>
  </>;

  return <div className={styles.picker}>
    <span hidden id={instructions}>Use arrow keys to move, Page Up or Page Down to browse, and Enter to insert.</span>
    <div className={styles.controls}>
      <Input autoFocus ref={search} aria-label="Search emoji" aria-describedby={instructions} placeholder="Search emoji" autoComplete="off"
        leading={<Icon name="search" size={14}/>} value={query}
        onChange={event => { setQuery(event.target.value); setActive(0); }}
        onKeyDown={event => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === "ArrowDown" && shown.length) { event.preventDefault(); move(start); }
          if (event.key === "Enter") {
            event.preventDefault();
            if (shown.length) onPick(shown[0].unicode);
          }
        }} />
      <SelectField aria-label="Emoji category" value={category}
        onChange={event => { setCategory(event.target.value); setActive(0); }}>
        <option value="">All categories</option>
        {categories.map((name, index) => <option key={index} value={index}>{name}</option>)}
      </SelectField>
      <SelectField aria-label="Skin tone" value={tone}
        onChange={event => { setTone(event.target.value); setSecond(""); }}>
        <option value="">👋 Default tone</option>
        {tones.map(([modifier, name]) => <option key={modifier} value={modifier}>{`👋${modifier} ${name}`}</option>)}
      </SelectField>
      {tone && pairs && <SelectField aria-label="Second skin tone" value={second} onChange={event => setSecond(event.target.value)}>
        <option value="">Same tone for pairs</option>
        {tones.map(([modifier, name]) => <option key={modifier} value={modifier}>{`Second · ${name}`}</option>)}
      </SelectField>}
    </div>
    <div className={styles.summary}>
      <span role="status">{!data ? "Loading emoji…" : !matches.length ? "No matching emoji"
        : `${formatCount(start + 1)}–${formatCount(end)} of ${formatCount(matches.length)}`}</span>
      {matches.length > pageSize && <>
        <Button type="button" size="icon-sm" variant="ghost" aria-label="Previous emoji page"
          disabled={!start} onClick={() => move(start - pageSize)}><Icon name="chevl" size={16}/></Button>
        <Button type="button" size="icon-sm" variant="ghost" aria-label="Next emoji page"
          disabled={end === matches.length} onClick={() => move(end)}><Icon name="chevr" size={16}/></Button>
      </>}
    </div>
    {!!shown.length && <div ref={grid} className={styles.grid} role="group" aria-label="Emoji results"
      aria-describedby={instructions} onKeyDown={navigate}>
      {shown.map((emoji, index) => <Button key={emoji.hexcode} type="button" size="icon-sm" variant="ghost"
        title={emoji.label} aria-label={emoji.label} tabIndex={active === start + index ? 0 : -1}
        onFocus={() => setActive(start + index)} onClick={() => onPick(emoji.unicode)}>
        {emoji.unicode}
      </Button>)}
    </div>}
  </div>;
}

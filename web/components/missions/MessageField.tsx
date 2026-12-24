"use client";

import { Popover } from "@radix-ui/themes";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Icon } from "@/components/ui/icon";
import { PageEmoji } from "@/components/pages/PageEmoji";

import type { CollabAgent } from "@/lib/record";
import styles from "./ChannelMessages.module.css";

export type Upload = { name: string; data: string };

export function MessageField({ label, placeholder, text, edit, disabled, handoff, send, people, upload, attach, agents = [], direct }: {
  agents?: CollabAgent[]; direct?: boolean;
  label: string; placeholder: string; text: string; edit: (text: string) => void; disabled: boolean;
  handoff: boolean; send: () => void; people: string[]; upload?: Upload; attach: (file?: Upload) => void;
}) {
  const field = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const [picker, show] = useState(false);
  const [error, warn] = useState("");
  const [reading, setReading] = useState(false);
  const [at, setAt] = useState<number | null>(null);
  const token = at === null ? null : text.slice(0, at).match(/(?:^|\s)@([^\s]*)$/)?.[1];
  const [cursor, highlight] = useState(0);
  const term = token?.toLowerCase();
  const suggestions = term == null ? [] : [
    ...agents.filter(a => a.handle.toLowerCase().includes(term) || a.name.toLowerCase().includes(term))
      .map(a => ({ handle: a.handle, agent: a })),
    ...people.filter(id => !id.startsWith("agent:")).map(id => id.replace(/^user:/, ""))
      .filter(id => id.toLowerCase().startsWith(term)).map(id => ({ handle: id, agent: undefined })),
  ];
  const selected = cursor < suggestions.length ? cursor : 0;

  function insert(value: string, replace = 0) {
    const box = field.current;
    if (!box || disabled) return;
    const start = Math.max(0, box.selectionStart - replace);
    const next = text.slice(0, start) + value + text.slice(box.selectionEnd);
    if (next.length > 2000) return;
    edit(next);
    show(false);
    setAt(null);
    highlight(0);
    requestAnimationFrame(() => {
      box.focus();
      box.setSelectionRange(start + value.length, start + value.length);
      if (value.endsWith("@")) setAt(start + value.length);
    });
  }
  function wrap(mark: string) {
    const box = field.current;
    if (!box) return;
    const start = box.selectionStart;
    const end = box.selectionEnd;
    insert(mark + text.slice(start, end) + mark);
    requestAnimationFrame(() => box.setSelectionRange(start + mark.length, end + mark.length));
  }
  function mention(id: string) {
    insert(id + " ", token?.length ?? 0);
  }
  function choose(input?: File) {
    if (!input || handoff || reading || disabled) return;
    warn("");
    if (!input.size || input.size > 2097152 || input.name.length > 160 ||
        !/^[\p{L}\p{N}_ -][\p{L}\p{N}_ .()-]*\.(pdf|png|jpe?g|txt|csv|md|json)$/iu.test(input.name)) {
      warn("Choose a PDF, image (PNG or JPEG), text, CSV, Markdown or JSON file up to 2 MB. Use a simple file name.");
      return;
    }
    const reader = new FileReader();
    setReading(true);
    reader.onload = () => attach({name: input.name, data: String(reader.result).split(",")[1]});
    reader.onerror = () => warn("Unable to read this file.");
    reader.onloadend = () => setReading(false);
    reader.readAsDataURL(input);
  }

  return <>
    {upload && <div style={{flexBasis: "100%"}}>{upload.name} <Button size="xs" variant="ghost"
      disabled={disabled} onClick={() => attach()}>Remove attachment</Button></div>}
    {error && <div role="alert" style={{flexBasis: "100%"}}>{error}</div>}
    {!handoff && !direct && <>
      <input type="file" aria-label="Message file" hidden ref={file} accept=".pdf,.png,.jpg,.jpeg,.txt,.csv,.md,.json"
        onChange={e => { choose(e.target.files?.[0]); e.target.value = ""; }} />
      <Button size="icon-xs" variant="ghost" title="Attach file" aria-label="Attach file" disabled={disabled || reading}
        onClick={() => file.current?.click()}><Icon name="attach" size={17} /></Button>
    </>}
    <Popover.Root open={picker} onOpenChange={show}>
      <Popover.Trigger>
        <Button size="icon-xs" variant="ghost" title="Emoji" aria-label="Emoji" disabled={disabled}>
          <Icon name="mood" size={17} />
        </Button>
      </Popover.Trigger>
      <Popover.Content size="2" side="top" align="start" style={{ width: "min(400px, 90vw)" }}>
        <PageEmoji onPick={symbol => insert(symbol)} />
      </Popover.Content>
    </Popover.Root>
    <div data-format="" style={{ display: "flex", gap: 3 }}>
      <Button size="icon-xs" variant="ghost" disabled={disabled} aria-label="Bold" title="Bold" onClick={() => wrap("**")}><strong>B</strong></Button>
      <Button size="icon-xs" variant="ghost" disabled={disabled} aria-label="Italic" title="Italic" onClick={() => wrap("*")}><em>I</em></Button>
      <Button size="icon-xs" variant="ghost" disabled={disabled} aria-label="Code" title="Code" onClick={() => wrap("`")}>{"</>"}</Button>
      {!direct && <Button size="icon-xs" variant="ghost" disabled={disabled} aria-label="Mention" title="Mention" onClick={() => insert(field.current?.selectionStart && !/\s/.test(text[field.current.selectionStart - 1]) ? " @" : "@")}>@</Button>}
    </div>
    <div data-writing="" style={{flex: "1 1 170px", minWidth: 0}}>
      {!!suggestions.length && <div className={styles.mentions} aria-label="Mention someone" role="group">
        {suggestions.map(({ handle, agent }, index) => <Button key={(agent?.id ?? "user") + handle}
          data-selected={selected === index || undefined} variant="ghost" size="sm"
          title={agent?.purpose || handle} aria-label={"@" + handle}
          onMouseDown={e => e.preventDefault()} onClick={() => mention(handle)}>
          <Icon name={agent ? "agents" : "user"} />
          <strong>@{handle}</strong>
          <span>{agent?.purpose || (agent ? "Agent" : "Person")}</span>
        </Button>)}
      </div>}
      <Textarea ref={field} data-message="" rows={1} resize="none" bespoke
        aria-label={label} disabled={disabled || reading} placeholder={placeholder}
        title="Enter to send · Shift + Enter for a new line"
        onPaste={e => {
          if (!handoff && e.clipboardData?.files?.length) { e.preventDefault(); choose(e.clipboardData.files[0]); }
        }}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return;
          if ((e.metaKey || e.ctrlKey) && ["b","i"].includes(e.key)) {
            e.preventDefault(); wrap(e.key === "b" ? "**" : "*"); return;
          }
          if (e.key === "Escape") setAt(null);
          if (suggestions.length && ["ArrowDown", "ArrowUp"].includes(e.key)) {
            e.preventDefault();
            const next = (selected + (e.key === "ArrowDown" ? 1 : -1) + suggestions.length) % suggestions.length;
            highlight(next);
            field.current?.closest("[data-writing]")?.querySelectorAll("button")[next]?.scrollIntoView?.({block: "nearest"});
            return;
          }
          if ((e.key === "Tab" || e.key === "Enter") && !e.shiftKey && suggestions.length) {
            e.preventDefault(); mention(suggestions[selected].handle); return;
          }
          if (e.key === "Enter" && !e.shiftKey && !handoff) {
            e.preventDefault(); send();
          }
        }} maxLength={2000} value={text} onSelect={e => setAt(e.currentTarget.selectionStart)}
        onChange={e => { edit(e.target.value); highlight(0); setAt(e.target.selectionStart); }} />
    </div>
  </>;
}

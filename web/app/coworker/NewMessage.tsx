import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { createPrivateChannel, RecordError, type MissionChannel } from "@/lib/record";
import { formatCount } from "@/lib/format";
import { getActiveWorkspace } from "@/lib/workspace";
import styles from "./Channels.module.css";

type Person = { id: string; name: string };
const maxRecipients = 50;

export function NewMessage({ agents = [], conn, workspace, people, trigger, close, created }: {
  agents?: MissionChannel[]; conn: string; workspace: string; people: Person[]; trigger: HTMLButtonElement; close: () => void; created: (id: string) => void;
}) {
  const [query, search] = useState("");
  const [members, select] = useState<string[]>([]);
  const [title, setTitle] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const form = useRef<HTMLFormElement>(null);
  const group = members.length > 1;
  const full = members.length >= maxRecipients;
  const match = query.trim().toLowerCase();
  const visible = people.filter(p => [p.name, p.id].some(s => s.toLowerCase().includes(match)));
  const matchingAgents = members.length ? [] : agents.filter(c =>
    [c.title, c.agent?.handle, c.agent?.purpose].some(v => v?.toLowerCase().includes(match)));
  const names = new Set<string>();
  const duplicates = new Set<string>();
  for (const { name } of people) {
    if (names.has(name)) duplicates.add(name);
    names.add(name);
  }
  const label = (p: Person) => duplicates.has(p.name) ? p.name + " · " + p.id.replace(/^user:/, "") : p.name || p.id;

  function toggle(id: string) {
    setError("");
    select(current => current.includes(id) ? current.filter(m => m !== id) : [...current, id]);
  }

  async function start() {
    if (pending || !members.length || getActiveWorkspace() !== workspace) return;
    setPending(true);
    setError("");
    try {
      const groupTitle = group ? title.trim() : "";
      const { id } = await createPrivateChannel(conn, members, groupTitle || undefined);
      // A connection or profile switch may have unmounted this picker during the write.
      if (form.current?.isConnected && getActiveWorkspace() === workspace) created(id);
    } catch (e) {
      setError(e instanceof RecordError && !e.message.startsWith("[") ? e.message : "Couldn’t open this chat. Try again.");
      setPending(false);
    }
  }

  return <Dialog open onOpenChange={open => { if (!open && !pending) close(); }}>
    <DialogContent maxWidth="460px" closeDisabled={pending} className={styles.dialog}
      onCloseAutoFocus={event => {
        // The toolbar button is outside this conditionally mounted dialog.
        event.preventDefault();
        trigger.focus();
      }}>
      <DialogHeader>
        <DialogTitle>New message</DialogTitle>
        <DialogDescription>{agents.length ? "Message an agent privately, or choose people for a direct or group chat." : people.length
          ? "Choose one person for a direct message or several for a private group chat."
          : "No other people are available to message in this workspace."}</DialogDescription>
      </DialogHeader>
      {(!!people.length || !!agents.length) && <form className={styles.picker} ref={form}
        onSubmit={e => { e.preventDefault(); void start(); }}>
        <Input type="search" aria-label="Search people" placeholder={agents.length ? "Search people and agents" : "Search people"} autoComplete="off"
          leading={<Icon name="search" />} value={query} disabled={pending} onChange={e => search(e.target.value)}
          onKeyDown={e => {
            if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
            e.preventDefault();
            if (!visible.length && matchingAgents.length === 1) { created(matchingAgents[0].id); return; }
            if (visible.length === 1 && !members.includes(visible[0].id) && !full) {
              toggle(visible[0].id);
              search("");
            }
          }} />
        {!!members.length && <div className={styles.recipients} aria-label="Selected people" role="group">
          {people.filter(p => members.includes(p.id)).map(p =>
            <Button key={p.id} type="button" variant="outline" disabled={pending} onClick={() => toggle(p.id)}
              aria-label={"Remove " + label(p)}><span className={styles.truncate}>{label(p)}</span><Icon name="close" /></Button>)}
        </div>}
        <div className={styles.people} role="group" aria-label="People">
          {matchingAgents.map(c =>
            <Button key={c.id} type="button" variant="ghost" disabled={pending} title={c.agent?.purpose}
              onClick={() => created(c.id)}><Icon name="agents" />{c.title}<span className={styles.meta}>Agent</span></Button>)}
          {!visible.length && !matchingAgents.length && <p role="status" className={styles.meta}>{agents.length ? "No matches." : "No people match your search."}</p>}
          {visible.map(p => <label className={styles.person} key={p.id}>
            <Checkbox disabled={pending || (full && !members.includes(p.id))}
              checked={members.includes(p.id)} onChange={() => toggle(p.id)} aria-label={label(p)} />
            {label(p)}
          </label>)}
        </div>
        {group && <label className={styles.field}>Group name (optional)
          <Input maxLength={120} value={title} onChange={e => setTitle(e.target.value)} disabled={pending} />
        </label>}
        {error && <p role="alert">{error}</p>}
        <div className={styles.line}>
          <span className={styles.meta} role="status">{pending ? "Opening chat…" :
            formatCount(members.length) + " selected" + (full ? " · limit reached" : "")}</span>
          <span className="flex-1" />
          <Button type="button" variant="outline" onClick={close} disabled={pending}>Cancel</Button>
          <Button type="submit" disabled={pending || !members.length}>{group ? "Open group chat" : "Open direct message"}</Button>
        </div>
      </form>}
    </DialogContent>
  </Dialog>;
}

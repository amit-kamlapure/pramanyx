"use client";

import { useContext, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AppSwitcher, platformHref } from "@/components/shell/AppSwitcher";
import { AuthControl } from "@/components/AuthControl";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { PramanyxMark } from "@/components/ui/brand";
import { SelectField } from "@/components/ui/select";
import { ChatPanel } from "@/components/ChatPanel";
import { ThreadsRail } from "@/components/ThreadsRail";
import { getConnections, getWorkspaces } from "@/lib/api";
import { useExperience } from "@/lib/profiles";
import { DiscoverPositionContext, PendingDiscoverSwitch, type DiscoverPosition } from "@/components/discover/host";
import { useSearchVisibility } from "@/lib/searchVisibility";
import { WorkspaceViews } from "./WorkspaceViews";
import styles from "./Coworker.module.css";

const destinations = [
  ["New chat", "plus", "coworker"],
  ["Library", "playbook", "conversations"],
  ["Agents", "agents", "agentic-ops"],
  ["Discover", "compass", "discover"],
  ["Schedules", "clock", "schedules"],
  ["Customizations", "sliders", "settings"],
] as const;

type Thread = { id?: string; key: number; agent?: string; question?: string };
type Choice = { id: string; name: string };

export default function Coworker() {
  // StandaloneGuard has already resolved the active workspace and the reader's profile.
  const { allows, workspace } = useExperience();
  const pendingRef = useContext(PendingDiscoverSwitch);
  const scope = useSearchVisibility().key;
  const position = useRef<DiscoverPosition | undefined>(undefined);
  const [resume, restore] = useState<DiscoverPosition>();
  const [choices, list] = useState<Choice[]>([]);
  const [conn, setConn] = useState("");
  const [notice, note] = useState("Opening Coworker…");
  const [rail, show] = useState(false);
  const [active, select] = useState<string | null>(null);
  const [thread, open] = useState<Thread>({ key: 0 });
  const [selected, setView] = useState("Chat");
  const links = destinations.filter(([, , tool]) => allows(tool));
  const view = links.some(([name]) => name === selected) ? selected : "Chat";

  function navigate(name: string) {
    if (name !== "Discover") {
      position.current = undefined;
      restore(undefined);
    }
    setView(name);
    if (window.innerWidth < 800) show(false);
  }

  function change(id?: string, agent?: string, target?: string, question?: string, destination = "Chat") {
    if (target && target !== conn) {
      if (!choices.some(c => c.id === target)) {
        note("This agent uses a connection outside this workspace.");
        return;
      }
      if (pendingRef) pendingRef.current = destination === "Discover" && position.current
        ? { ...position.current, connection: target, scope } : null;
      setConn(target);
      window.history.replaceState(null, "", "/coworker?conn=" + encodeURIComponent(target));
    }
    note("");
    select(id ?? null);
    open(prev => ({ id, agent, question, key: prev.key + 1 }));
    navigate(destination);
  }

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 800px)");
    const resize = () => show(desktop.matches);
    resize();
    desktop.addEventListener("change", resize);
    return () => desktop.removeEventListener("change", resize);
  }, []);

  useEffect(() => {
    let current = true;
    Promise.all([getWorkspaces(), getConnections()])
      .then(([spaces, conns]) => {
        if (!current) return;
        const space = spaces.find(s => s.id === workspace);
        const ids = new Set(space?.accessible_connection_ids ?? space?.connection_ids ?? []);
        const rows = conns.filter(c => ids.has(c.id));
        list(rows);
        const wanted = new URLSearchParams(location.search).get("conn");
        const initial = wanted ? rows.find(c => c.id === wanted) : rows[0];
        if (initial) {
          const saved = pendingRef?.current;
          if (pendingRef) pendingRef.current = null;
          if (saved && saved.connection === initial.id && saved.scope === scope) {
            restore(saved);
            setView("Discover");
          }
          setConn(initial.id);
          note("");
        } else {
          note(rows.length ? "Choose an accessible connection." : "Add a connection in the workspace to get started.");
        }
      })
      .catch(() => { if (current) note("Sign in or check your connection, then reload."); });
    return () => { current = false; };
  }, [workspace, scope, pendingRef]);

  const toggle = <Button size="sm" variant="ghost" aria-label={rail ? "Collapse navigation" : "Open navigation"}
    aria-expanded={rail} onClick={() => show(!rail)}><Icon name="panel" size={18} /></Button>;
  return <main className={styles.shell} onKeyDown={e => {
    if (e.key === "Escape" && window.innerWidth < 800) show(false);
  }}>
    {rail && <>
      <div className={styles.shade} onClick={() => show(false)} />
      <aside className={styles.side}>
        <div className={styles.bar}>
          <a className={styles.brand} href={platformHref(conn)} aria-label="Back to Pramanyx">
            <PramanyxMark size={22} /> Coworker
          </a>
          <div className="flex-1" />{toggle}
        </div>
        <nav className={styles.nav} aria-label="Coworker">
          {links.map(([label, icon, tool]) => <Button variant="link" type="button" key={tool} className={styles.item}
            aria-current={view === label ? "page" : undefined}
            onClick={() => label === "New chat" ? change() : navigate(label)}>
            <Icon name={icon} size={18} />{label}
          </Button>)}
        </nav>
        {conn && allows("conversations") && view !== "Library" && <ThreadsRail key={conn} coworker connectionId={conn} activeSessionId={active}
          onSelect={id => change(id)} onNew={() => change()} />}
      </aside>
    </>}
    <div className={styles.body}>
      <header className={styles.bar}>
        {!rail && toggle}
        <h1 className="font-semibold">{view === "Chat" ? (rail ? "Chat" : "Coworker") : view}</h1>
        {view !== "Chat" && <Button size="sm" variant="ghost" onClick={() => navigate("Chat")}>Back to chat</Button>}
        <div className="flex-1" />
        <SelectField aria-label="Connection" disabled={!choices.length} style={{ maxWidth: "42vw" }}
          value={conn} onChange={e => {
            const next = e.target.value;
            if (next && next !== conn) change(undefined, undefined, next, undefined, view);
          }}>
          {!conn && <option value="">Connection</option>}
          {choices.map(c => <option value={c.id} key={c.id}>{c.name}</option>)}
        </SelectField>
        <AppSwitcher current="coworker" connectionId={conn} />
        <AuthControl />
      </header>
      {notice && <div className={styles.content} role="status">{notice}{" "}
        {notice.startsWith("Add a connection") && <Link href="/?tab=home">Open workspace</Link>}
      </div>}
      {conn && <>
        <section className={styles.view} hidden={view !== "Chat"}>
          <ChatPanel key={thread.key} connectionId={conn} beside coworkerSubmit initialMode="ask"
            initialAgentId={thread.agent} initialQuestion={thread.question} restoreSessionId={thread.id}
            onSession={select} onNew={() => change()} />
        </section>
        {view !== "Chat" && <section className={styles.view} key={view + conn} aria-label={view}>
          {view === "Library" ? <ThreadsRail page coworker connectionId={conn} activeSessionId={active}
            onSelect={id => change(id)} onNew={() => change()} /> :
            <DiscoverPositionContext.Provider value={{ initial: resume, changed: next => { position.current = next; } }}>
              <WorkspaceViews conn={conn} connections={choices} view={view}
                onChat={(agent, target, question) => change(undefined, agent, target, question)} />
            </DiscoverPositionContext.Provider>}
        </section>}
      </>}
    </div>
  </main>;
}

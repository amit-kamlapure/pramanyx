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

const navigationPreference = "pramanyx.coworker.compact";

const destinations = [
  ["New chat", "plus", "coworker"],
  ["Collab", "message", "record"],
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
  const [beside, split] = useState(false);
  const [historyOpen, historyTab] = useState(false);
  const [desktop, setDesktop] = useState(false);
  const [compact, setCompact] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const expanded = desktop ? !compact : drawer;
  const navigationAction = expanded ? "Collapse navigation" : desktop ? "Expand navigation" : "Open navigation";

  function toggleNavigation() {
    if (!desktop) return setDrawer(!drawer);
    setCompact(!compact);
    try { localStorage.setItem(navigationPreference, compact ? "0" : "1"); }
    catch { /* The in-memory choice still applies to every Coworker view. */ }
  }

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
    if (name === "Collab" || view === "Collab") {
      const url = new URL(window.location.href);
      if (name === "Collab") {
        url.searchParams.set("view", "channels");
        // Pin the default connection too. On a switch, change() has already set the new one.
        if (conn && !url.searchParams.has("conn")) url.searchParams.set("conn", conn);
      } else url.searchParams.delete("view");
      if (name !== view) { url.searchParams.delete("missionChannel"); url.searchParams.delete("missionMessage"); }
      window.history.replaceState(null, "", url);
    }
    if (name !== "Collab") split(false);
    setView(name);
    setDrawer(false);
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
    try { setCompact(localStorage.getItem(navigationPreference) === "1"); }
    catch { /* Use the expanded desktop default. */ }
    const screen = window.matchMedia("(min-width: 800px)");
    const resize = () => {
      setDesktop(screen.matches);
      setDrawer(false);
    };
    resize();
    screen.addEventListener("change", resize);
    return () => screen.removeEventListener("change", resize);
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
          if (new URLSearchParams(location.search).get("view") === "channels") {
            setView("Collab");
          } else if (saved && saved.connection === initial.id && saved.scope === scope) {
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

  const paired = beside && view === "Collab" && allows("conversations");
  const toggle = <Button autoFocus={drawer} size="sm" variant="ghost" aria-label={navigationAction} title={navigationAction}
    aria-expanded={expanded} onClick={toggleNavigation}><Icon name="panel" size={18} /></Button>;
  return <main className={styles.shell} onKeyDown={e => {
    if (e.key === "Escape" && drawer) setDrawer(false);
  }}>
    {drawer && <div className={styles.shade} onClick={() => setDrawer(false)} />}
    {(desktop || drawer) &&
      <aside className={styles.side} data-compact={!expanded || undefined}>
        <div className={styles.bar}>
          <a className={styles.brand} href={platformHref(conn)} aria-label="Back to Pramanyx">
            <PramanyxMark size={22} /> <span>Coworker</span>
          </a>
          <div className="flex-1" />{toggle}
        </div>
        <nav className={styles.nav} aria-label="Coworker">
          {links.map(([label, icon, tool]) => <Button variant="link" type="button" key={tool} className={styles.item} title={label} aria-label={label}
            aria-current={view === label ? "page" : undefined}
            onClick={() => label === "New chat" ? change() : navigate(label)}>
            <Icon name={icon} size={18} /><span>{!expanded && label === "Customizations" ? "Customize" : label}</span>
          </Button>)}
        </nav>
        {expanded && conn && allows("conversations") && view !== "Library" && <ThreadsRail key={conn} coworker connectionId={conn} activeSessionId={active}
          onSelect={id => change(id)} onNew={() => change()} />}
      </aside>}
    <div className={styles.body} data-split={paired || undefined}>
      <header className={styles.bar}>
        {!desktop && !drawer && toggle}
        <h1 className="font-semibold">{view === "Chat" ? (desktop || drawer ? "Chat" : "Coworker") : view}</h1>
        {view !== "Chat" && <Button size="sm" variant="ghost" aria-label="Back to chat" title="Back to chat" onClick={() => navigate("Chat")}>
          <span className={styles.backText}>Back to chat</span><span className={styles.backIcon}><Icon name="back" /></span>
        </Button>}
        <div className="flex-1" />
        {view === "Collab" && allows("conversations") && <Button size="sm" variant="outline"
          aria-label="Ask Coworker" title="Ask Coworker" aria-pressed={paired} onClick={() => { split(!paired); historyTab(false); }}><Icon name="agents" /><span className={styles.backText}>Ask Coworker</span></Button>}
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
        <div className={styles.panes}>
        <section className={styles.view + " " + styles.assistant} hidden={view !== "Chat" && !paired}>
          {paired && <div className={styles.agentBar}>
            <PramanyxMark size={22} /><strong>Coworker</strong>
            <span className="flex-1" />
            <Button variant="ghost" aria-label="New conversation" title="New conversation" onClick={() => {
              historyTab(false); select(null); open(prev => ({key: prev.key + 1}));
            }}><Icon name="plus" /></Button>
            <Button variant="ghost" aria-label="Close Coworker" onClick={() => split(false)}><Icon name="close" /></Button>
          </div>}
          {paired && <div className={styles.tabs}>
            <Button variant="ghost" aria-pressed={!historyOpen} onClick={() => historyTab(false)}><Icon name="message" />Messages</Button>
            <Button variant="ghost" aria-pressed={historyOpen} onClick={() => historyTab(true)}><Icon name="history" />History</Button>
          </div>}
          {paired && historyOpen && <ThreadsRail key={conn} page coworker connectionId={conn} activeSessionId={active}
            onSelect={id => { historyTab(false); select(id); open(prev => ({ id, key: prev.key + 1 })); }}
            onNew={() => { historyTab(false); select(null); open(prev => ({ key: prev.key + 1 })); }} />}
          <div className={styles.view} hidden={paired && historyOpen}>
          <ChatPanel key={thread.key} connectionId={conn} beside coworkerSubmit initialMode="ask"
            initialAgentId={thread.agent} initialQuestion={thread.question} restoreSessionId={thread.id}
            onSession={select} onNew={() => {
              if (!paired) change();
              else { select(null); open(prev => ({ key: prev.key + 1 })); }
            }} />
          </div>
        </section>
        {view !== "Chat" && <section className={styles.view} key={view === "Collab" ? JSON.stringify([view, conn, scope]) : view + conn} aria-label={view}>
          {view === "Library" ? <ThreadsRail page coworker connectionId={conn} activeSessionId={active}
            onSelect={id => change(id)} onNew={() => change()} /> :
            <DiscoverPositionContext.Provider value={{ initial: resume, changed: next => { position.current = next; } }}>
              <WorkspaceViews conn={conn} connections={choices} view={view}
                onChat={(agent, target, question) => change(undefined, agent, target, question)} />
            </DiscoverPositionContext.Provider>}
        </section>}
        </div>
      </>}
    </div>
  </main>;
}

"use client";

import { useContext, useEffect, useRef, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import { useSearchParams } from "next/navigation";
import { AppSwitcher } from "@/components/shell/AppSwitcher";
import { AccountMenu } from "./AccountMenu";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { CoworkerMark } from "@/components/ui/brand";
import { ChatPanel } from "@/components/ChatPanel";
import { ThreadsRail } from "@/components/ThreadsRail";
import { getConnections, getWorkspaces } from "@/lib/api";
import { resumeSlack } from "@/lib/record";
import { useExperience } from "@/lib/profiles";
import { PendingCoworkerSwitch } from "@/components/profiles/coworkerSwitch";
import { DiscoverPositionContext, type DiscoverPosition } from "@/components/discover/host";
import { useSearchVisibility } from "@/lib/searchVisibility";
import { WorkspaceViews } from "./WorkspaceViews";
import { Start } from "./Start";
import styles from "./Coworker.module.css";

const AnswerChecks = dynamic(() => import("./AnswerChecks"));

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
  const scope = useSearchVisibility().key;
  const query = useSearchParams();
  const slack = query.get("slack");
  const [selected, setView] = useState("Chat");
  // StandaloneGuard remounts on workspace and connection changes. A profile
  // revision can change visibility without changing the guard's actor key.
  return <CoworkerSession key={JSON.stringify([scope, !!slack])} scope={scope} slack={slack}
    selected={selected} setView={setView}
    wanted={query.get("conn") || ""} requested={query.get("workspace_id")} />;
}

function CoworkerSession({ scope, slack, wanted, requested, selected, setView }: {
  scope: string; slack: string | null; wanted: string; requested: string | null;
  selected: string; setView: (name: string) => void;
}) {
  const { allows, workspace } = useExperience();
  const pendingRef = useContext(PendingCoworkerSwitch);
  const retire = useRef<(() => void) | null>(null);
  const position = useRef<DiscoverPosition | undefined>(undefined);
  const [resume, restore] = useState<DiscoverPosition>();
  const [choices, list] = useState<Choice[]>([]);
  const [workspaces, setWorkspaces] = useState<Choice[]>([]);
  const [conn, setConn] = useState("");
  const [notice, note] = useState("Opening Coworker…");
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
  const links = destinations.filter(([, , tool]) => allows(tool));
  const view = selected === "Answer checks" && allows("evals") && allows("agentic-ops") && allows("query")
    ? selected : links.some(([name]) => name === selected) ? selected : "Chat";

  function navigate(name: string) {
    if (name !== "Discover") {
      position.current = undefined;
      restore(undefined);
    }
    if (name === "Collab" || view === "Collab" || view === "Answer checks") {
      const url = new URL(window.location.href);
      if (name === "Collab") {
        url.searchParams.set("view", "channels");
        // Pin the default connection too.
        if (conn && !url.searchParams.has("conn")) url.searchParams.set("conn", conn);
      } else url.searchParams.delete("view");
      if (name !== view) {
        url.searchParams.delete("missionChannel");
        url.searchParams.delete("missionMessage");
        url.searchParams.delete("thread");
      }
      window.history.replaceState(null, "", url);
    }
    setView(name);
    setDrawer(false);
  }

  function change(id?: string, agent?: string, target?: string, question?: string, destination = "Chat") {
    if (!retire.current) return;
    if (target && target !== conn) {
      const next = choices.find(c => c.id === target);
      if (!next) {
        note("This agent uses a connection outside this workspace.");
        return;
      }
      if (pendingRef) pendingRef.current = {
        connection: target, scope, destination, agent, question,
        position: destination === "Discover" ? position.current : undefined,
      };
      // Retire the old readers now. Next can publish the URL later, and only
      // the new guard may start suggestions and prewarm for the destination.
      retire.current();
      setConn("");
      list([]);
      note(`Checking access to ${next.name}…`);
      const params = new URLSearchParams({workspace_id: workspace, conn: target});
      if (destination === "Collab") params.set("view", "channels");
      window.history.replaceState(null, "", "/coworker?" + params);
      return;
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
    const controller = new AbortController();
    const close = () => {
      retire.current = null;
      controller.abort();
    };
    // Never interpret an old response using a newer location, even if the
    // transport ignored cancellation or Next hasn't remounted the guard yet.
    const current = () => {
      const query = new URLSearchParams(location.search);
      return !controller.signal.aborted && query.getAll("conn").length <= 1 &&
        (query.get("conn") || "") === wanted && query.get("workspace_id") === requested &&
        query.get("slack") === slack;
    };
    if (!current()) return close;
    retire.current = close;
    if (slack) {
      setView("Collab");
      note("Opening your private Slack answer…");
    }
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]);
    Promise.all([getWorkspaces(signal), getConnections(signal)])
      .then(async ([spaces, conns]) => {
        if (!current()) return;
        signal.throwIfAborted();
        const space = spaces.find(s => s.id === workspace);
        setWorkspaces(spaces);
        const ids = new Set(space?.accessible_connection_ids ?? space?.connection_ids ?? []);
        const rows = conns.filter(c => ids.has(c.id));
        list(rows);
        if (slack) {
          const thread = await resumeSlack(slack, workspace, controller.signal);
          if (!current()) return;
          const url = new URL(location.href);
          url.searchParams.delete("slack");
          url.searchParams.set("view", "channels");
          url.searchParams.set("conn", thread.connection);
          url.searchParams.set("missionChannel", thread.channel);
          url.searchParams.set("missionMessage", thread.channel + "." + thread.root);
          window.history.replaceState(null, "", url);
          close();
          list([]);
          return; // The linked source must pass its own checks, too.
        }
        const initial = wanted ? rows.find(c => c.id === wanted) : rows[0];
        const saved = pendingRef?.current;
        if (pendingRef) pendingRef.current = null;
        if (initial) {
          if (new URLSearchParams(location.search).get("view") === "channels") {
            setView("Collab");
          } else if (new URLSearchParams(location.search).get("view") === "checks") {
            setView("Answer checks");
          } else if (saved && saved.connection === initial.id && saved.scope === scope) {
            restore(saved.position);
            setView(saved.destination);
            open({ key: 0, agent: saved.agent, question: saved.question });
          }
          setConn(initial.id);
          note("");
        } else {
          note(rows.length ? "Choose an accessible connection." : "Add a connection in the workspace to get started.");
        }
      })
      .catch(() => {
        if (!current()) return;
        controller.abort(); // One failed metadata read makes the other obsolete.
        note(slack ?
          "Couldn’t open this answer. Check the linked account and workspace, then click Continue in Collab on the latest Slack message." :
          "Sign in or check your connection, then reload.");
      });
    return close;
  }, [workspace, scope, pendingRef, wanted, requested, slack, setView]);

  const toggle = <Button autoFocus={drawer} size="sm" variant="ghost" aria-label={navigationAction} title={navigationAction}
    aria-expanded={expanded} onClick={toggleNavigation}><Icon name="panel" size={18} /></Button>;
  return <main className={styles.shell} onKeyDown={e => {
    if (e.key === "Escape" && drawer && !e.defaultPrevented &&
      !e.currentTarget.querySelector('aside [aria-haspopup][aria-expanded="true"]')) setDrawer(false);
  }}>
    {drawer && <div className={styles.shade} onClick={() => setDrawer(false)} />}
    <aside className={styles.side} hidden={!desktop && !drawer} data-compact={!expanded || undefined}>
      <div className={styles.bar}>
        <div className={styles.products}>
          <a className={styles.brand} href={"/coworker?" + new URLSearchParams({workspace_id:workspace, ...(conn ? {conn} : {})})}
            title="Coworker home" aria-label="Coworker home">
            <CoworkerMark size={expanded ? 18 : 22} />
          </a>
          {(desktop || drawer) && <AppSwitcher current="coworker" compact={!expanded} connectionId={conn} />}
        </div>
        {(desktop || drawer) && toggle}
      </div>
      <div className={styles.scroll}>
        <nav className={styles.nav} aria-label="Coworker">
          {links.map(([label, icon, tool]) => <Button variant="link" type="button" key={tool} className={styles.item} title={label} aria-label={label}
            aria-current={view === label || (view === "Chat" && label === "New chat" && !active) ? "page" : undefined}
            onClick={() => label === "New chat" ? change() : navigate(label)}>
            <Icon name={icon} size={18} /><span>{!expanded && label === "Customizations" ? "Customize" : label}</span>
          </Button>)}
        </nav>
        {expanded && conn && allows("conversations") && view !== "Library" && <ThreadsRail key={conn} coworker connectionId={conn} activeSessionId={active}
          onSelect={id => change(id)} onNew={() => change()} />}
      </div>
      <AccountMenu expanded={expanded} spaces={workspaces} choices={choices} conn={conn}
        onConnection={next => change(undefined, undefined, next, undefined, view)}
        onSettings={() => navigate("Customizations")} />
    </aside>
    <div className={styles.body}>
      {(!desktop || view !== "Chat") && <header className={styles.bar}>
        {!desktop && !drawer && toggle}
        <h1 className="font-semibold">{view === "Chat" ? (desktop || drawer ? "Chat" : "Coworker") : view}</h1>
        {view !== "Chat" && <Button size="sm" variant="ghost" aria-label="Back to chat" title="Back to chat" onClick={() => navigate("Chat")}>
          <span className={styles.backText}>Back to chat</span><span className={styles.backIcon}><Icon name="back" /></span>
        </Button>}
      </header>}
      {notice && <div className={styles.content} role="status">{notice}{" "}
        {notice.startsWith("Add a connection") && <Link href="/?tab=home">Open workspace</Link>}
      </div>}
      {conn && <>
        <div className={styles.panes}>
        <section className={styles.view} hidden={view !== "Chat"}>
          <ChatPanel key={thread.key} connectionId={conn} beside coworkerSubmit initialMode="ask"
            startPage={view==="Chat" && !thread.question && !thread.agent ?
              (composer,suggestions,fill)=><Start key={JSON.stringify([scope,conn])} connection={conn} connectionName={choices.find(c=>c.id===conn)?.name}
                select={id=>change(id)} suggestions={suggestions} fill={fill}>{composer}</Start> : undefined}
            initialAgentId={thread.agent} initialQuestion={thread.question} restoreSessionId={thread.id}
            onSession={select} onNew={() => change()} />
        </section>
        {view !== "Chat" && <section className={styles.view} key={view === "Collab" ? JSON.stringify([view, conn, scope]) : view + conn} aria-label={view}>
          {view === "Answer checks" ? <AnswerChecks conn={conn} /> : view === "Library" ? <ThreadsRail page coworker connectionId={conn} activeSessionId={active}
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

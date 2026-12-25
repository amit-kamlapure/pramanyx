"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { CommandPalette, GlobalCommands } from "@/components/CommandPalette";
import { AskPanelHost, AskPushedPage } from "@/components/ask/AskPanel";
import { createWorkspace, deleteWorkspace, getConnections, updateWorkspace, type Connection, type Workspace } from "@/lib/api";
import { newAskTab, queueAsk } from "@/lib/askPanel";
import { NAVIGATE_EVENT, type NavigateRequest } from "@/lib/navigate";
import { useExperience } from "@/lib/profiles";
import { SchemaProvider } from "@/lib/schema-context";
import { PageChromeProvider, StatusStrip } from "./PageChrome";
import { InspectorHost, InspectorProvider } from "./Inspector";
import { Sidebar, Topbar, VALID_TABS, type NavTab } from "./PlatformNavigation";
import { RouteConnection } from "./routeConnection";
import { useNavCounts } from "./useNavCounts";

// Detail pages retain their own Next routes and query strings. Only crossing
// back to a main destination should construct a new root address.
export default function PlatformRoute({ owner, route, spaces, conn, children }: {
  owner: NavTab; route: string; spaces: Workspace[]; conn: string; children: ReactNode;
}) {
  const experience = useExperience();
  const { workspace, allows } = experience;
  const pathname = usePathname();
  const [selection, select] = useState(conn);
  const [connections, setConnections] = useState<Connection[]>();
  const [search, showSearch] = useState(false);
  const counts = useNavCounts(workspace);
  const space = spaces.find(w => w.id === workspace);
  const ids = space?.accessible_connection_ids ?? space?.connection_ids ?? [];
  const selected = ids.includes(selection) ? selection : "";
  const current = connections?.find(c => c.id === selected);
  const chat = allows("chat") && route !== "coworker-chat";
  const active = owner === "conversations" && allows("home") ? "home" : owner;
  useEffect(() => {
    let live = true;
    getConnections().then(rows => { if (live) setConnections(rows); })
      .catch(() => { if (live) setConnections([]); });
    return () => { live = false; };
  }, [workspace]);

  const navigate = useCallback((tab: string, params: Record<string, string> = {}) => {
    if (!VALID_TABS.has(tab as NavTab)) return;
    const query = new URLSearchParams({ ...(selected && {conn: selected}), ...params, tab });
    window.location.assign("/?" + query);
  }, [selected]);
  function switchWorkspace(id: string) {
    localStorage.setItem("pramanyx_last_workspace", id);
    window.location.assign("/?tab=home");
  }
  function ask(question?: string) {
    showSearch(false);
    if (!chat) return navigate("chat");
    newAskTab(selected);
    if (question) queueAsk(selected, question, "");
  }
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        showSearch(true);
      }
    };
    const open = (event: Event) => {
      const {tab, params} = (event as CustomEvent<NavigateRequest>).detail;
      navigate(tab, params);
    };
    window.addEventListener("keydown", key);
    window.addEventListener(NAVIGATE_EVENT, open);
    return () => {
      window.removeEventListener("keydown", key);
      window.removeEventListener(NAVIGATE_EVENT, open);
    };
  }, [navigate]);

  return <PageChromeProvider pageKey={pathname}>
    <InspectorProvider pageKey={pathname}>
      <div className="aug-app">
        <Topbar selectedConn={selected} workspaces={spaces} selectedWorkspace={workspace}
          theme={document.documentElement.dataset.theme === "light" ? "light" : "dark"}
          onSearchOpen={() => showSearch(true)} onWorkspaceChange={switchWorkspace}
          onCreateWorkspace={async name => {
            const created = await createWorkspace(name, []);
            switchWorkspace(created.id);
            return created;
          }}
          onUpdateWorkspace={async (id, connectionIds, settings) => {
            await updateWorkspace(id, {connection_ids: connectionIds, settings_override: settings});
            window.location.reload();
          }}
          onDeleteWorkspace={async id => {
            await deleteWorkspace(id);
            if (workspace === id) switchWorkspace("");
            else window.location.reload();
          }} />
        <div className="aug-body">
          <Sidebar tab={active} onNavigate={navigate} selectedConn={selected} counts={counts} />
          <SchemaProvider connId={selected}>
            <AskPushedPage hidden={!chat} reflow>
              <div className="aug-route-content">
                <RouteConnection.Provider value={select}>{children}</RouteConnection.Provider>
              </div>
            </AskPushedPage>
          </SchemaProvider>
          <InspectorHost />
          {chat && <AskPanelHost connectionId={selected} />}
        </div>
        <StatusStrip connection={current ? { name: current.name } : null} resolving={!connections} running={counts?.runningNow ?? 0} />
        <GlobalCommands onNavigate={navigate} onGoToChat={ask} />
        <CommandPalette open={search} onClose={() => showSearch(false)} workspaceId={workspace}
          selectedConn={selected} onNavigate={navigate} onGoToChat={ask}
          onOpenRun={(id, conversation, connection, canvas) => navigate(canvas ? "canvas-workspace" : "chat", {
            ...(connection && {conn: connection}), ...(canvas && {canvas}), [conversation ? "chat" : "run"]: id,
          })} />
      </div>
    </InspectorProvider>
  </PageChromeProvider>;
}

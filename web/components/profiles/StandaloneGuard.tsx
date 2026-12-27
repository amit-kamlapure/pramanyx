"use client";
import { NEED_WORKSPACE, WorkspaceAccess } from "@/components/profiles/WorkspaceAccess";

import { Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import dynamic from "next/dynamic";
import { needsPlatformNavigation, routeOwners } from "@/components/shell/routeOwner";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { PendingCoworkerSwitch, type CoworkerSwitch } from "./coworkerSwitch";
import { AuthControl } from "@/components/AuthControl";
import { Button } from "@/components/ui/button";
import { Loading } from "@/components/ui/states";
import { getWorkspaces, SignInRequired, type Workspace } from "@/lib/api";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { ExperienceContext, useResolvedExperience, WORKSPACE_UNAVAILABLE } from "@/lib/profiles";
import {
  getActiveWorkspace, installWorkspaceHeader, setActiveWorkspace, workspaceHolding, WORKSPACE_EVENT,
} from "@/lib/workspace";

const PlatformRoute = dynamic(() => import("@/components/shell/PlatformRoute"), {
  ssr: false, loading: () => loading,
});

type Owner = NonNullable<ReturnType<typeof routeOwners.get>>;
type Children = { children: ReactNode };
const loading = <Loading what="workspace" style={{ padding: 20 }} />;

export function StandaloneGuard({ children }: Children) {
  const pathname = usePathname();
  const route = pathname.split("/")[1];
  const owner = routeOwners.get(route);
  if (!owner) return children;
  return (
    <Suspense fallback={loading}>
      <StandaloneRoute route={route} owner={owner}>{children}</StandaloneRoute>
    </Suspense>
  );
}

function StandaloneRoute({ route, owner, children }: Children & { route: string; owner: Owner }) {
  const query = useSearchParams();
  const pending = useRef<CoworkerSwitch | null>(null);
  const conn = query.get("conn") || "";
  const requested = route === "pipelines" || route === "coworker" ? query.get("workspace_id") : null;
  const privateSearch = route === "coworker-chat" && query.get("private") === "1";
  if (query.getAll("conn").length > 1) return <Notice>Choose one connection to open this page.</Notice>;
  // A client-side navigation must never mount the next page under the previous scope.
  return (
    <WorkspaceGate key={JSON.stringify([route, conn, requested])} route={route} requested={requested} conn={conn} owner={owner} privateSearch={privateSearch}>
      {route === "coworker" ? <PendingCoworkerSwitch.Provider value={pending}>{children}</PendingCoworkerSwitch.Provider> : children}
    </WorkspaceGate>
  );
}

type GateProps = Children & { route: string; conn: string; owner: Owner; privateSearch: boolean };

function WorkspaceGate({ requested, ...props }: GateProps & { requested: string | null }) {
  const { owner, conn, route } = props;
  const [spaces, setSpaces] = useState<Workspace[]>([]);
  const [workspace, select] = useState<string>();
  const [failure, fail] = useState("");
  const [attempt, retry] = useState(0);

  useEffect(() => {
    installAuthFetch(getApiBase());
    installWorkspaceHeader();
    let live = true;
    const changed = () => {
      const id = getActiveWorkspace();
      if (!id) return; // A framed page clears its header on unmount.
      // Intelligence has its own picker. Keep its choice on re-mount after the profile changes.
      if (owner === "intelligence") {
        try { localStorage.setItem("pramanyx_last_workspace", id); } catch { /* storage unavailable */ }
      }
      select(id);
    };
    const controller = new AbortController();
    getWorkspaces(AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])).then((spaces) => {
      if (!live) return;
      if (!spaces.length) {
        setActiveWorkspace(null);
        fail(NEED_WORKSPACE);
        return;
      }
      let saved = getActiveWorkspace();
      try { saved ||= localStorage.getItem("pramanyx_last_workspace") || ""; } catch { /* private mode */ }
      const preferred = spaces.find(w => w.id === (requested || saved)) ?? spaces.find(w => w.is_default) ?? spaces[0];
      // A saved or linked workspace must still be permitted.
      const id = conn ? workspaceHolding(spaces, conn, preferred?.id ?? "") : preferred?.id ?? "";
      if (id === null || (requested && requested !== id)) {
        fail("This connection is unavailable in your workspaces.");
        return;
      }
      setSpaces(spaces);
      setActiveWorkspace(id);
      select(id);
      window.addEventListener(WORKSPACE_EVENT, changed);
    }).catch(error => {
      if (live) fail(error instanceof SignInRequired ? "Sign in to open your workspace." : "Couldn’t load your workspace.");
    });
    return () => {
      live = false;
      controller.abort();
      window.removeEventListener(WORKSPACE_EVENT, changed);
      setActiveWorkspace(null);
    };
  }, [attempt, conn, owner, requested]);

  if (failure === NEED_WORKSPACE) return <WorkspaceAccess coworker={route === "coworker" || route === "coworker-chat"}
    retry={() => { fail(""); retry(n => n + 1); }} />;
  if (failure) return <Notice retry={() => { fail(""); retry(n => n + 1); }}>{failure}</Notice>;
  return workspace === undefined ? loading : <ProfileGate spaces={spaces} key={workspace} workspace={workspace} {...props} />;
}

function ProfileGate({ workspace, spaces, owner, route, conn, privateSearch, children }: GateProps & { workspace: string; spaces: Workspace[] }) {
  // The prior page may have cleared the transport in its effect cleanup.
  useEffect(() => { setActiveWorkspace(workspace); }, [workspace]);
  const value = useResolvedExperience(workspace);
  // When the server chose the default, bind that real id before mounting readers.
  useEffect(() => {
    if (!workspace && value.ready && value.workspace) setActiveWorkspace(value.workspace);
  }, [workspace, value.ready, value.workspace]);
  if (value.error === WORKSPACE_UNAVAILABLE) {
    return <WorkspaceAccess coworker={owner === "coworker"} message={value.error} retry={() => window.location.reload()} />;
  }
  if (value.error) return <Notice retry={value.refresh}>Couldn’t load your profile.</Notice>;
  if (!value.ready || (!workspace && value.workspace)) return loading;
  if (!value.allows(owner) || (privateSearch && !value.allows("discover"))) {
    return <Notice>This page isn’t available in your profile.</Notice>;
  }
  const useShell = owner !== "coworker" && needsPlatformNavigation(route, window.parent !== window);
  return <ExperienceContext.Provider key={value.scope} value={value}>
    {useShell ? <PlatformRoute owner={owner} spaces={spaces} conn={conn} route={route}>
      {children}
    </PlatformRoute> : children}
  </ExperienceContext.Provider>;
}

function Notice({ children, retry }: Children & { retry?: () => void }) {
  return (
    <main className="aug-fs-sm flex flex-wrap items-center gap-3 p-5">
      <span role="status">{children}</span>
      {retry && <Button size="xs" variant="outline" onClick={retry}>Retry</Button>}
      <Link href="/?tab=home" target="_top">Go to Home</Link>
      {retry && <AuthControl />}
    </main>
  );
}

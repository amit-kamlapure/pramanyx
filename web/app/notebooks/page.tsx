"use client";

import { use, useEffect, useState } from "react";
import { getConnections, getWorkspaces, type Connection, type Workspace } from "@/lib/api";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { installWorkspaceHeader, setActiveWorkspace, workspaceHolding } from "@/lib/workspace";
import { PramanyxMark } from "@/components/ui/brand";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { NotebookLibrary } from "@/components/notebooks/NotebookLibrary";
import { message } from "@/components/notebooks/model";
import s from "@/components/notebooks/notebooks.module.css";

if (typeof window !== "undefined") {
  installAuthFetch(getApiBase());
  installWorkspaceHeader();
}

export default function Notebooks({ searchParams }: { searchParams: Promise<Record<string, string>> }) {
  const { workspace_id: requested, conn, book } = use(searchParams);
  const [scope, setScope] = useState<{ spaces: Workspace[]; ws: string; connections: Connection[]; id: string }>();
  const [error, fail] = useState("");
  useEffect(() => {
    let live = true;
    async function open() {
      const spaces = await getWorkspaces();
      if (!live) return;
      const saved = localStorage.getItem("pramanyx_last_workspace") || "";
      const ws = requested || (conn && workspaceHolding(spaces, conn, saved)) ||
        spaces.find(w => w.id === saved)?.id || spaces[0]?.id;
      const workspace = spaces.find(w => w.id === ws);
      if (!workspace) throw new Error("Open an accessible workspace to use notebooks.");
      setActiveWorkspace(ws);
      const allowed = workspace.accessible_connection_ids ?? workspace.connection_ids;
      const connections = (await getConnections()).filter(c => allowed.includes(c.id));
      if (!live) return;
      const id = conn ? connections.find(c => c.id === conn)?.id : connections[0]?.id;
      setScope({ spaces, ws, connections, id: id || "" });
    }
    void open().catch(e => { if (live) fail(message(e)); });
    return () => { live = false; setActiveWorkspace(null); };
  }, [requested, conn]);

  function change(ws: string, id?: string) {
    const params = new URLSearchParams({ workspace_id: ws });
    if (id) params.set("conn", id);
    // Full navigation runs the unsaved-draft guard and resets the workspace header.
    const destination = new URL("/notebooks", window.location.origin);
    destination.search = params.toString();
    window.location.assign(destination);
  }
  return <main className={s.page}>
    <header className={s.top}>
      <Button variant="ghost" size="icon" aria-label="Back to Pramanyx" onClick={() => { window.location.assign(new URL("/", window.location.origin)); }}><PramanyxMark /></Button>
      <h1 className="aug-fs-h2 font-semibold">Notebooks</h1>
      {scope && <>
        <SelectField aria-label="Workspace" value={scope.ws} onChange={e => change(e.target.value)}>
          {scope.spaces.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}
        </SelectField>
        {scope.connections.length > 0 && <SelectField aria-label="Connection" value={scope.id} onChange={e => change(scope.ws, e.target.value)}>
          {!scope.id && <option value="">Choose a connection</option>}
          {scope.connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </SelectField>}
      </>}
    </header>
    {scope?.id ? <NotebookLibrary key={scope.ws + ":" + scope.id} conn={scope.id} ws={scope.ws} initial={book} /> :
      <p className={s.empty} role="status">{error || (scope ? "Choose an available connection in this workspace." : "Opening workspace…")}</p>}
  </main>;
}

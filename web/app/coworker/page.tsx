"use client";
import { useEffect, useState } from "react";
import { AuthControl } from "@/components/AuthControl";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import {
  installWorkspaceHeader,
  setActiveWorkspace,
  workspaceHolding,
} from "@/lib/workspace";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
if (typeof window !== "undefined") {
  installAuthFetch(getApiBase());
  installWorkspaceHeader();
}
import { ChatPanel } from "@/components/ChatPanel";
import { ThreadsRail } from "@/components/ThreadsRail";
import { getConnections, getWorkspaces } from "@/lib/api";

type Choice = { id: string; name: string; workspace: string };
export default function Coworker() {
  const [choices, list] = useState<Choice[]>([]);
  const [conn, setConn] = useState("");
  const [notice, note] = useState("Opening Coworker…");
  const [rail, show] = useState(false);
  const [active, select] = useState<string | null>(null);
  const [thread, open] = useState<{ id?: string; key: number }>({ key: 0 });
  function change(id?: string) {
    select(id ?? null);
    open((prev) => ({ id, key: prev.key + 1 }));
    if (window.innerWidth < 780) show(false);
  }
  useEffect(() => {
    let current = true;
    show(window.innerWidth >= 900);
    Promise.all([getWorkspaces(), getConnections()])
      .then(([ws, conns]) => {
        if (!current) return;
        const preferred = localStorage.getItem("pramanyx_last_workspace") || "";
        const rows = conns
          .map((c) => ({
            id: c.id,
            name: c.name,
            workspace: workspaceHolding(ws, c.id, preferred) || "",
          }))
          .filter((c) => c.workspace);
        list(rows);
        const wanted = new URLSearchParams(location.search).get("conn");
        const selected = wanted
          ? rows.find((c) => c.id === wanted)
          : rows.find((c) => c.workspace === preferred) || rows[0];
        if (!selected) {
          note(
            rows.length
              ? "Choose an accessible connection."
              : "Add a connection in the workspace to get started.",
          );
          return;
        }
        setActiveWorkspace(selected.workspace);
        setConn(selected.id);
      })
      .catch(() => {
        if (current) note("Sign in or check your connection, then reload.");
      });
    return () => {
      current = false;
    };
  }, []);
  return (
    <main
      style={{
        height: "100dvh",
        display: "flex",
        flexDirection: "column",
        color: "var(--t1)",
        background: "var(--bg-1)",
      }}
    >
      <header
        style={{
          display: "flex",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 12,
          padding: "10px 16px",
          borderBottom: "1px solid var(--b2)",
        }}
      >
        <a
          href={
            conn ? "/?tab=chat&conn=" + encodeURIComponent(conn) : "/?tab=home"
          }
        >
          Pramanyx
        </a>
        <strong>Coworker</strong>
        <SelectField
          aria-label="Connection"
          disabled={!choices.length}
          style={{ maxWidth: "45vw" }}
          value={conn}
          onChange={(e) => {
            if (e.target.value)
              location.assign(
                "/coworker?conn=" + encodeURIComponent(e.target.value),
              );
          }}
        >
          {!conn && <option value="">{choices.length ? "Select connection" : notice === "Opening Coworker…" ? "Loading…" : "No connection"}</option>}
          {choices.map((c) => (
            <option value={c.id} key={c.id}>
              {c.name}
            </option>
          ))}
        </SelectField>
        <div style={{ flex: 1 }} />
        {conn && (
          <Button
            size="sm"
            variant="ghost"
            aria-expanded={rail}
            onClick={() => show(!rail)}
          >
            Conversations
          </Button>
        )}
        {conn && !rail && (
          <Button size="sm" variant="outline" onClick={() => change()}>
            New conversation
          </Button>
        )}
        <AuthControl />
      </header>
      {conn ? (
        <div
          style={{
            flex: 1,
            minHeight: 0,
            display: "flex",
            position: "relative",
          }}
        >
          {rail && (
            <ThreadsRail
              key={conn}
              connectionId={conn}
              activeSessionId={active}
              onSelect={change}
              onNew={() => change()}
            />
          )}
          <section
            style={{
              flex: 1,
              minWidth: 0,
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
            }}
          >
            <ChatPanel
              key={thread.key}
              connectionId={conn}
              beside
              coworkerSubmit
              initialMode="ask"
              restoreSessionId={thread.id}
              onSession={select}
              onNew={() => change()}
            />
          </section>
        </div>
      ) : (
        <p role="status" style={{ padding: 24 }}>
          {notice}{" "}
          {notice.startsWith("Add a connection") && (
            <a href="/?tab=home">Open workspace</a>
          )}
        </p>
      )}
    </main>
  );
}

"use client";

import { use, useEffect, useState } from "react";
import { ChatPanel } from "@/components/ChatPanel";
import { shellOrigin } from "@/components/discover/host";
import { KnowledgeReply } from "@/components/discover/KnowledgeReply";
import { Button } from "@/components/ui/button";
import { knowledgeIntent } from "@/lib/knowledgeIntent";
import {
  installWorkspaceHeader,
  setActiveWorkspace,
  workspaceHolding,
} from "@/lib/workspace";
import { getConnections, getWorkspaces } from "@/lib/api";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";

if (typeof window !== "undefined") {
  installAuthFetch(getApiBase());
  installWorkspaceHeader();
}

export default function CoworkerChat({
  searchParams,
}: {
  searchParams: Promise<Record<string, string>>;
}) {
  const params = use(searchParams);
  const privateLookup = params.private === "1";
  const [picked, pick] = useState("");
  const [choices, setChoices] = useState<{ id: string; name: string }[]>([]);
  const [workspace, setWorkspace] = useState("");
  const conn = params.conn || picked,
    shell = shellOrigin(params.shell);
  const [question, setQuestion] = useState("");
  const [status, setStatus] = useState("Opening conversation…");
  useEffect(() => {
    if (
      (!conn && !privateLookup) ||
      !shell ||
      window.parent === window ||
      !document.referrer ||
      new URL(document.referrer).origin !== shell ||
      !/^(3090|3091|31[0-9]{2})$/.test(new URL(shell).port)
    ) {
      setStatus("Open a new conversation in Coworker.");
      return;
    }
    let live = true;
    if (!conn) {
      setStatus("Choose a connection for your private search.");
      getConnections().then(rows => {
        if (live) setChoices(rows);
      }).catch(() => { if (live) setStatus("Couldn’t read your connections."); });
      return () => { live = false; };
    }
    function receive(e: MessageEvent) {
      if (
        !live ||
        e.origin !== shell ||
        e.source !== window.parent ||
        e.data?.connection !== params.conn ||
        e.data.type !== "pramanyx:team-goal" ||
        typeof e.data.goal !== "string" ||
        !e.data.goal.trim()
      )
        return;
      window.removeEventListener("message", receive);
      setQuestion(e.data.goal);
    }
    getWorkspaces()
      .then((ws) => {
        if (!live) return;
        const id = workspaceHolding(
          ws,
          conn,
          localStorage.getItem("pramanyx_last_workspace") || "",
        );
        if (!id) throw new Error();
        setActiveWorkspace(id);
        setWorkspace(id);
        window.addEventListener("message", receive);
        window.parent.postMessage(
          { type: "pramanyx:team-ready", connection: params.conn },
          shell,
        );
        setStatus("Submit your question from Coworker.");
      })
      .catch(() => {
        if (live) setStatus("Choose an accessible workspace in Coworker.");
      });
    return () => {
      live = false;
      window.removeEventListener("message", receive);
      setActiveWorkspace(null);
    };
  }, [conn, shell, privateLookup, params.conn]);
  const query = knowledgeIntent(question);
  return (
    <main
      style={{
        height: "var(--route-height, 100dvh)",
        display: "flex",
        flexDirection: "column",
        background: "var(--bg-0)",
      }}
    >
      {question && (privateLookup || query !== null) ? (
        <div style={{ padding: 20, overflow: "auto" }}>
          <KnowledgeReply request={{ id: "coworker", session: "", connection: conn, workspace, canvas: "",
            agent: "", query: query ?? "" }} dismiss={() => { setQuestion(""); setStatus("Private results dismissed."); }} />
        </div>
      ) : question ? (
        <ChatPanel
          key={conn}
          connectionId={conn}
          beside
          coworkerSubmit
          initialMode="ask"
          initialQuestion={question}
        />
      ) : (
        <div style={{ padding: 20, overflow: "auto" }}>
          <p role="status">{status}</p>
          {!conn && choices.map(c => (
            <Button key={c.id} size="sm" variant="outline" style={{ margin: 4 }} onClick={() => pick(c.id)}>{c.name}</Button>
          ))}
        </div>
      )}
    </main>
  );
}

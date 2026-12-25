"use client";

/**
 * `/documents/<id>?name=<title>`: an uploaded document as the platform reads it — the text every answer, agent and canvas
 * sees — as a page of its own. Opened beside an answer the document gave (the answer's Sources, R7b 2026-12-09), the way
 * `/definitions/<word>` is opened beside an answer that was given a Definition. The Documents page keeps the original file
 * and the tools; this shows only what was read.
 */
import { use, useEffect, useState } from "react";

import { Loading, ReadFailed } from "@/components/ui/states";
import { getDocumentMarkdown } from "@/lib/api";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";

// Opened in a frame or a new tab, where the workbench never installed the authenticated fetch — so the page
// installs it itself, before its first request (the install is idempotent).
if (typeof window !== "undefined") installAuthFetch(getApiBase());

function segment(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

export default function DocumentRoute({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  const id = segment(use(params).id);
  const query = use(searchParams);
  const name = typeof query.name === "string" && query.name ? query.name : id;
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    getDocumentMarkdown(id)
      .then(m => { if (live) { setText(m); setError(null); } })
      .catch(e => { if (live) setError(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [id, attempt]);
  return (
    <main data-testid="document-page" style={{ display: "flex", flexDirection: "column", gap: 10, padding: 16, minHeight: "var(--route-height, 100vh)",
      background: "var(--bg-1)" }}>
      <div className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 600 }}>{name}</div>
      <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>The text every answer, agent and canvas reads from this document.</div>
      {error !== null ? <ReadFailed what="the document" error={error} onRetry={() => setAttempt(a => a + 1)} />
        : text === null ? <Loading what="the document" />
        : (
          <pre className="aug-fs-sm" style={{ margin: 0, color: "var(--t2)", fontFamily: "var(--font-mono)", whiteSpace: "pre-wrap",
            wordBreak: "break-word" }}>
            {text}
          </pre>
        )}
    </main>
  );
}

"use client";

import { useEffect, useState } from "react";
import { MUTED } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { getApiBase } from "@/lib/config";
import { useSearchVisibility } from "@/lib/searchVisibility";
import { KINDS, KIND_WORDS, type DiscoverItem } from "@/lib/discover";
import { formatCount, formatTimestamp } from "@/lib/format";
import type { Lookup } from "@/lib/useKnowledgeLookup";

type Source = NonNullable<DiscoverItem["citation"]> & { matched: string[] };
type Reply = {
  private: true; connection_id: string; connection: string; canvas_id: string; canvas: string;
  sources: Source[]; total: number; withheld: boolean; said: string[];
};

type ReplyProps = { request: Lookup; dismiss: () => void };

export function KnowledgeReply({ request, dismiss }: ReplyProps) {
  const access = useSearchVisibility();
  if (!access.chat || !access.can("discover") || access.blocked(request.query)
      || (request.canvas && !access.can("canvases")) || (request.agent && !access.can("agentic-ops"))) {
    return <Button size="xs" variant="ghost" onClick={dismiss}>Dismiss unavailable search</Button>;
  }
  return <SearchReply key={JSON.stringify([access.key, request])} request={request} dismiss={dismiss} />;
}

function SearchReply({ request, dismiss }: ReplyProps) {
  const access = useSearchVisibility();
  const { query, connection, workspace, canvas, agent } = request;
  const [raw, setReply] = useState<Reply | null>(null);
  const [error, setError] = useState("");
  const [revision, refresh] = useState(0);
  useEffect(() => {
    setReply(null);
    setError("");
    if (!query || query.length > 200) {
      setError("Type a topic of up to 200 characters after “Find knowledge about”.");
      return;
    }
    if (!workspace || !connection) {
      setError("Choose a workspace and connection, then ask again.");
      return;
    }
    const controller = new AbortController();
    const params = new URLSearchParams({ q: query, connection_id: connection, workspace_id: workspace,
      private_lookup: "true", canvas_id: canvas, agent_id: agent });
    const recheck = () => refresh(n => n + 1);
    window.addEventListener("focus", recheck);
    fetch(getApiBase() + "/discover/search?" + params, { cache: "no-store", signal: controller.signal })
      .then(async res => {
        if (!res.ok) throw new Error();
        const data: Reply = await res.json();
        if (data.private !== true || data.connection_id !== connection || data.canvas_id !== canvas) throw new Error();
        if (!controller.signal.aborted) setReply(data);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError("Couldn’t search this scope. Check your access or try again.");
      });
    return () => { controller.abort(); window.removeEventListener("focus", recheck); };
  }, [query, connection, workspace, canvas, agent, revision]);
  const sources = raw?.sources.filter(s => access.source(s) && !access.blocked(s.title)) ?? [];
  const full = KINDS.every(access.kind) && sources.length === raw?.sources.length;
  const reply = raw && { ...raw, sources, total: full ? raw.total : sources.length, said: full ? raw.said : [] };
  return (
    <section aria-label="Private knowledge search" data-testid="knowledge-reply"
      style={{ display: "grid", gap: 12, minWidth: 0, overflowWrap: "anywhere" }}>
      <strong>Find knowledge about {query}</strong>
      <div className="aug-fs-sm" style={MUTED}>Only you can see these results. They stay out of chat history and model context.</div>
      <div role="status" className="aug-fs-sm">
        {error || (reply ? [reply.connection, reply.canvas, reply.total
          ? `Showing ${formatCount(reply.sources.length)} of ${formatCount(reply.total)} matches`
          : "No matches in the sources you can access"].filter(Boolean).join(" · ") : "Checking access and searching…")}
      </div>
      {reply?.sources.map((s, index) => (
        <div key={s.kind + ":" + s.id} style={{ borderTop: "1px solid var(--divide)", paddingTop: 10 }}>
          <a href={s.href} target="_blank" rel="noopener noreferrer" style={{ color: "var(--blue4)" }}>
            [{formatCount(index + 1)}] {s.title}
          </a>
          <div className="aug-fs-xs" style={MUTED}>
            {[KIND_WORDS[s.kind][0], !s.connection_id && "Shared across connections",
              s.chunk_index != null && `Passage ${formatCount(s.chunk_index + 1)}`,
              s.updated_at && formatTimestamp(s.updated_at)].filter(Boolean).join(" · ")}
          </div>
          {s.excerpt ? <p className="aug-fs-sm" style={{ margin: "6px 0 0" }}>“{s.excerpt}”</p>
            : <span className="aug-fs-sm" style={MUTED}>Matched {s.matched.join(" · ")}</span>}
        </div>
      ))}
      {reply?.withheld && <div className="aug-fs-xs" style={MUTED}>Some sources were withheld by access rules.</div>}
      {reply?.said.length ? <div className="aug-fs-xs" style={MUTED}>{reply.said.join(" · ")}</div> : null}
      <div style={{ display: "flex", gap: 8 }}>
        <Button size="xs" variant="outline" onClick={() => refresh(n => n + 1)}>Check again</Button>
        <Button size="xs" variant="ghost" onClick={dismiss}>Dismiss</Button>
      </div>
    </section>
  );
}

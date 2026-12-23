"use client";
/**
 * CI-6a — the threads rail: this connection's recent conversations, resumable.
 *
 * The chat already had multi-turn sessions (CI-1 filed every turn under a
 * session_id, and `?chat=` restores one); what it lacked was a way to SEE them —
 * a conversation that vanished when the tab closed read as a chat with no memory,
 * whatever the store held. The rail is the visible half of the memory that
 * already exists: pick a thread, the panel restores it; "New" starts a fresh one.
 *
 * Selection goes through the SAME remount mechanism page.tsx already uses for
 * history restore (setSelectedChatSessionId + chatKey bump) — the rail navigates,
 * it does not own chat state.
 *
 * CA-5 — the rail becomes a place you can KEEP things, not just a log you can read:
 * rename (a thread's derived title is the first thing the user typed, which is the
 * vaguest thing they will say in that conversation), delete (a real delete, footprint
 * and all — see the route), and filter, which only appears once there are enough
 * threads that scanning them stops being instant.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getApiBase } from "@/lib/config";
import { relTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { inTheCoworker } from "@/lib/askPanel";

export interface ChatSessionSummary {
  session_id: string;
  title: string;
  /** True when the title is the user's own, not the opening question (CA-5). */
  renamed?: boolean;
  turns: number;
  last_at: string;
  /** Group conversations (2026-11-17): who began it and the people they added. */
  owner?: string;
  members?: string[];
  shared?: boolean;
  /** A turn of it is under way right now — one whose first turn is not filed yet is listed by this alone. */
  running?: boolean;
}

/** Threads past this count get a filter box — below it, the eye is faster. */
const FILTER_THRESHOLD = 6;

export function ThreadsRail({
  connectionId,
  activeSessionId,
  onSelect,
  onNew,
  page = false,
  coworker = false,
  connections,
  onConnectionChange,
}: {
  connections?: { id: string; name: string }[];
  onConnectionChange?: (id: string) => void;
  connectionId: string;
  activeSessionId: string | null;
  onSelect: (sessionId: string) => void;
  onNew: () => void;
  /** The rail's Conversations page (audit R9): the same list across the page's width, its running ones said
   *  ("Answering now"), and an empty list says so rather than drawing nothing. */
  page?: boolean;
  coworker?: boolean;
}) {
  const [threads, setThreads] = useState<ChatSessionSummary[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [sharedOnly, setSharedOnly] = useState(false);
  const [query, setQuery] = useState("");
  const [renaming, setRenaming] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const renameRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(() => {
    fetch(`${getApiBase()}/chat-sessions?conn_id=${encodeURIComponent(connectionId)}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((rows: ChatSessionSummary[]) => setThreads(Array.isArray(rows) ? rows : []))
      .catch(() => setThreads([]))
      .finally(() => setLoaded(true));
  }, [connectionId]);

  useEffect(() => { load(); }, [load]);

  // Focus the rename box as it opens — a rename that needs a second click to type in
  // is a rename nobody uses.
  useEffect(() => { if (renaming) renameRef.current?.select(); }, [renaming]);

  const commitRename = useCallback((sessionId: string) => {
    const title = draft.trim();
    setRenaming(null);
    // Optimistic: the rail is a navigation surface, and waiting on a round-trip to
    // see your own typing is the lag this wave exists to remove. A failed write is
    // corrected by the reload that follows it.
    setThreads((prev) => prev.map((t) =>
      t.session_id === sessionId
        ? { ...t, title: title || t.title, renamed: !!title }
        : t));
    fetch(`${getApiBase()}/chat-sessions/${encodeURIComponent(sessionId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    }).catch(() => { /* best-effort */ }).finally(load);
  }, [draft, load]);

  const remove = useCallback((sessionId: string) => {
    setConfirmDelete(null);
    setThreads((prev) => prev.filter((t) => t.session_id !== sessionId));
    fetch(`${getApiBase()}/chat-sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" })
      .catch(() => { /* best-effort */ })
      .finally(() => {
        load();
        // The open conversation just stopped existing — showing its turns would be
        // showing a thread the store no longer has. Start a fresh one instead.
        if (sessionId === activeSessionId) onNew();
      });
  }, [activeSessionId, load, onNew]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return threads.filter(t => (!sharedOnly || t.shared) && t.title.toLowerCase().includes(q));
  }, [threads, query, sharedOnly]);

  // An empty store renders nothing rather than an empty shell: the rail earns its
  // pixels only once there is a second conversation worth returning to.
  if (loaded && threads.length === 0 && !page) return null;

  return (
    <div
      data-testid={page ? "conversations-page" : undefined}
      style={page
        ? { flex: 1, minWidth: 0, display: "flex", flexDirection: "column", overflow: "hidden", padding: "8px 14px" }
        : {
          width: coworker ? "100%" : 208, flex: coworker ? 1 : undefined, minHeight: 0, flexShrink: 0, display: "flex", flexDirection: "column",
          borderRight: coworker ? undefined : "1px solid var(--divide)", background: coworker ? "transparent" : "var(--bg-1)",
          overflow: "hidden",
        }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between",
                    padding: "10px 10px 6px", gap: 8, flexWrap: "wrap" }}>
        {page && connections?.length && onConnectionChange ? (
          <SelectField aria-label="Conversation connection" variant="soft" value={connectionId}
            style={{ maxWidth: "100%" }} onChange={e => onConnectionChange(e.target.value)}>
            {connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </SelectField>
        ) : <span className="aug-label">{page ? "This connection" : "Conversations"}</span>}
        {page && threads.some(t => t.running) && <span className="aug-label">
          {threads.filter(t => t.running).length} answering now
        </span>}
        {coworker && <Button variant="ghost" size="xs" aria-pressed={sharedOnly}
          onClick={() => setSharedOnly(v => !v)}>{sharedOnly ? "Show all" : "With others"}</Button>}
        {!coworker && <Button variant={page ? "outline" : "ghost"} size="xs" onClick={onNew}>{page ? "New conversation" : "New"}</Button>}
      </div>
      {page && loaded && threads.length === 0 && (
        <p className="aug-fs-sm" style={{ color: "var(--t3)", padding: "0 10px" }}>No conversations here yet.</p>
      )}

      {(coworker || threads.length > FILTER_THRESHOLD) && (
        <div style={{ padding: "0 8px 6px" }}>
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter conversations"
            aria-label="Filter conversations"
          />
        </div>
      )}

      <div style={{ flex: 1, overflowY: "auto", padding: "0 6px 8px" }}>
        {shown.length === 0 && (sharedOnly || query.trim() !== "") && (
          <div className="aug-fs-xs" style={{ color: "var(--t3)", padding: "6px 8px" }}>
            {query.trim() ? `No conversation matches “${query.trim()}”.` : "No shared conversations."}
          </div>
        )}
        {shown.map((t) => {
          const active = t.session_id === activeSessionId;
          const isRenaming = renaming === t.session_id;
          const isConfirming = confirmDelete === t.session_id;

          if (isRenaming) {
            return (
              <div key={t.session_id} style={{ padding: "2px 2px 6px" }}>
                <Input
                  ref={renameRef}
                  value={draft}
                  autoFocus
                  aria-label="Conversation name"
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") commitRename(t.session_id);
                    if (e.key === "Escape") setRenaming(null);
                  }}
                  onBlur={() => commitRename(t.session_id)}
                />
                <div className="aug-fs-xs" style={{ color: "var(--t3)", marginTop: 3, paddingLeft: 2 }}>
                  Enter to save · empty restores the first question
                </div>
              </div>
            );
          }

          return (
            <div
              key={t.session_id}
              className="group"
              style={{
                position: "relative", borderRadius: "var(--r2)", marginBottom: 2,
                background: active ? "var(--bg-3)" : undefined,
              }}
            >
              <Button
                variant="plain"
                onClick={() => onSelect(t.session_id)}
                className="block h-auto w-full whitespace-normal px-2 py-1.5 text-left font-normal hover:bg-transparent dark:hover:bg-transparent"
              >
                <span
                  className="aug-fs-xs block"
                  style={{
                    color: active ? "var(--t1)" : "var(--t2)",
                    // Room for the two hover actions so a long title never slides under them.
                    paddingRight: 34,
                    overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
                  }}
                  title={t.title}
                >
                  {t.title}
                </span>
                <span className="aug-fs-xs block" style={{ color: "var(--t3)", marginTop: 2 }}>
                  {t.running
                    ? <span data-testid="thread-running" style={{ color: "var(--blue4)" }}>Answering now</span>
                    : <>{t.turns} {t.turns === 1 ? "turn" : "turns"} · {relTime(t.last_at)} ago</>}
                  {t.shared && (
                    <span data-testid="thread-shared" title={[t.owner, ...(t.members ?? [])].filter(Boolean).join(", ")}>
                      {" · "}with {(t.members ?? []).length + 1} people
                    </span>
                  )}
                  {/* one record for both places (2026-11-20): a conversation held in the coworker app says so */}
                  {inTheCoworker(t.session_id) && <span data-testid="thread-coworker">{" · "}in the coworker</span>}
                </span>
              </Button>

              {/* Hover actions — invisible until the row is hovered or focused within,
                  so the rail stays a list of conversations rather than a toolbar. */}
              {!isConfirming && (
                <div
                  className="opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity"
                  style={{ position: "absolute", top: 4, right: 4, display: "flex", gap: 1 }}
                >
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    title="Rename this conversation"
                    aria-label="Rename this conversation"
                    onClick={() => { setDraft(t.renamed ? t.title : ""); setRenaming(t.session_id); }}
                  >
                    <Icon name="edit" size={13} />
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    title="Delete this conversation"
                    aria-label="Delete this conversation"
                    onClick={() => setConfirmDelete(t.session_id)}
                  >
                    <span style={{ color: "var(--t3)", display: "inline-flex" }}><Icon name="trash" size={12} /></span>
                  </Button>
                </div>
              )}

              {/* Confirm in place. A thread delete takes its turns, their evidence and
                  their index entries with it — worth one deliberate second click, not
                  worth a modal that steals the whole screen. */}
              {isConfirming && (
                <div
                  style={{
                    position: "absolute", inset: 0, display: "flex", alignItems: "center",
                    justifyContent: "flex-end", gap: 4, padding: "0 6px",
                    background: "var(--bg-2)", borderRadius: "var(--r2)",
                  }}
                >
                  <span className="aug-fs-xs" style={{ color: "var(--t3)", marginRight: "auto" }}>
                    Delete?
                  </span>
                  <Button variant="ghost" size="xs" onClick={() => setConfirmDelete(null)}>
                    Cancel
                  </Button>
                  <Button
                    variant="ghost"
                    size="xs"
                    onClick={() => remove(t.session_id)}
                    style={{ color: "var(--red4)" }}
                  >
                    Delete
                  </Button>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

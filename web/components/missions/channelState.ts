import { createContext, useCallback, useEffect, useState } from "react";
import type { Load } from "@/components/record/kit";
import { useExperience } from "@/lib/profiles";
import { channelChanges, RecordError } from "@/lib/record";
import { getActiveWorkspace } from "@/lib/workspace";

// Owned by the mounted Collab directory. No draft content enters browser storage.
export type CollabDraft = {
  text: string; replyId?: string; humanOnly?: boolean; conversation: string; handoff: boolean;
  upload?: { name: string; data: string };
};
export const CollabDrafts = createContext<Map<string, CollabDraft> | null>(null);

// A rejected refresh must keep the previous response hidden until a fresh read succeeds.
// Only the missing-workspace response is retried once, never a permission denial or write.
export function useChannelRead<T>(read: (id: string, workspace: string, signal: AbortSignal) => Promise<T>, id: string): Load<T> {
  const { workspace } = useExperience();
  const [state, set] = useState<Omit<Load<T>, "reload">>({ data: null, loading: true, error: "" });
  const [tick, advance] = useState(0);
  const reload = useCallback(() => advance(n => n + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const current = () => !signal.aborted && getActiveWorkspace() === workspace;
    set(prev => ({ ...prev, loading: true }));
    let timer: number | undefined;
    let delay = 1200;
    async function fetchChannel(retry: boolean) {
      if (!current()) return;
      try {
        const data = await read(id, workspace, signal);
        if (current()) set({ data, error: "", loading: false });
      } catch (err) {
        if (!current()) return;
        const missing = err instanceof RecordError && err.status === 403 &&
          err.message === "Select an available workspace to use benchmarks.";
        if (missing && retry) return void fetchChannel(false);
        const error = missing ? "Select an available workspace and try again" :
          err instanceof RecordError ? err.message.replace(/\.+$/, "") : "Check your connection and try again";
        set(prev => ({ ...prev, loading: false, error }));
        // Only retry unavailable transports. Never replay sends or poll an access denial.
        if (err instanceof TypeError || (err instanceof RecordError && [502,503,504].includes(err.status))) {
          timer = window.setTimeout(() => {
            if (current()) void fetchChannel(false);
          }, delay);
          delay = Math.min(30000, delay * 2);
        }
      }
    }
    // Run after the shell's effects have rebound the workspace on a remount.
    queueMicrotask(() => void fetchChannel(true));
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [read, id, workspace, tick]);
  return { ...state, reload };
}

// Keep just an incoming post position, never text, links, names or an audience token.
// The server derives reader from org, workspace, mission, policy, participants and actor.
const prefix = "pramanyx.channel.read.";
const key = (reader: string, channel: string) => prefix + reader + "." + channel;

export function unread(reader: string, id: string, incoming: string, through = "") {
  return !!incoming && incoming > readPosition(reader,id,through);
}

export function readPosition(reader:string,id:string,through="") {
  try {
    const local=localStorage.getItem(key(reader,id)) || "";
    return local>through ? local : through;
  } catch { return through; }
}

export function useReadPositions() {
  const [, update] = useState(0);
  useEffect(() => {
    const changed = (e: StorageEvent) => {
      if (!e.key || e.key.startsWith(prefix)) update(i => i + 1);
    };
    window.addEventListener("storage", changed);
    return () => window.removeEventListener("storage", changed);
  }, []);
  return useCallback((reader: string, id: string, incoming: string) => {
    if (!unread(reader, id, incoming)) return true;
    try {
      localStorage.setItem(key(reader, id), incoming);
      update(i => i + 1);
      return true;
    } catch { return false; }
  }, []);
}

export function useChannelRefresh(reload: () => void, paused: boolean, delay: number) {
  useEffect(() => {
    if (paused) return;
    const refresh = () => { if (!document.hidden) reload(); };
    const timer = window.setInterval(refresh, delay);
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("online", refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
      window.removeEventListener("online", refresh);
    };
  }, [reload, paused, delay]);
}

// A relay signal can only request a fresh, authorized read. Keep the periodic
// reconciliation running even while connected (missed events, access changes).
export function useLiveChannel(id: string, team: boolean, privateConn: string | undefined,
  cursor: string | null | undefined, paused: boolean, reload: () => void) {
  const { workspace } = useExperience();
  useEffect(() => {
    if (!cursor || !workspace || paused) return;
    const controller = new AbortController();
    const { signal } = controller;
    const current = () => !signal.aborted && getActiveWorkspace() === workspace;
    async function watch(version: string) {
      while (current() && !document.hidden) {
        try {
          const update = await channelChanges(id, team, privateConn, version, workspace, signal);
          if (update.offline) return;
          if (update.changed) {
            if (current()) reload();
            return;
          }
        } catch (e) {
          if (current() && e instanceof RecordError && [401, 403, 404, 409].includes(e.status)) reload();
          return;
        }
      }
    }
    void watch(cursor);
    return () => controller.abort();
  }, [id, team, privateConn, cursor, paused, reload, workspace]);
}

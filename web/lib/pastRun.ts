/**
 * A past run opened where every answer is read: in the one conversation (2026-11-30). A run asked in a conversation opens
 * as that conversation; one asked outside any (an automation, an agent's door, an eval) opens as a conversation of that
 * one turn, which a follow-up continues — its history is the messages on screen. Before, a past deep run opened in a
 * panel of its own: its own header with the connection's id, its own tabs, and an old composer with a depth picker.
 */
import { fastApiError } from "@/lib/api";
import type { PramanyxUIMessage } from "@/lib/chatTurn";
import { getApiBase } from "@/lib/config";

export interface PastRun { session: string; messages: PramanyxUIMessage[] }

export async function readPastRun(runId: string): Promise<PastRun> {
  const res = await fetch(`${getApiBase()}/investigations/${encodeURIComponent(runId)}/messages`);
  if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), `Opening the run failed (${res.status})`));
  const got = (await res.json()) as { session_id?: string; messages?: PramanyxUIMessage[] };
  return { session: String(got.session_id || ""), messages: Array.isArray(got.messages) ? got.messages : [] };
}

/** The past run on screen, named in the address as `?run=` — or no run named (`null`). A run asked outside any
 *  conversation opens as a conversation of its one turn that no store holds, so the `?chat=` a conversation writes would
 *  name nothing a reload can read (the 2026-12-10 audit: a failed deep run opened from Agent runs reloaded as an empty
 *  conversation). `replaceState`: opening it was the navigation; this only lets a reload find it again. */
export function runInAddress(runId: string | null): void {
  if (typeof window === "undefined") return;
  const params = new URLSearchParams(window.location.search);
  if ((params.get("run") ?? null) === runId && (!runId || !params.has("chat"))) return;
  if (runId) {
    params.set("run", runId);
    params.delete("chat");                       // the run is what is open: no conversation of it is stored
  } else {
    params.delete("run");
  }
  const qs = params.toString();
  window.history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}`);
}

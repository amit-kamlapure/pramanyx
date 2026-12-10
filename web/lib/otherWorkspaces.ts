/**
 * What workspace scoping hides, said (audit R11, 2026-12-10). A workspace lists only its own connections, and every
 * list keyed by connection follows it — so an eval suite on another workspace's connection read "a connection no longer
 * listed", and the agent wizard's picker silently left two connections out. These name where the rest are, from the
 * workspaces the person may open (`GET /workspaces`), and never a connection's data.
 */
import type { Workspace } from "@/lib/api";

type Ws = Pick<Workspace, "id" | "name" | "connection_ids" | "accessible_connection_ids">;

const holds = (w: Ws, connId: string) => (w.accessible_connection_ids ?? w.connection_ids).includes(connId);

/** The other workspace that holds a connection this one does not, by its name — or null when none does (it is gone). */
export function workspaceOf(connId: string, current: string, workspaces: Ws[]): string | null {
  return workspaces.find(w => w.id !== current && holds(w, connId))?.name ?? null;
}

/** The connections other workspaces hold that this one does not: how many, and which workspaces hold them. */
export function connectionsElsewhere(current: string, workspaces: Ws[]): { count: number; workspaces: string[] } {
  const here = workspaces.find(w => w.id === current);
  if (!here) return { count: 0, workspaces: [] };
  const seen = new Set<string>();
  const names = new Set<string>();
  for (const w of workspaces) {
    if (w.id === current) continue;
    for (const id of w.accessible_connection_ids ?? w.connection_ids) {
      if (holds(here, id) || seen.has(id)) continue;
      seen.add(id);
      names.add(w.name);
    }
  }
  return { count: seen.size, workspaces: [...names] };
}

/** "2 more connections are in other workspaces (Luxeperience GmbH) — switch workspace to use them." or "". */
export function connectionsElsewhereSaid(current: string, workspaces: Ws[]): string {
  const { count, workspaces: where } = connectionsElsewhere(current, workspaces);
  if (!count) return "";
  return `${count} more connection${count === 1 ? " is" : "s are"} in other workspaces (${where.join(", ")}) — `
    + `switch workspace to use ${count === 1 ? "it" : "them"}.`;
}

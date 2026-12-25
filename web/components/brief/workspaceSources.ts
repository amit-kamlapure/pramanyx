import { focusRank } from "./focus";
import { getDatasets, type BriefingEdition as Edition } from "@/lib/api";

export type BriefingConnection = { id: string; name: string };
export type BriefingSource = { connectionId: string; name: string; schema: string };
export type WorkspaceSources = { sources: BriefingSource[]; unavailable: string[] };

/** Use Catalog's Analysis switches, never a saved picker value, inferred layer
 * or connection default. A failed listing must not become an unscoped read. */
export async function workspaceSources(connections: BriefingConnection[]): Promise<WorkspaceSources> {
  const unique = [...new Map(connections.map(c => [c.id, c])).values()];
  const results = await Promise.allSettled(unique.map(async connection => {
    const catalog = await getDatasets(connection.id);
    if (catalog.connection_id !== connection.id) throw new Error("Catalog returned a different connection");
    return catalog.schemas
      .filter(s => s.name && !s.off && (!s.tables.length || s.tables.some(t => !t.off)))
      .map(s => ({ connectionId: connection.id, name: connection.name, schema: s.name }));
  }));
  const sources: BriefingSource[] = [];
  const unavailable: string[] = [];
  results.forEach((result, i) => {
    if (result.status === "fulfilled") sources.push(...result.value);
    else unavailable.push(unique[i].name);
  });
  return { sources, unavailable };
}

// Compare the importance of changes, never the amounts themselves. The lead
// must be a written story. Focus, exceptions and standardised distance break ties.
export function rankContributions<T extends {edition: Edition}>(items: T[], focus: string[]) {
  const issue = items[0]?.edition.workspace_issue;
  if (issue && issue.size === items.length && items.every(i => i.edition.workspace_issue?.id === issue.id)) {
    return [...items].sort((a,b) => a.edition.workspace_issue!.rank - b.edition.workspace_issue!.rank);
  }
  const rank = focusRank(focus);
  function score({ edition: e }: T) {
    const lead = e.blocks?.find(b => b.type === "lead");
    const figures = (e.period.measured ?? []).filter(f => f.current != null);
    const relevant = Math.min(rank(lead?.title, lead?.text), ...figures.map(f => rank(f.metric, f.label)));
    const movement = Math.max(0, ...figures.map(f => f.outside ? Math.abs(f.z ?? 0) + 1 : 0));
    return [lead ? 0 : e.built ? 1 : 2, relevant, -movement];
  }
  return items.map(item => ({ item, score: score(item) }))
    .sort((a,b) => a.score[0]-b.score[0] || a.score[1]-b.score[1] || a.score[2]-b.score[2])
    .map(x => x.item);
}

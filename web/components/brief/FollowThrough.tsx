import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { requestTab } from "@/lib/navigate";
import { listDecisions, type Decision } from "@/lib/record";
import { utcDayWords } from "@/lib/format";
import { focusRank } from "./focus";

export function priorities(rows: Decision[], actor: string, team: string, watch: string[], today: string, reports: string[] = []) {
  const rank = focusRank(watch);
  const person = (s: string) => s?.replace(/^user:/, "").toLowerCase();
  return rows.flatMap(d => {
    if (d.superseded_by || d.reopened_by || d.source?.kind === "approval") return [];
    const mine = !!actor && [d.owner, ...(d.approvers ?? [])].some(s => person(s) === person(actor));
    const report = reports.some(email => person(email) === person(d.owner));
    const owned = !!team && d.owner?.replace(/^group:/, "").toLowerCase() === team.toLowerCase();
    const related = rank(d.question, d.objective, d.chosen) < watch.length;
    if (!mine && !owned && !related && !report) return [];
    const closed = !!d.outcome || !!d.outcome_verdict;
    const due = !closed && !!d.review_on && d.review_on.slice(0, 10) <= today;
    const reason = mine ? "Assigned to you" : report ? "Your direct report" : owned ? team : "Watched metric";
    return [{ d, due, closed, reason, score: Number(due)*8 + Number(!closed)*4 + Number(mine)*2 + Number(owned) }];
  }).sort((a,b) => b.score - a.score || (a.closed ? b.d.decided_at.localeCompare(a.d.decided_at)
    : (a.d.review_on || "z").localeCompare(b.d.review_on || "z")));
}

export function FollowThrough({ connection, actor, team, watch, revision, reports }: {
  connection: string; actor: string; team: string; watch: string[]; revision: unknown; reports?: string[];
}) {
  const [rows, setRows] = useState<Decision[]>([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    const load = () => listDecisions({ connection_id: connection, limit: 100 }).then(items => {
      if (active) { setRows(items.filter(d => d.connection_id === connection)); setFailed(false); }
    }).catch(() => { if (active) setFailed(true); });
    void load();
    const refresh = () => { if (!document.hidden) void load(); };
    document.addEventListener("visibilitychange", refresh);
    return () => { active = false; document.removeEventListener("visibilitychange", refresh); };
  }, [connection, revision]);
  if (failed) return <p role="status">Couldn’t check the Decision log for follow-ups.</p>;
  const now = new Date();
  const today = new Date(now.getTime() - now.getTimezoneOffset()*60000).toISOString().slice(0,10);
  const list = priorities(rows, actor, team, watch, today, reports);
  if (!list.length) return null;
  return <section aria-label="Follow through" style={{borderTop:"1px solid var(--divide)", paddingBlock:12}}>
    <h2 className="aug-label">Follow through · live</h2>
    {list.slice(0,4).map(({ d, due, closed, reason }) => <div key={d.id} style={{marginBlock:8}}>
      <Button size="xs" variant="link" onClick={() => requestTab("record", { layer:"decisions", id:d.id })}>{d.question}</Button>
      <div className="aug-fs-sm" style={{color: due ? "var(--amb4)" : "var(--t2)"}}>
        {reason} · {closed ? (d.outcome_verdict || "Outcome recorded").replaceAll("_"," ")
          : due ? "Review due" : "Open"}{d.review_on && !closed && " · " + utcDayWords(d.review_on)}
        {d.chosen && " · " + d.chosen}
      </div>
    </div>)}
    {list.length > 4 && <Button size="xs" variant="ghost" onClick={() => requestTab("record", {layer:"decisions"})}>Open Decision log</Button>}
  </section>;
}

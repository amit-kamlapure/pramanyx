"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { AnswerReview } from "./AnswerReview";
import { analysisScope, type ScopeCommand, type ScopeUpdate } from "@/lib/api";

export function UpdateAnalysis({ run, closed, reviewable, followUp, request = analysisScope }: {
  run: string; closed: boolean; reviewable?: boolean; followUp: (text: string) => void; request?: typeof analysisScope;
}) {
  const [reviewRequested, requestReview] = useState(false);
  const [expanded, expand] = useState(false);
  const [scope, setScope] = useState<ScopeUpdate>();
  const [dimension, select] = useState("");
  const [value, type] = useState("");
  const [error, warn] = useState("");
  const [busy, wait] = useState(false);
  const [version, refresh] = useState(0);
  const retry = useRef<ScopeCommand | undefined>(undefined);
  const chosen = dimension || scope?.dimensions[0] || "";
  const inFlight = scope?.state === "queued" || scope?.state === "checking";
  const text = value.trim();
  const format = /^(?:explain (?:the )?result in |use )?(?:three|3) bullets[.]?$/i.test(text);
  const review = /^(?:send|share|post)\b/i.test(text);
  const workspace = /\bworkspace\b/i.test(text);
  const draft = text.replace(/^exclude\s+(.+?)(?: campaigns?)?(?: from both (?:weeks|periods))?[.]?$/i, "$1");
  const canSubmit = !review && !workspace && /^[\p{L}\p{N}_ .-]{1,80}$/u.test(draft);

  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const fresh = await request(run);
        if (!live) return;
        setScope(old => !old || fresh.revision >= old.revision ? fresh : old);
        if (fresh.state === "queued" || fresh.state === "checking") {
          expand(true);
          timer = setTimeout(read, 1200);
        }
      } catch {
        if (live) warn("Could not confirm the update. Check the status before trying again.");
      }
    }
    if (!busy && (!closed || expanded || inFlight)) void read();
    return () => { live = false; clearTimeout(timer); };
  }, [run, request, version, busy, closed, expanded, inFlight]);

  async function send(action: ScopeCommand["action"]) {
    if (!scope || busy) return;
    wait(true);
    warn("");
    const last = retry.current;
    const command: ScopeCommand = action === "withdraw"
      ? { action, command: scope.command!, revision: scope.revision }
      : action === "format" ? (last?.action === "format" ? last : {action, command: crypto.randomUUID(), revision: scope.revision})
      : last && last.value === draft && last.dimension === chosen ? last
      : { action, command: crypto.randomUUID(), revision: scope.revision, value: draft, dimension: chosen };
    retry.current = command;
    try {
      const next = await request(run, command);
      setScope(next);
      retry.current = undefined;
    } catch (e) {
      warn(e instanceof Error ? e.message : "Check the current status.");
    } finally {
      wait(false);
    }
  }

  if (reviewRequested) {
    if (reviewable) return <AnswerReview run={run} corrected={false} onDismiss={() => requestReview(false)}/>;
    return <div role="status" className="aug-fs-sm">
      {closed ? "Sharing requires a verified comparison." : "The sharing preview will open when the comparison is ready."}
      <Button size="xs" variant="ghost" onClick={() => requestReview(false)}>{closed ? "Dismiss" : "Cancel"}</Button>
    </div>;
  }
  if (!expanded && closed) return null;
  if (!expanded && !error && scope?.state === "open") return (
    <Button size="xs" variant="outline" style={{ marginTop: 6 }} onClick={() => expand(true)}>Update this analysis</Button>
  );
  if (!expanded && !error) return null;
  const late = scope?.state === "closed" || scope?.state === "interrupted" || (closed && scope?.state === "open");
  return <section aria-label="Analysis update" className="aug-fs-sm"
    style={{ display: "grid", gap: 9, marginTop: 12, padding: 14, border: "1px solid var(--divide)", borderRadius: 10 }}>
    {scope && <><strong>{scope.metric}</strong>
      {scope.source && <span>{scope.source}</span>}
      <span style={{ color: "var(--t2)" }}>{scope.periods.slice(2).join(" – ")} vs {scope.periods.slice(0, 2).join(" – ")}</span></>}
    {late ? <>
      <span role="status">This analysis has stopped accepting changes. Your draft was not applied.</span>
      {draft && closed && !review && !workspace && <Button size="xs" variant="outline" onClick={() => {
        expand(false);
        followUp(format ? text : `Exclude ${draft} from ${chosen} in both periods.`);
      }}>Ask as a follow-up</Button>}
    </> : scope?.state === "open" ? <>
      <span>Exclude one value from both periods or ask for three bullets.</span>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <SelectField aria-label="Dimension to filter" disabled={busy} value={chosen} onChange={e => select(e.target.value)}>
          {scope.dimensions.map(d => <option key={d} value={d}>{d.replaceAll("_", " ")}</option>)}
        </SelectField>
        <Input aria-label="Value to exclude" placeholder="Exclude Lifecycle campaigns" disabled={busy} maxLength={80}
          value={value} onChange={e => type(e.target.value)} />
      </div>
      {workspace && <span>Start a new chat in the other workspace. Evidence stays here.</span>}
      {review && !workspace && <span>Choose the destination and review the finished answer before sharing.</span>}
      {draft && !canSubmit && !workspace && !review && <span>Use letters, numbers, spaces, underscores, periods or hyphens.</span>}
      <div style={{ display: "flex", gap: 8 }}>
        {review && !workspace ? <Button size="xs" disabled={busy} onClick={() => {
          expand(false); requestReview(true);
        }}>Review when complete</Button> : <Button size="xs" disabled={!canSubmit || busy} onClick={() => void send(format ? "format" : "exclude")}>{format ? "Use three bullets" : "Update both periods"}</Button>}
        <Button size="xs" variant="ghost" disabled={busy} onClick={() => expand(false)}>Cancel</Button>
      </div>
    </> : scope && <div role="status">
      {scope.state === "queued" ? <>Queued · {scope.action === "format" ? "Three bullets" : "Exclude " + scope.value} <Button size="xs" variant="ghost" disabled={busy}
        onClick={() => void send("withdraw")}>Withdraw</Button></>
        : scope.state === "checking" ? scope.action === "format" ? "Formatting the answer…" : "Recalculating both periods…"
        : scope.state === "withdrawn" ? "Withdrawn. The original analysis will continue."
        : scope.state === "applied" ? scope.action === "format" ? "Formatted as three bullets" : `Applied to both periods · Excluded ${scope.value}`
        : scope.reason}
    </div>}
    {error && <div role="alert">{error} <Button size="xs" variant="ghost" onClick={() => {
      warn(""); refresh(n => n + 1);
    }}>Check status</Button></div>}
  </section>;
}

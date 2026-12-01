"use client";

/**
 * "New custom app" in the Apps area (Arc CA-5): a person describes the app in their own words, the platform's model writes
 * the whole page, and each page it writes is tested in a headless browser before it is kept — told here as it happens.
 * Leaving or pressing Stop stops the spending at the next step. What is kept is a draft that reaches nobody until its page
 * passed and the person publishes it.
 */
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Textarea } from "@/components/ui/textarea";
import { buildCustomApp, type AppBuildFrame, type AppBuilt } from "@/lib/api";

const PLACEHOLDER = "What should the app show, and how should a person use it? Name the figures, the charts and tables, the " +
  "controls (periods, filters), and what a click does — e.g. \"Returns by category and month; clicking a category filters the rest.\"";

/** One line a person reads for each thing the builder did. */
export function frameWords(frame: AppBuildFrame): string {
  switch (frame.type) {
    case "started": return "Started.";
    case "reading": return `Reading ${frame.what}.`;
    case "tried": return frame.ok ? `Tried a ${frame.op}: ${frame.rows ?? 0} rows.` : `Tried a ${frame.op}: refused — ${frame.error ?? ""}`;
    case "refused": return `The page was refused on ${frame.points} point${frame.points === 1 ? "" : "s"}; writing it again.`;
    case "testing": return `Testing page ${frame.round} (${Math.round(frame.bytes / 1024)} KB) in a headless browser.`;
    case "tested": return frame.status === "passed" ? `Page ${frame.round} passed its test and was kept.`
      : `Page ${frame.round} did not pass: ${frame.findings.length} finding${frame.findings.length === 1 ? "" : "s"}; fixing them.`;
    case "failed": return frame.sentences.join(" ");
    default: return "";
  }
}

export function NewCustomApp({ connectionId, schema, onClose, onBuilt }: {
  connectionId: string; schema?: string; onClose: () => void; onBuilt: (appId: string) => void;
}) {
  const [words, setWords] = useState("");
  const [lines, setLines] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<AppBuilt | null>(null);
  const [failed, setFailed] = useState("");
  const leave = useRef<AbortController | null>(null);

  const build = async () => {
    setBusy(true); setLines([]); setOutcome(null); setFailed("");
    leave.current = new AbortController();
    try {
      const built = await buildCustomApp(connectionId, words, {
        schema, signal: leave.current.signal,
        hear: frame => { const said = frameWords(frame); if (said) setLines(l => [...l, said]); },
      });
      setOutcome(built);
      if (built.built && built.app_id && built.test === "passed") onBuilt(built.app_id);
    } catch (e) {
      if (!leave.current?.signal.aborted) setFailed(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div data-testid="new-custom-app" style={{ display: "flex", flexDirection: "column", gap: 12, padding: "16px 24px", maxWidth: "none" }}>
      <div className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 600 }}>New custom app</div>
      <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>
        Describe the app. The model writes the whole page; every figure on it comes from the platform, as each reader may see it,
        and the page is tested in a browser before it is kept. It reaches nobody until it passes and you publish it.
      </div>
      <Textarea data-testid="new-custom-app-words" value={words} onChange={e => setWords(e.target.value)} rows={9}
        placeholder={PLACEHOLDER} disabled={busy} maxLength={6000} />
      <div style={{ display: "flex", gap: 8 }}>
        <Button size="sm" variant="default" data-testid="new-custom-app-build" disabled={busy || words.trim().length < 12} onClick={build}>
          <Icon name="wand" size={14} /> {busy ? "Building…" : "Build the app"}
        </Button>
        {busy ? (
          <Button size="sm" variant="ghost" data-testid="new-custom-app-stop" onClick={() => leave.current?.abort()}>Stop</Button>
        ) : (
          <Button size="sm" variant="ghost" onClick={onClose}>Close</Button>
        )}
      </div>
      {lines.length > 0 && (
        <ol data-testid="new-custom-app-steps" className="aug-fs-sm" style={{ color: "var(--t2)", margin: 0, paddingLeft: 18 }}>
          {lines.map((l, i) => <li key={`${i}-${l.slice(0, 24)}`}>{l}</li>)}
        </ol>
      )}
      {outcome && outcome.test !== "passed" && (
        <div className="aug-fs-sm" data-testid="new-custom-app-outcome" style={{ color: "var(--t1)" }}>
          {outcome.built ? `Kept as a draft that has not passed its test${outcome.findings.length ? ":" : "."}` : (outcome.sentences ?? []).join(" ")}
          {outcome.findings.length > 0 && <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{outcome.findings.map(f => <li key={f}>{f}</li>)}</ul>}
          {outcome.built && outcome.app_id && (
            <div style={{ marginTop: 6 }}><Button size="xs" variant="secondary" onClick={() => onBuilt(outcome.app_id)}>Open the draft</Button></div>
          )}
        </div>
      )}
      {failed && <div className="aug-fs-sm" style={{ color: "var(--t1)" }}>{failed}</div>}
    </div>
  );
}

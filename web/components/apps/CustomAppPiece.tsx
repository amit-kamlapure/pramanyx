"use client";

/**
 * A custom app placed on a canvas as a piece (Arc CA, one canvas — the user, 2026-12-02: "Yes, one canvas"; "I would like a
 * platform to be more like Appsmith when it comes to composability").
 *
 * The app's newest kept page — what its model wrote, with what a person changed of it by hand — runs in its own frame in
 * the room the canvas gives it, moved and sized by the canvas's own handles as any piece is. The canvas's filters reach it:
 * each is followed into every query the page asks, as a dashboard's own pieces follow them, and one it could not be cut by
 * is said here. A canvas another person published reads the app as theirs, as it reads the rest of their dashboard.
 */
import { useCallback, useEffect, useState } from "react";

import { CustomAppFrame, type PageLog } from "@/components/apps/CustomAppView";
import { getDashboard, getSharedDashboard, type CustomApp } from "@/lib/api";

export function CustomAppPiece({ connectionId, appId, label, owner, focus }: {
  connectionId: string; appId: string; label: string;
  /** The person who published the canvas, when it is someone else's: the app is read as theirs. */
  owner?: string | null;
  /** The canvas's filters, as a table and a column each. */
  focus: unknown[];
}) {
  const [app, setApp] = useState<{ id: string; app: CustomApp } | null>(null);
  const [problem, setProblem] = useState<{ id: string; words: string } | null>(null);
  const [unfollowed, setUnfollowed] = useState<string[]>([]);
  const key = `${owner ?? ""}/${appId}`;
  useEffect(() => {
    let live = true;
    const read = owner ? getSharedDashboard(connectionId, owner, appId) : getDashboard(connectionId, appId);
    read.then(d => {
      if (!live) return;
      const kept = (d as { cockpit?: { kind?: string; app?: CustomApp | null } }).cockpit;
      if (kept?.kind === "custom_app" && kept.app?.html) setApp({ id: key, app: kept.app });
      else setProblem({ id: key, words: `“${appId}” is not a custom app.` });
    }, e => { if (live) setProblem({ id: key, words: e instanceof Error ? e.message : String(e) }); });
    return () => { live = false; };
  }, [connectionId, appId, owner, key]);
  // stable, or the frame would start its page's record afresh on every draw
  const hear = useCallback((log: PageLog) => {
    const said = [...new Set(Object.values(log.queries).flatMap(q => q.unfollowed ?? []))];
    setUnfollowed(u => (JSON.stringify(u) === JSON.stringify(said) ? u : said));
  }, []);
  if (problem && problem.id === key) {
    return <div className="aug-fs-sm" data-testid="custom-app-piece-problem" style={{ color: "var(--t2)", padding: 12 }}>
      The app {label} cannot be drawn: {problem.words}
    </div>;
  }
  if (!app || app.id !== key) return <div className="aug-fs-sm" style={{ color: "var(--t3)", padding: 12 }}>Opening {label}…</div>;
  return (
    <div data-testid="custom-app-piece" data-app={appId} style={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
      {unfollowed.length > 0 && (
        <div role="status" className="aug-fs-xs" data-testid="custom-app-piece-unfollowed" style={{ color: "var(--t2)", padding: "4px 8px" }}>
          {unfollowed.join(" ")}
        </div>
      )}
      <div style={{ flex: 1, minHeight: 0 }}>
        <CustomAppFrame connectionId={connectionId} html={app.app.html ?? ""} title={label} focus={focus} fill onLog={hear} />
      </div>
    </div>
  );
}

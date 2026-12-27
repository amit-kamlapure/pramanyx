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
import { accessOf, openPublication, PublicationContext, usePublication, type Publication } from "@/components/dashboards/PublishedVisuals";
import { getDashboard, getSharedDashboard, listSharedDashboards, type CustomApp } from "@/lib/api";

type PieceProps = {
  connectionId: string; appId: string; label: string;
  /** Also set when the publisher previews their own release. */
  owner?: string | null;
  /** The canvas's filters, as a table and a column each. */
  focus: unknown[];
};

export function CustomAppPiece(props: PieceProps) {
  const parent = usePublication();
  const owner = parent?.card.owner ?? props.owner;
  // Drop the frame, sheet state and filter notices before another opening can render.
  const key = JSON.stringify([props.connectionId, owner, props.appId, parent?.card, parent?.scope]);
  return <OpenedPiece key={key} {...props} owner={owner} parent={parent} />;
}

function OpenedPiece({ connectionId, appId, label, owner, focus, parent }: PieceProps & { parent: Publication | null }) {
  const [opened, setOpened] = useState<{ app: CustomApp; publication: Publication | null; parent: Publication | null }>();
  const [problem, setProblem] = useState("");
  const [unfollowed, setUnfollowed] = useState<string[]>([]);
  useEffect(() => {
    let live = true;
    let timer: number | undefined;
    const fail = (words: string) => {
      if (!live) return;
      window.clearInterval(timer);
      setOpened(undefined);
      setProblem(words);
    };
    const open = async () => {
      setProblem("");
      const invalid = `“${appId}” is not a custom app.`;
      if (!parent && owner == null) {
        const { cockpit } = await getDashboard(connectionId, appId);
        if (cockpit.kind !== "custom_app" || !cockpit.app?.html) throw new Error(invalid);
        if (live) setOpened({ app: cockpit.app, publication: null, parent });
        return;
      }
      if (!owner || (parent && parent.card.connection !== connectionId)) throw new Error("The publication could not be verified.");
      const shared = () => getSharedDashboard(connectionId, owner, appId);
      const d = await (parent ? parent.read(shared) : shared());
      if (!live) return;
      const { kind, app, version } = d.cockpit;
      const access = accessOf(d);
      if (!access?.reader || !access.scope || !Number.isInteger(version) || version < 1 ||
          d.connection_id !== connectionId || d.owner !== owner || d.cockpit_id !== appId ||
          (parent && (parent.scope !== access.scope || parent.reader !== access.reader))) {
        throw new Error("The published app or reader changed. Reopen the dashboard.");
      }
      if (kind !== "custom_app" || !app?.html) throw new Error(invalid);
      // The child has its own audience and release. Owners aren't in their own shared list.
      const current = async () => {
        if (!live) return false;
        await parent?.check();
        if (!live) return false;
        const sameReader = (row: object) => accessOf(row)?.scope === access.scope && accessOf(row)?.reader === access.reader;
        if (owner === access.reader || owner === "default") {
          const release = await shared();
          return live && sameReader(release) && release.connection_id === connectionId && release.owner === owner &&
            release.cockpit_id === appId && release.cockpit.version === version;
        }
        const rows = await listSharedDashboards(connectionId);
        return live && rows.some(row => row.owner === owner && row.cockpit_id === appId && row.version === version && sameReader(row));
      };
      const publication = openPublication({ connection: connectionId, owner, dashboard: appId, version }, access, current,
        () => fail("The published app or your access changed. Reopen the dashboard."));
      await publication.check();
      if (!live) return;
      setOpened({ app, publication, parent });
      timer = window.setInterval(() => {
        if (!document.hidden) void publication.check().catch(() => {});
      }, 20000);
    };
    void open().catch(e => fail(e instanceof Error ? e.message : String(e)));
    return () => { live = false; window.clearInterval(timer); };
  }, [connectionId, appId, owner, parent]);
  // stable, or the frame would start its page's record afresh on every draw
  const hear = useCallback((log: PageLog) => {
    const said = [...new Set(Object.values(log.queries).flatMap(q => q.unfollowed ?? []))];
    setUnfollowed(u => (JSON.stringify(u) === JSON.stringify(said) ? u : said));
  }, []);
  if (problem) {
    return <div className="aug-fs-sm" data-testid="custom-app-piece-problem" style={{ color: "var(--t2)", padding: 12 }}>
      The app {label} cannot be drawn: {problem}
    </div>;
  }
  if (!opened || opened.parent !== parent) return <div className="aug-fs-sm" style={{ color: "var(--t3)", padding: 12 }}>Opening {label}…</div>;
  return (
    <div data-testid="custom-app-piece" data-app={appId} style={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
      {unfollowed.length > 0 && (
        <div role="status" className="aug-fs-xs" data-testid="custom-app-piece-unfollowed" style={{ color: "var(--t2)", padding: "4px 8px" }}>
          {unfollowed.join(" ")}
        </div>
      )}
      <div style={{ flex: 1, minHeight: 0 }}>
        <PublicationContext.Provider value={opened.publication}>
          <CustomAppFrame readOnly={!!opened.publication} connectionId={connectionId} html={opened.app.html ?? ""}
            title={label} focus={focus} fill onLog={hear} />
        </PublicationContext.Provider>
      </div>
    </div>
  );
}

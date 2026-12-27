"use client";
/**
 * V6b — the lifecycle React panel, the deferral Wave V carried since #219.
 *
 * One compact surface over the kernel's artifact lifecycle: the revision
 * history (draft/published, when), publish and revert (history is never
 * rewound — a revert is a NEW version), and the freeze pin with its honesty
 * badge — a drifted pin says "this lags", it never wears an ok it hasn't
 * earned, and a refused freeze (409) shows the refusal's reason instead of a
 * lock icon over a guarantee that does not exist.
 */
import { useCallback, useEffect, useState } from "react";
import { getApiBase } from "@/lib/config";
import { formatTimestamp } from "@/lib/format";
import { Button } from "@/components/ui/button";

interface Revision {
  version: number;
  state: string;
  created_at: string;
  published_at?: string | null;
  publication_owner?: string;
}

interface FreezeState {
  frozen: boolean;
  version?: number | null;
  status?: string;
  reason?: string;
  describe?: string;
}

async function _json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error((err as { detail?: string }).detail ?? `HTTP ${res.status}`);
  }
  return res.json();
}

export function LifecyclePanel({
  kind,
  naturalKey,
  connectionId,
  empty,
  applyVersion,
  appliesNote,
}: {
  kind: string;
  /** e.g. `canvas:<id>` — the artifact's stable lifecycle key. */
  naturalKey: string;
  /** Needed only to freeze (the pin records the data behind the version). */
  connectionId?: string;
  /** Said when there is no version yet — for a place that is only versions (a canvas's Configure ▸ Versions); without
   *  it, nothing is drawn. */
  empty?: string;
  /** For an artifact whose changes take effect when they are made (a canvas): "Revert to" makes that version the
   *  artifact again through its OWN door, and there is no draft to Publish and no pin a reader honours to Freeze —
   *  both are left out and the reason said. Before this a canvas's Revert wrote a revision the canvas never read
   *  (audit 2026-12-08, R7a). */
  applyVersion?: (version: number) => Promise<void>;
  /** The sentence that says why Publish and Freeze are not offered, with `applyVersion`. */
  appliesNote?: string;
}) {
  const [loaded, setLoaded] = useState(false);
  const applies = !!applyVersion;
  const [revisions, setRevisions] = useState<Revision[]>([]);
  const [published, setPublished] = useState<number | null>(null);
  const [freeze, setFreeze] = useState<FreezeState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const base = getApiBase();
  const qk = `natural_key=${encodeURIComponent(naturalKey)}`;

  const load = useCallback(async () => {
    try {
      const h = await _json<{ revisions: Revision[]; published_version: number | null }>(
        await fetch(`${base}/lifecycle/${kind}/history?${qk}`));
      setRevisions(h.revisions);
      setPublished(h.published_version);
      if (!applies) setFreeze(await _json<FreezeState>(await fetch(`${base}/lifecycle/${kind}/freeze?${qk}`)));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "lifecycle unavailable");
    } finally {
      setLoaded(true);
    }
  }, [base, kind, qk, applies]);

  useEffect(() => { void load(); }, [load]);

  const act = async (fn: () => Promise<Response>) => {
    setBusy(true);
    setError(null);
    try {
      await _json(await fn());
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "action failed");
    } finally {
      setBusy(false);
    }
  };

  const publish = (version?: number) => act(() => fetch(
    `${base}/lifecycle/${kind}/publish?${qk}${version != null ? `&version=${version}` : ""}`,
    { method: "POST" }));
  const revert = async (toVersion: number) => {
    if (!applyVersion) {
      return act(() => fetch(`${base}/lifecycle/${kind}/revert?${qk}&to_version=${toVersion}`, { method: "POST" }));
    }
    setBusy(true);
    setError(null);
    try {
      await applyVersion(toVersion);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The revert did not reach the server.");
    } finally {
      setBusy(false);
    }
  };
  const pin = (version: number) => act(() => fetch(
    `${base}/lifecycle/${kind}/freeze?${qk}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ connection_id: connectionId ?? "", version, tables: [] }),
    }));
  const unpin = () => act(() => fetch(`${base}/lifecycle/${kind}/freeze?${qk}`, { method: "DELETE" }));

  if (!loaded) {
    return empty ? <p data-testid="lifecycle-loading" className="aug-fs-sm" style={{ margin: 0, color: "var(--t3)" }}>Reading the versions…</p> : null;
  }
  if (!revisions.length && !error) {
    return empty ? <p data-testid="lifecycle-empty" className="aug-fs-sm" style={{ margin: 0, color: "var(--t3)" }}>{empty}</p> : null;
  }
  const newest = revisions[0]?.version;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      <div style={{ fontSize: 12, fontWeight: 600, color: "var(--t2)" }}>{applyVersion ? "Versions" : "History & lifecycle"}</div>
      {applyVersion && appliesNote && (
        <p className="aug-fs-xs" style={{ margin: 0, color: "var(--t3)" }}>{appliesNote}</p>
      )}

      {freeze?.frozen && (
        <div style={{ fontSize: 11, padding: "4px 8px", borderRadius: "var(--r2)",
                      background: "var(--bg-2)",
                      color: freeze.status === "ok" ? "var(--t2)" : "var(--amb4, var(--t2))" }}>
          {freeze.status === "ok"
            ? `Pinned to v${freeze.version}`
            : `Pinned to v${freeze.version} — ${freeze.reason || "drifted"}`}
          <Button variant="ghost" size="xs" disabled={busy} onClick={unpin}
                  className="ml-2 aug-fs-xs font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent">
            Unfreeze
          </Button>
        </div>
      )}

      <div style={{ display: "flex", flexDirection: "column", gap: 1, maxHeight: 180, overflowY: "auto" }}>
        {revisions.map((r) => (
          <div key={r.version}
               style={{ display: "flex", alignItems: "center", gap: 8, padding: "4px 8px",
                        borderRadius: "var(--r1)", background: "var(--bg-1)", fontSize: 11 }}>
            <span style={{ color: "var(--t1)", minWidth: 28 }}>v{r.version}</span>
            <span style={{ color: "var(--t3)", flex: 1 }}>
              {applyVersion
                ? (r.version === newest ? "in use" : "earlier")
                : (r.version === published ? "published" : r.state)}
              {" · "}{formatTimestamp(r.created_at)}
              {!applyVersion && r.state === "published" && ` · Owner ${r.publication_owner || "not recorded"}`}
            </span>
            {!applyVersion && r.version !== published && (
              <Button variant="ghost" size="xs" disabled={busy} onClick={() => publish(r.version)}
                      className="aug-fs-xs font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent">
                Publish
              </Button>
            )}
            {!(applyVersion && r.version === newest) && (
            <Button variant="ghost" size="xs" disabled={busy} onClick={() => void revert(r.version)}
                    data-testid={`lifecycle-revert-${r.version}`}
                    title={applyVersion
                      ? "Make this version the canvas again — kept as a NEW version; history is never rewound"
                      : "Restore this version's content as a NEW version — history is never rewound"}
                    className="aug-fs-xs font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent">
              Revert to
            </Button>
            )}
            {!applyVersion && !freeze?.frozen && (
              <Button variant="ghost" size="xs" disabled={busy} onClick={() => pin(r.version)}
                      title="Pin the artifact to this version and the data behind it"
                      className="aug-fs-xs font-normal text-zinc-500 hover:text-zinc-300 hover:bg-transparent dark:hover:bg-transparent">
                Freeze
              </Button>
            )}
          </div>
        ))}
      </div>

      {error && <div className="aug-fs-xs" style={{ color: "var(--red4)" }}>{error}</div>}
    </div>
  );
}

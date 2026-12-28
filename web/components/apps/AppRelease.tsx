"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { restoreDashboard, type DashboardVersion } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { withUniqueKeys } from "@/lib/listKeys";
import styles from "./LiveData.module.css";

type SheetCheck = {
  status: "none" | "linked" | "unavailable" | "missing_fields" | "missing_source" | "withheld" | "unchecked";
  finding: string;
  name?: string;
  owner?: string;
  version?: number;
  fields?: string[];
  affected?: { title?: string; edition?: string; withheld?: boolean }[];
};
type Release = {
  version: number;
  owner: string;
  published_version: number | null;
  sheet: SheetCheck;
  comparison: { version: number; sheet: SheetCheck; changes: string[] } | null;
};

async function readRelease(url: string, signal?: AbortSignal): Promise<Release> {
  const res = await fetch(url, { cache: "no-store", signal });
  if (res.status === 409) throw new Error("The app changed. Use Read again before comparing versions.");
  if (!res.ok) throw new Error("Could not check this release. Try again before publishing.");
  return res.json();
}

function LinkDetails({ sheet }: { sheet: SheetCheck }) {
  if (sheet.status === "none") return <div>No sheet linked.</div>;
  return <>
    {sheet.finding && <div role="alert">{sheet.finding}</div>}
    {sheet.name && <div>
      <strong>{sheet.name}</strong> · sheet version {sheet.version} · owned by {sheet.owner}
      {sheet.status === "linked" && <div>Sheet and linked fields available</div>}
      {sheet.fields?.length ? <div>Linked fields · {sheet.fields.join(", ")}</div> : null}
    </div>}
    {sheet.affected && sheet.affected.length > 0 && <details open={!!sheet.finding}>
      <summary>Affected apps</summary>
      <ul style={{ margin: 0, paddingLeft: 18 }}>
        {withUniqueKeys(sheet.affected, a => JSON.stringify([a.title, a.edition])).map(([key, a]) =>
          <li key={key}>{a.withheld ? "Another owner’s app · details withheld" : `${a.title} · ${a.edition}`}</li>)}
      </ul>
    </details>}
  </>;
}

type Props = {
  connectionId: string;
  appId: string;
  kept: DashboardVersion;
  history: DashboardVersion[];
  testing: boolean;
  unsaved: boolean;
  onBusy: (busy: boolean) => void;
  onChanged: () => void;
};

/** Compare saved pages only. Restoring always uses the existing version store and leaves publication separate. */
export function AppRelease({ connectionId, appId, kept, history, testing, unsaved, onBusy, onChanged }: Props) {
  const prior = new Set(history.filter(v => v.kind === "custom_app" && v.state === "published" && v.version < kept.version)
    .map(v => v.version));
  // The current publication can be older than the history window.
  if (kept.published_version && kept.published_version < kept.version) prior.add(kept.published_version);
  const [selected, setSelected] = useState<number | undefined>([...prior][0]);
  const [release, setRelease] = useState<Release>();
  const [revision, setRevision] = useState(0);
  const [problem, setProblem] = useState("");
  const [restoring, setRestoring] = useState(false);
  const [message, setMessage] = useState("");
  const params = new URLSearchParams({ connection_id: connectionId, version: String(kept.version) });
  if (selected) params.set("compare_version", String(selected));
  const url = `${getApiBase()}/apps/custom/${encodeURIComponent(appId)}/release?${params}`;
  useEffect(() => {
    if (restoring || testing) return;
    const refresh = () => setRevision(n => n + 1);
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [restoring, testing]);
  useEffect(() => {
    const controller = new AbortController();
    setProblem("");
    setRelease(undefined);
    readRelease(url, controller.signal).then(data => {
      if (!controller.signal.aborted) setRelease(data);
    }, e => { if (!controller.signal.aborted) setProblem(e.message); });
    return () => controller.abort();
  }, [url, revision]);

  async function restore() {
    if (!selected) return;
    setRestoring(true);
    onBusy(true);
    setMessage("");
    try {
      const fresh = await readRelease(url);
      if (fresh.comparison?.version !== selected || fresh.comparison.sheet.finding) {
        setRelease(fresh);
        setMessage("Check the earlier sheet link before restoring.");
        return;
      }
      const result = await restoreDashboard(connectionId, appId, selected);
      if (result.kept) onChanged();
      else setMessage("This version is already saved.");
    } catch (e) {
      setRelease(undefined);
      setProblem(e instanceof Error ? e.message : "Could not restore this version.");
    } finally {
      setRestoring(false);
      onBusy(false);
    }
  }

  const comparison = release?.comparison;
  return <section aria-label="Release check" className={styles.setup}>
    <div className={styles.line}>
      <strong>Release check</strong>
      <Button size="xs" variant="ghost" disabled={restoring} onClick={() => {
        setMessage(""); setRevision(n => n + 1);
      }}>Check again</Button>
    </div>
    {problem ? <div role="alert">{problem}</div> : !release ? <div role="status">Checking links…</div> : <>
      <div>Owner · {release.owner || "Local operator"}<br />Connection · {connectionId}</div>
      <div><strong>Saved version {release.version} · {kept.state}</strong><br />
        {release.published_version ? `Readers see version ${release.published_version}.` : "No version is published."}
      </div>
      <LinkDetails sheet={release.sheet} />
      {release.sheet.finding && <div>Hold publication. Use Test again to record this problem, or repair the link in Edit.</div>}
      {comparison && <>
        {prior.size > 1 ? <label>Compare with
          <SelectField value={selected} disabled={restoring} aria-label="Compare with" onChange={e => {
            setMessage(""); setRelease(undefined); setSelected(Number(e.target.value));
          }}>
            {[...prior].map(n => <option key={n} value={n}>{`Published version ${n}`}</option>)}
          </SelectField>
        </label> : <strong>Published version {comparison.version}</strong>}
        <LinkDetails sheet={comparison.sheet} />
        <div>Changes since version {comparison.version} · {comparison.changes.join(" · ") || "No changes to the page or test result"}</div>
        <div>Restoring saves a new draft. Readers keep their current version. Sheet data stays as it is.</div>
        {unsaved && <div role="alert">Keep or discard your changes in Edit before restoring.</div>}
        <Button size="xs" variant="secondary" data-testid="custom-app-restore"
          disabled={restoring || testing || unsaved || !!comparison.sheet.finding} onClick={() => void restore()}>
          {restoring ? "Restoring…" : `Restore version ${comparison.version} as draft`}
        </Button>
      </>}
      {(release.sheet.status !== "none" || (comparison && comparison.sheet.status !== "none")) &&
        <div>Sheet links are checked with your access. Each reader needs sheet access. Cell values are unchecked.</div>}
    </>}
    {message && <div role="status">{message}</div>}
  </section>;
}

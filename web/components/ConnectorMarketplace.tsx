"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Card, Chip, MUTED, ROW } from "@/components/clarity/kit";
import { ReviewDialog } from "@/components/catalog/Fabric";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { type Connection, getConnections } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { formatDateTime } from "@/lib/format";
import { CapabilityBundle, type BundleState, type Task } from "./CapabilityBundle";
import { WORKSPACE_EVENT } from "@/lib/workspace";
import { IntegrationMirrorChannels } from "./IntegrationMirrorChannels";
import { useExperience } from "@/lib/profiles";

export type Manifest = {
  package: string; version: number; engine: string; table: string;
  key: string; column: string; object_type: string; field: string;
};
type Preview = { manifest: Manifest; fingerprint: string };
type Receipt = { id: string; revision: number };
export type Installed = Receipt & {
  approval?: string; bundle?: BundleState;
  name: string; conn_id: string; external_id: string;
  grants: { manifest: Manifest; revision: number; received: string }[];
};
type Catalog = { admin: boolean; installed: Installed[]; withheld: Receipt[]; releases: Manifest[] };

async function request<T>(path = "", body?: object): Promise<T> {
  const response = await fetch(getApiBase() + "/marketplace" + path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : { cache: "no-store" });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg || "Check access and inputs.");
  return data;
}

const label = (m: Manifest) => m.package + " v" + m.version;
const isMirror = (m: Manifest) => ["stripe", "hubspot", "frappe"].includes(m.engine);
const field = "grid gap-1 text-xs text-[var(--t2)]";

export function ConnectorMarketplace() {
  const { canWrite } = useExperience();
  const [task, setTask] = useState<Task>();
  const [catalog, setCatalog] = useState<Catalog>();
  const [connections, setConnections] = useState<Connection[]>([]);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [evidence, setEvidence] = useState("");
  const [confirm, setConfirm] = useState("");
  const [upgrade, setUpgrade] = useState<Installed>();
  const [document, setDocument] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [editing, setEditing] = useState(false);
  const [connection, setConnection] = useState("");
  const [record, setRecord] = useState("");
  const [name, setName] = useState("");
  const serial = useRef(0);
  const access = useRef<BroadcastChannel | null>(null);

  const reset = useCallback(() => {
    setTask(undefined);
    setUpgrade(undefined);
    setPreview(undefined);
    setDocument("");
    setEditing(false);
    setConfirm("");
    setEvidence("");
    setConnection("");
    setName("");
    setRecord("");
    setNotice("");
    setError("");
  }, []);

  const loadCatalog = useCallback(async (message = "") => {
    const n = ++serial.current;
    try {
      const [list, sources] = await Promise.all([request<Catalog>(), getConnections()]);
      if (n !== serial.current) return;
      setCatalog(list);
      setConnections(sources);
      setNotice(message);
    } catch (e) {
      if (n === serial.current) setError((e as Error).message);
    } finally {
      if (n === serial.current) setBusy(false);
    }
  }, []);

  const reload = useCallback((message = "") => {
    reset();
    setBusy(true);
    setCatalog(undefined);
    return loadCatalog(message);
  }, [reset, loadCatalog]);

  const invalidate = useCallback(() => { serial.current++; }, []);

  useEffect(() => {
    // Skip the initial fetch if the workspace changed or this mount was disposed.
    const initial = serial.current;
    queueMicrotask(() => {
      if (serial.current === initial) void loadCatalog();
    });
    const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("fabric-access");
    access.current = channel;
    if (channel) channel.onmessage = () => void reload();
    const changed = () => void reload();
    window.addEventListener(WORKSPACE_EVENT, changed);
    return () => { window.removeEventListener(WORKSPACE_EVENT, changed); access.current = null; channel?.close(); invalidate(); };
  }, [invalidate, loadCatalog, reload]);

  async function run(action: (n: number) => Promise<void>) {
    if (busy) return;
    const n = ++serial.current;
    setError("");
    setNotice("");
    setBusy(true);
    try {
      await action(n);
    } catch (e) {
      if (n === serial.current) setError((e as Error).message);
    } finally {
      if (n === serial.current) setBusy(false);
    }
  }

  function inspect(text: string) {
    void run(async n => {
      const result = await request<Preview>("/inspect", { document: text });
      if (n !== serial.current) return;
      setDocument(text);
      setPreview(result);
      setEditing(false);
    });
  }

  function start(manifest?: Manifest, target?: Installed) {
    reset();
    setUpgrade(target);
    if (target) {
      setConnection(target.conn_id);
      setRecord(target.external_id);
      setName(target.name);
    }
    const text = manifest ? JSON.stringify(manifest, null, 2) : "";
    setDocument(text);
    if (manifest) inspect(text);
    else setEditing(true);
  }

  function grant() {
    if (!preview) return;
    void run(async n => {
      const saved = await request<Installed>("/installations/" + (upgrade?.id ?? "new"), {
        document, fingerprint: preview.fingerprint, revision: upgrade?.revision ?? 0,
        name: name.trim(), conn_id: connection, external_id: record,
      });
      if (n === serial.current) await reload((upgrade ? "Upgraded" : "Installed") + " and verified · " + saved.name);
    });
  }

  function revoke(item: Receipt) {
    void run(async n => {
      await request("/installations/" + item.id + "/revoke", { revision: item.revision });
      access.current?.postMessage(item.id);
      if (n === serial.current) await reload("Access revoked. The review and its history are closed.");
    });
  }

  const sourceName = (id: string) => connections.find(c => c.id === id)?.name || id;
  const templates = catalog?.releases.filter(r => r.version === 1) ?? [];
  const m = preview?.manifest;
  const choices = connections.filter(c => c.conn_type === m?.engine);
  const priorVersion = upgrade?.grants.at(-1)?.manifest.version ?? 0;
  const projections = m?.engine === "frappe" ? catalog?.releases.filter(
    r => r.engine === m.engine && r.package === m.package && r.version > priorVersion,
  ) ?? [] : [];
  const revokeButton = (item: Receipt) => canWrite && (confirm === item.id ? (
    <div style={ROW}>
      Permanently close this entire review, including other fields and history. Encrypted receipts remain.
      <Button size="sm" variant="destructive" onClick={() => revoke(item)}>Confirm revocation</Button>
      <Button size="sm" variant="secondary" onClick={() => setConfirm("")}>Cancel</Button>
    </div>
  ) : <Button variant="destructive" size="sm" onClick={() => setConfirm(item.id)}>Revoke access</Button>);

  if (task && catalog) return (
    <CapabilityBundle task={task} sources={connections} admin={catalog.admin} request={request}
      close={reset} reload={reload} />
  );

  return (
    <fieldset disabled={busy} className="grid min-w-0 gap-3 aug-fs-chrome [overflow-wrap:anywhere]">
      <Card label="Connector marketplace" right={<Button variant="secondary" size="sm" onClick={() => reload()}>Reload connectors</Button>}>
        <p style={MUTED}>Connect a record to a private Business Fabric review. Choose a template or paste a manifest from the developer SDK.</p>
        {busy && <p role="status">Checking connectors…</p>}
        {error && <p role="alert" className="py-2 text-[var(--red4)]">{error}</p>}
        {notice && <p role="status" className="py-2 text-[var(--grn4)]">{notice}</p>}
        {catalog && !editing && !m && (
          <div className="mt-3" style={ROW}>
            {templates.length > 0 && (
              <SelectField value="" aria-label="Connector template" disabled={busy}
                onChange={event => {
                  const template = templates.find(t => t.package === event.target.value);
                  if (template) start(template);
                }}>
                <option value="" disabled>Choose a template</option>
                {templates.map(r => <option key={r.package} value={r.package}>{label(r)}</option>)}
              </SelectField>
            )}
            <Button variant="secondary" onClick={() => start()}>Import manifest</Button>
            {canWrite && <>
              <Button onClick={() => setTask({ kind: "generate" })}>Generate connector</Button>
              <Button variant="secondary" onClick={() => setTask({ kind: "import" })}>Import package</Button>
            </>}
          </div>
        )}
        {editing && (
          <div className="mt-3 grid gap-2">
            <label className={field}>Connector manifest
              <Textarea aria-label="Connector manifest" rows={12} value={document} maxLength={8192}
                onChange={e => setDocument(e.target.value)} />
            </label>
            <p style={MUTED}>Use pramanyx.connectors.extensions.ConnectorManifest to export JSON. Only declarative mappings are supported. Leave credentials out.</p>
            <div style={ROW}>
              <Button disabled={!document.trim()} onClick={() => inspect(document)}>Inspect manifest</Button>
              <Button variant="secondary" onClick={reset}>Cancel</Button>
            </div>
          </div>
        )}
        {m && preview && (
          <div className="mt-4 grid gap-3">
            <div style={ROW}>
              <strong>{label(m)}</strong>
              <Chip>{m.engine}</Chip>
              <span style={MUTED} title={preview.fingerprint}>SHA-256 · {preview.fingerprint.slice(0, 12)}</span>
              <Button variant="secondary" size="sm" onClick={() => { setEditing(true); setPreview(undefined); }}>Edit manifest</Button>
            </div>
            <div>
              <p>Read one record from <strong>{m.table}</strong> by {m.key}. Map {m.column} → {m.object_type} · {m.field} after link review.</p>
              <p style={MUTED}>{isMirror(m)
                ? "Sync this collection in Catalog first. Installation reads the saved mirror. Open Review evidence to schedule background sync. Facts expire 24 hours after sync."
                : "Verify by reading again. Listen checks every 30 seconds in an open review. Facts expire after 24 hours. No writes or background delivery."}</p>
            </div>
            {projections.length > 1 && projections.some(r => r.version === m.version && r.column === m.column && r.table === m.table) && (
              <label className={field}>Frappe field
                <SelectField aria-label="Frappe field" value={m.column} disabled={busy} onChange={e => {
                  const release = projections.find(r => r.column === e.target.value);
                  if (!release) return;
                  inspect(JSON.stringify(release, null, 2));
                }}>
                  {projections.map(r => <option key={r.version} value={r.column}>v{r.version} · {r.field} ({r.column})</option>)}
                </SelectField>
                Grant one field at a time. Upgrades can only add later versions.
                {!upgrade && " Read-only MCP uses the first field you grant."}
              </label>
            )}
            {upgrade ? (
              <div>Upgrade {name} · {sourceName(connection)} · {m.key} = {record}. Keep previous grants for {upgrade.grants.map(g => g.manifest.field).join(", ")}.</div>
            ) : (
              <div className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(min(190px,100%),1fr))]">
                <label className={field}>Connection
                  <SelectField aria-label="Connection" value={connection} disabled={busy}
                    onChange={e => setConnection(e.target.value)}>
                    <option value="">{choices.length ? "Choose connection" : "No matching connection"}</option>
                    {choices.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                  </SelectField>
                </label>
                <label className={field}>Record ID
                  <Input aria-label="Record ID" placeholder={m.engine === "frappe" ? "Exact Frappe document name" : undefined}
                    maxLength={100} value={record} onChange={e => setRecord(e.target.value)} />
                </label>
                <label className={field}>Review name
                  <Input aria-label="Review name" maxLength={90} value={name} onChange={e => setName(e.target.value)} />
                </label>
              </div>
            )}
            <div style={ROW}>
              {canWrite ? (
                <Button disabled={!connection || !record.trim() || !name.trim()} onClick={grant}>
                  {upgrade ? "Grant read and upgrade" : "Grant read and install"}
                </Button>
              ) : <span>Write access is required to install a connector.</span>}
              <Button variant="secondary" onClick={reset}>Cancel</Button>
            </div>
          </div>
        )}
      </Card>
      {catalog && !editing && !m && (
        <Card label="Your installations">
          {!catalog.installed.length && !catalog.withheld.length && <p style={MUTED}>No connectors installed here.</p>}
          {!!catalog.installed.length && <p style={MUTED}>In <a className="underline" href="?tab=catalog">Catalog</a>, open Business Fabric and choose the review by name to confirm the link, listen or inspect evidence.</p>}
          {catalog.installed.map(item => {
            const current = item.grants[item.grants.length - 1].manifest;
            const next = catalog.releases.find(r => r.package === current.package && r.version > current.version);
            return (
              <section aria-label={item.name} key={item.id} className="mt-3 grid gap-2 border-t border-[var(--b1)] pt-3">
                <div style={ROW}>
                  <strong>{item.name}</strong>
                  <Chip tone="accent">{label(current)}</Chip>
                  <span style={MUTED}>{sourceName(item.conn_id)} · {current.table} · {current.key} = {item.external_id}</span>
                </div>
                {item.approval && <div style={ROW}>
                  <Chip tone="up">Administrator approved</Chip><span style={MUTED}>{item.approval}</span>
                  {item.bundle && <span>{item.bundle.definition.app.title} · {item.bundle.decision}</span>}
                </div>}
                {item.grants.map(g => (
                  <div key={g.revision} className="text-xs" style={ROW}>
                    <span>v{g.manifest.version} · {g.manifest.column} → {g.manifest.field}</span>
                    <span style={MUTED}>Granted at revision {g.revision} · {formatDateTime(g.received)}</span>
                  </div>
                ))}
                {catalog.admin && canWrite && isMirror(current) && (
                  <IntegrationMirrorChannels id={item.id} provider={current.engine} column={item.grants[0].manifest.column} />
                )}
                <div style={ROW}>
                  <Button size="sm" variant="secondary" onClick={() => setEvidence(item.id)}>Review evidence</Button>
                  {item.bundle && <Button size="sm" onClick={() => setTask({ kind: "app", item })}>Open review app</Button>}
                  {canWrite && <Button size="sm" variant="secondary" onClick={() => setTask({ kind: "export", item })}>Build package</Button>}
                  {canWrite && !item.approval && next && <Button size="sm" variant="secondary" onClick={() => start(next, item)}>Review v{next.version} upgrade</Button>}
                  {canWrite && !item.approval && <Button size="sm" variant="secondary" onClick={() => start(undefined, item)}>Import upgrade</Button>}
                  {revokeButton(item)}
                </div>
              </section>
            );
          })}
          {catalog.withheld.map(item => (
            <div key={item.id} style={ROW}>Source access withheld · {item.id.slice(0, 12)} {revokeButton(item)}</div>
          ))}
        </Card>
      )}
      {evidence && <ReviewDialog initialId={evidence} manageMirror close={() => { setEvidence(""); void reload(); }} />}
    </fieldset>
  );
}

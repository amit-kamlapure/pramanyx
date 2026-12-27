"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Loading } from "@/components/ui/states";
import { getApiBase } from "@/lib/config";

type Option = { principal: string; label: string };
type Reader = { id: string; principal: string | null; label: string };
type Roster = { readers: Reader[]; options: Option[] };

// The popover edits a specific workspace, which can differ from the current one.
export function WorkspaceReaders({ workspaceId }: { workspaceId: string }) {
  const [open, setOpen] = useState(false);
  return (
    <section aria-label="Workspace catalog readers" style={{ padding: 8, borderTop: "1px solid var(--b1)" }}>
      <Button variant="secondary" size="sm" aria-expanded={open} onClick={() => setOpen(!open)}>
        Catalog readers
      </Button>
      {open && <ReaderList key={workspaceId} workspaceId={workspaceId} />}
    </section>
  );
}

function ReaderList({ workspaceId }: { workspaceId: string }) {
  const url = getApiBase() + "/workspaces/" + encodeURIComponent(workspaceId) + "/readers";
  const [roster, setRoster] = useState<Roster | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [query, setQuery] = useState("");
  const [removing, setRemoving] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const reload = () => {
    setRoster(null);
    setError("");
    setRemoving(null);
    setRefresh(n => n + 1);
  };

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      try {
        const response = await fetch(url, { cache: "no-store", signal });
        if (!response.ok) throw new Error();
        const data: Roster = await response.json();
        if (!Array.isArray(data?.readers) || !Array.isArray(data?.options)) throw new Error();
        if (!signal.aborted) setRoster(data);
      } catch {
        if (!signal.aborted) setError("Couldn’t load catalog readers.");
      }
    }
    void load();
    return () => controller.abort();
  }, [url, refresh]);

  async function change(item: Reader | Option) {
    setSaving(true);
    try {
      const response = "id" in item
        ? await fetch(url + "/" + encodeURIComponent(item.id), { method: "DELETE" })
        : await fetch(url, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ principal: item.principal }),
          });
      if (!response.ok) throw new Error();
      setQuery("");
      reload();
    } catch {
      setRoster(null);
      setError("Couldn’t confirm the change. Refresh to check access.");
    } finally {
      setSaving(false);
    }
  }

  if (error) return (
    <div className="aug-fs-sm" role="alert" style={{ marginTop: 8 }}>
      {error} <Button size="xs" variant="secondary" onClick={reload}>Refresh</Button>
    </div>
  );
  if (!roster) return <Loading what="catalog readers" className="aug-fs-sm" />;

  const granted = new Set(roster.readers.map(item => item.principal));
  const search = query.trim().toLowerCase();
  const choices = roster.options.filter(item => !granted.has(item.principal)
    && (item.label + " " + item.principal).toLowerCase().includes(search));

  function row(item: Reader | Option) {
    const record = "id" in item;
    const confirm = record && removing === item.id;
    const identity = item.principal ?? ("id" in item ? item.id : "");
    return (
      <div key={identity} style={{ display: "flex", alignItems: "center", gap: 6, paddingBlock: 4 }}>
        <div style={{ flex: 1, minWidth: 0, overflowWrap: "anywhere" }}>
          {item.label}
          <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>{identity}</div>
        </div>
        {confirm && <Button size="xs" variant="ghost" disabled={saving} onClick={() => setRemoving(null)}>Cancel</Button>}
        <Button size="xs" variant={confirm ? "destructive" : "secondary"} disabled={saving}
          aria-label={(confirm ? "Confirm removal of " : record ? "Remove " : "Add ") + identity}
          onClick={() => record && !confirm ? setRemoving(item.id) : void change(item)}>
          {confirm ? "Confirm" : record ? "Remove" : "Add"}
        </Button>
      </div>
    );
  }

  return (
    <div className="aug-fs-sm" aria-busy={saving} style={{ width: 286, maxWidth: "75vw", marginTop: 8 }}>
      <p style={{ color: "var(--t3)", marginBottom: 8 }}>
        Changes apply immediately. Admins and group members may still have access after removal.
      </p>
      <div className="aug-label">Direct grants</div>
      <div style={{ maxHeight: 152, overflowY: "auto", marginBlock: 6 }}>
        {roster.readers.length ? roster.readers.map(row) : "No direct grants."}
      </div>
      <Input aria-label="Find a catalog reader" placeholder="Find a user, group or service" value={query}
        disabled={saving} onChange={e => setQuery(e.target.value)} />
      <div style={{ maxHeight: 152, overflowY: "auto", marginTop: 6 }}>
        {choices.length ? choices.map(row) : "No matching readers to add."}
      </div>
    </div>
  );
}

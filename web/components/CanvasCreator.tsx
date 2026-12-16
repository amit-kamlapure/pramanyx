"use client";

import { useEffect, useMemo, useState, useRef } from "react";
import { useRichSchema } from "@/lib/schema-context";
import {
  createCanvas,
  getCatalogTree,
  suggestCanvasName,
  suggestCanvasTables,
  type Connection,
  type Canvas,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Icon as Glyph, type IconName } from "@/components/ui/icon";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

// ── Icon helper ───────────────────────────────────────────────────────────────

function Icon({ name, size = 14, color = "currentColor" }: { name: IconName; size?: number; color?: string }) {
  return (
    <span style={{ color, display: "inline-flex", flexShrink: 0 }}>
      <Glyph name={name} size={size} />
    </span>
  );
}

const CLOSE_ICON: IconName = "close";
const CHECK_ICON: IconName = "check";
const CHEVR_ICON: IconName = "chevr";
const DB_ICON: IconName = "db";
const TABLE_ICON: IconName = "table";
const SEARCH_ICON: IconName = "search";
const REFRESH_ICON: IconName = "refresh";

// ── CanvasCreator ─────────────────────────────────────────────────────────────

interface Props {
  connections: Connection[];
  onCreated: (canvas: Canvas) => void;
  onCancel: () => void;
}

type AllTablesSel = { kind: "all" };
type TablesSel = { kind: "tables"; tables: Set<string> };
type Selection = AllTablesSel | TablesSel | null;

export function CanvasCreator({ connections, onCreated, onCancel }: Props) {
  // Navigation: null = catalog (connection list); else browsing a connection's tables
  const [connId, setConnId] = useState<string | null>(null);
  const selectedConn = connections.find(c => c.id === connId);

  const [schemaName, setSchemaName] = useState("");
  const [canvasName, setCanvasName] = useState("");
  const [revision, setRevision] = useState(0);
  const generation = useRef(0);
  const [search, setSearch] = useState("");

  // Selection is committed per connection; switching connections resets it.
  const [selection, setSelection] = useState<Selection>(null);

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  // Start by describing it: what the canvas should do proposes the tables, which the person checks before Create.
  const [described, setDescribed] = useState("");
  const [proposing, setProposing] = useState(false);
  const [proposal, setProposal] = useState("");

  const scoped = selectedConn?.conn_type === "duckdb" || selectedConn?.conn_type === "postgres";
  const { schema, loading, error: schemaError, refresh } = useRichSchema(connId, schemaName || undefined);
  const [catalog, setCatalog] = useState<import("@/lib/api").CatalogEntry | null | undefined>();
  const needCatalog = !!connId && (scoped || (!loading && !schema?.tables.length));
  useEffect(() => {
    if (!needCatalog) return;
    let current = true;
    getCatalogTree().then(tree => {
      const entry = tree.sections.flatMap(s => s.entries).find(e => e.conn_id === connId);
      if (current) setCatalog(entry ?? null);
    }).catch(() => { if (current) setCatalog(null); });
    return () => { current = false; };
  }, [connId, needCatalog, revision]);

  const schemas = scoped ? catalog?.schemas.filter(s => /^[a-zA-Z0-9_]+$/.test(s.name)) ?? [] : [];
  const allTables = useMemo(() => {
    if (schema?.tables.length) return schema.tables.map(t => t.name);
    if (scoped || schemaName) return [];
    return catalog?.schemas.flatMap(s => s.tables.map(t =>
      s.name && !t.name.includes(".") && (catalog.schemas.length > 1 || s.name !== "main") ? `${s.name}.${t.name}` : t.name,
    )) ?? [];
  }, [schema, catalog, scoped, schemaName]);
  const loadingTables = loading || (!schemaName && !allTables.length && needCatalog && catalog === undefined);
  const unreadable = !loadingTables && !allTables.length && (schemaError || catalog === null || catalog?.read === "failed");
  const matching = connections.filter(c => `${c.name} ${c.conn_type}`.toLowerCase().includes(search.trim().toLowerCase()));
  const resetTables = (name: string) => {
    generation.current++;
    setSchemaName(name);
    setSelection(null);
    setProposing(false);
    setProposal("");
    setError("");
    setSearch("");
  };

  const filteredTables = useMemo(
    () => allTables.filter(t => t.toLowerCase().includes(search.toLowerCase())),
    [allTables, search],
  );
  // Tables grouped by their schema (the part before the first dot). On a connection whose schemas are
  // unrelated customers' uploads, scoping a canvas was untick-all then find nine names among 33 with
  // the search box (the Olist run, 2026-10-22); a schema row ticks them in one go.
  const schemaGroups = useMemo(() => {
    const groups = new Map<string, string[]>();
    for (const t of filteredTables) {
      const i = t.indexOf(".");
      const key = i > 0 ? t.slice(0, i) : "";
      groups.set(key, [...(groups.get(key) ?? []), t]);
    }
    return [...groups.entries()];
  }, [filteredTables]);
  const multiSchema = schemaGroups.some(([name]) => name !== "") && schemaGroups.length > 1;

  const openConnection = (id: string) => {
    setCatalog(undefined);
    resetTables("");
    setConnId(id);
  };

  const proposeTables = async () => {
    const words = described.trim();
    if (!connId || !words || proposing) return;
    const version = generation.current;
    setProposing(true);
    setProposal("");
    try {
      const got = await suggestCanvasTables(connId, words, allTables);
      if (version !== generation.current) return;
      if (got.tables.length) {
        setSearch("");
        setSelection({ kind: "tables", tables: new Set(got.tables) });
        setProposal(`${got.tables.length === 1 ? "1 table" : `${got.tables.length} tables`} proposed. Check them, then create the canvas.${got.why ? ` ${got.why}` : ""}`);
      } else {
        setProposal(got.said);
      }
    } catch (e) {
      if (version !== generation.current) return;
      setProposal(e instanceof Error ? e.message : "The tables could not be proposed");
    } finally {
      if (version === generation.current) setProposing(false);
    }
  };

  const backToCatalog = () => {
    resetTables("");
    setDescribed("");
    setConnId(null);
  };

  const toggleAll = () => {
    setSelection(prev => (prev?.kind === "all" ? null : { kind: "all" }));
  };

  const toggleTable = (t: string) => {
    setSelection(prev => {
      const next = new Set(prev?.kind === "tables" ? prev.tables : []);
      if (next.has(t)) next.delete(t); else next.add(t);
      return next.size ? { kind: "tables", tables: next } : null;
    });
  };

  const isChecked = (t: string) =>
    selection?.kind === "tables" && selection.tables.has(t);

  const toggleSchema = (names: string[]) => {
    setSelection(prev => {
      const next = new Set(prev?.kind === "tables" ? prev.tables : []);
      const allIn = names.every(n => next.has(n));
      for (const n of names) { if (allIn) next.delete(n); else next.add(n); }
      return next.size ? { kind: "tables", tables: next } : null;
    });
  };

  const missing = selection?.kind === "tables" && [...selection.tables].some(t => !allTables.includes(t));
  const canCreate = !!connId && selection !== null && !missing && allTables.length > 0 && !loadingTables && !saving && !proposing;

  const selectedTablesList =
    selection?.kind === "tables" ? [...selection.tables] : [];

  const handleCreate = async () => {
    if (!canCreate || !connId || !selection) return;
    setError("");
    setSaving(true);
    try {
      const tables = selection.kind === "all" ? [] : selectedTablesList;
      let name = canvasName.trim() || selectedConn?.name || "New Data Canvas";
      let description = described.trim();
      if (!canvasName.trim()) {
        try {
          const s = await suggestCanvasName(connId, tables);
          if (s.name) name = s.name;
          description ||= s.description ?? "";
        } catch { /* fall back to connection name */ }
      }
      const canvas = await createCanvas(name.trim(), description.trim(), [
        { connection_id: connId, schema_name: schemaName || null, tables },
      ]);
      onCreated(canvas);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to create Data Canvas");
      setSaving(false);
    }
  };

  const connLabel = (c: Connection) =>
    c.conn_type === "duckdb" ? "DuckDB" : c.conn_type === "postgres" ? "PostgreSQL" : c.conn_type;

  return (
    <div
      style={{
        position: "fixed", inset: 0, zIndex: 70,
        background: "rgba(0,0,0,.5)", display: "flex", alignItems: "center", justifyContent: "center",
      }}
      onClick={saving ? undefined : onCancel}
    >
      <div
        role="dialog" aria-modal="true" aria-labelledby="new-canvas-title"
        onKeyDown={e => { if (e.key === "Escape" && !saving) onCancel(); }}
        onClick={e => e.stopPropagation()}
        style={{
          background: "var(--bg-1)", border: "1px solid var(--b2)",
          borderRadius: "var(--r3)", width: "min(560px, 96vw)",
          display: "flex", flexDirection: "column",
          boxShadow: "var(--shadow-xl)",
          height: connId ? "min(86vh, 720px)" : "min(65vh, 460px)",
        }}
      >
        {/* Header */}
        <div style={{ padding: "20px 24px 0", flexShrink: 0 }}>
          <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between" }}>
            <h2 id="new-canvas-title" style={{ fontSize: 18, fontWeight: 700, color: "var(--t1)", margin: 0 }}>
              {connId ? "Choose tables" : "Choose a connection"}
            </h2>
            <Button variant="plain" size="xs" aria-label="Close" disabled={saving} onClick={saving ? undefined : onCancel} style={{ background: "none", border: "none", cursor: "pointer", color: "var(--t3)", padding: 4 }}>
              <Icon name={CLOSE_ICON} size={16} />
            </Button>
          </div>
          {connId && <Input aria-label="Canvas name" maxLength={100}
            placeholder="Canvas name (leave blank to auto-name)" value={canvasName}
            disabled={saving} onChange={e => setCanvasName(e.target.value)} style={{ width: "100%", marginTop: 12 }} />}
          <div style={{ height: 12 }} />
          {/* Search bar */}
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <div style={{
              flex: 1, display: "flex", alignItems: "center", gap: 8,
              borderRadius: "var(--r2)",
              padding: "0 12px", height: 40, background: "var(--gray-a3)",
            }}>
              <Icon name={SEARCH_ICON} size={14} color="var(--t3)" />
              <Input autoFocus aria-label={connId ? "Search tables" : "Search connections"}
                placeholder={connId ? "Search tables" : "Search connections"}
                value={search}
                onChange={e => setSearch(e.target.value)}
                style={{ flex: 1 }}
              />
            </div>
            {connId && <Button variant="plain" size="xs" disabled={loadingTables || saving}
              onClick={() => { refresh(); setRevision(n => n + 1); }}
              title="Refresh"
              style={{
                width: 40, height: 40, borderRadius: "var(--r2)",
                background: "var(--gray-a3)", color: "var(--t3)", cursor: "pointer",
                display: "flex", alignItems: "center", justifyContent: "center",
              }}
            >
              <Icon name={REFRESH_ICON} size={15} />
            </Button>}
          </div>

          {/* Breadcrumb */}
          {connId && <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 6, margin: "12px 0 6px", fontSize: 13 }}>
            <Button variant="plain" size="xs"
              disabled={saving} onClick={backToCatalog}
              style={{
                background: "none", border: "none", cursor: connId ? "pointer" : "default",
                color: connId ? "var(--blue4)" : "var(--t1)", fontWeight: 600, padding: 0,
              }}
            >
              All connections
            </Button>
            {selectedConn && (
              <>
                <span style={{ color: "var(--t3)" }}>›</span>
                <span style={{ color: "var(--t1)", fontWeight: 600 }}>{selectedConn.name}</span>
              </>
            )}
            {(schemas.length > 0 || schemaName) && (
              <SelectField aria-label="Canvas schema" value={schemaName} disabled={saving}
                onChange={e => resetTables(e.target.value)} style={{ marginLeft: "auto", maxWidth: 190 }}>
                <option value="">Default schema</option>
                {schemas.map(s => <option value={s.name} key={s.name}>{s.name} ({s.tables.length})</option>)}
              </SelectField>
            )}
          </div>}
        </div>

        {/* Body — catalog list OR table list */}
        <div style={{ flex: 1, overflowY: "auto", padding: "4px 24px 8px" }}>
          {!connId ? (
            // ── Catalog: choose a connection ──
            matching.length === 0 ? (
              <div style={{ padding: "32px 0", textAlign: "center", fontSize: 13, color: "var(--t3)" }}>
                {search ? "No matching connections" : "No connections available."}
              </div>
            ) : (
              matching.map(c => (
                <Button variant="plain" size="xs"
                  key={c.id}
                  onClick={() => openConnection(c.id)}
                  style={{
                    width: "100%", display: "flex", alignItems: "center", gap: 12,
                    padding: "11px 8px", background: "transparent", border: "none",
                    borderRadius: "var(--r2)", cursor: "pointer", textAlign: "left",
                  }}
                  onMouseEnter={e => (e.currentTarget.style.background = "var(--bg-hover)")}
                  onMouseLeave={e => (e.currentTarget.style.background = "transparent")}
                >
                  <Icon name={DB_ICON} size={17} color="var(--blue4)" />
                  <span style={{ flex: 1, fontSize: 15, color: "var(--t1)" }}>{c.name}</span>
                  <span style={{ fontSize: 11, color: "var(--t3)" }}>{connLabel(c)}</span>
                  <Icon name={CHEVR_ICON} size={14} color="var(--t3)" />
                </Button>
              ))
            )
          ) : loadingTables ? (
            <div style={{ padding: "32px 0", textAlign: "center", fontSize: 13, color: "var(--t3)" }}>
              Loading tables…
            </div>
          ) : (
            // ── Table list with multi-select ──
            <>
              <details style={{ padding: "6px 0" }}>
                <summary className="aug-fs-sm" style={{ cursor: "pointer", color: "var(--t2)" }}>Suggest tables from a description</summary>
              <div data-testid="canvas-describe" style={{ display: "flex", flexDirection: "column", gap: 8, padding: "6px 8px 18px" }}>
                <label htmlFor="canvas-describe-words" className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 600 }}>What should this canvas do?</label>
                <Textarea id="canvas-describe-words" rows={2} maxLength={600} value={described} onChange={e => setDescribed(e.target.value)}
                  placeholder="Help the sales team see which products and regions drive returns" />
                <div style={{ display: "flex", alignItems: "flex-start", gap: 10 }}>
                  <Button size="sm" variant="secondary" data-testid="canvas-propose-tables" disabled={!described.trim() || proposing || !allTables.length} onClick={() => void proposeTables()} style={{ flexShrink: 0 }}>
                    {proposing ? "Reading the tables…" : "Propose tables"}
                  </Button>
                  {proposal && <span role="status" data-testid="canvas-proposal" className="aug-fs-sm" style={{ color: "var(--t2)", paddingTop: 4 }}>{proposal}</span>}
                </div>
              </div>
              </details>
              {/* All tables pseudo-row */}
              <Button variant="plain" size="xs"
                disabled={!allTables.length || saving} aria-pressed={selection?.kind === "all"} onClick={toggleAll}
                style={{
                  width: "100%", display: "flex", alignItems: "center", gap: 12,
                  padding: "10px 8px", background: "transparent", border: "none",
                  borderRadius: "var(--r2)", cursor: "pointer", textAlign: "left",
                  borderBottom: "1px solid var(--b0)",
                }}
                onMouseEnter={e => (e.currentTarget.style.background = "var(--bg-hover)")}
                onMouseLeave={e => (e.currentTarget.style.background = "transparent")}
              >
                <Checkbox checked={selection?.kind === "all"} />
                <Icon name={TABLE_ICON} size={15} color="var(--grn4)" />
                <span style={{ flex: 1, fontSize: 15, color: "var(--t1)", fontWeight: 500 }}>All tables</span>
                <span style={{ fontSize: 11, color: "var(--t3)" }}>auto-includes new tables</span>
              </Button>

              {filteredTables.length === 0 ? (
                <div style={{ padding: "24px 0", textAlign: "center", fontSize: 13, color: "var(--t3)" }}>
                  {unreadable ? "Could not read tables. Refresh to retry." : search ? "No matching tables" : "No tables found"}
                </div>
              ) : (
                schemaGroups.flatMap(([schemaName, names]) => {
                  const rows = names.map(t => {
                    const checked = isChecked(t);
                    const dimmed = selection?.kind === "all";
                    return (
                      <Button variant="plain" size="xs"
                        key={t}
                        aria-pressed={checked} disabled={saving} onClick={() => toggleTable(t)}
                        style={{
                          width: "100%", display: "flex", alignItems: "center", gap: 12,
                          padding: "10px 8px", background: "transparent", border: "none",
                          borderRadius: "var(--r2)", cursor: "pointer", textAlign: "left",
                          opacity: dimmed ? 0.4 : 1,
                        }}
                        onMouseEnter={e => (e.currentTarget.style.background = "var(--bg-hover)")}
                        onMouseLeave={e => (e.currentTarget.style.background = "transparent")}
                      >
                        <Checkbox checked={checked} />
                        <Icon name={TABLE_ICON} size={15} color="var(--blue4)" />
                        <span style={{ flex: 1, fontSize: 15, color: "var(--t1)", fontFamily: "var(--font-mono)" }}>{t}</span>
                      </Button>
                    );
                  });
                  if (!multiSchema || !schemaName) return rows;
                  const allIn = selection?.kind === "tables" && names.every(n => selection.tables.has(n));
                  const dimmed = selection?.kind === "all";
                  return [
                    <Button variant="plain" size="xs"
                      key={`schema:${schemaName}`}
                      aria-pressed={!!allIn} disabled={saving} onClick={() => toggleSchema(names)}
                      title={`${allIn ? "Untick" : "Tick"} every table in ${schemaName}`}
                      style={{
                        width: "100%", display: "flex", alignItems: "center", gap: 12,
                        padding: "10px 8px", background: "transparent", border: "none",
                        borderRadius: "var(--r2)", cursor: "pointer", textAlign: "left",
                        opacity: dimmed ? 0.4 : 1,
                      }}
                      onMouseEnter={e => (e.currentTarget.style.background = "var(--bg-hover)")}
                      onMouseLeave={e => (e.currentTarget.style.background = "transparent")}
                    >
                      <Checkbox checked={allIn} />
                      <Icon name={DB_ICON} size={15} color="var(--t3)" />
                      <span className="aug-fs-sm" style={{ flex: 1, color: "var(--t2)", fontFamily: "var(--font-mono)" }}>{schemaName}</span>
                      <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>{names.length} tables</span>
                    </Button>,
                    ...rows,
                  ];
                })
              )}
            </>
          )}
        </div>

        {/* Footer */}
        <div style={{
          flexShrink: 0, padding: "16px 24px 12px",
          display: "flex", alignItems: "center", gap: 12,
        }}>
          {/* Selected chips */}
          <div style={{ flex: 1, display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", minWidth: 0 }}>
            {selection !== null && (
              <span style={{ fontSize: 12, color: "var(--t3)" }}>Selected:</span>
            )}
            {selection?.kind === "all" && (
              <Chip label={`${selectedConn?.name ?? ""} · all tables`} onRemove={() => setSelection(null)} />
            )}
            {selection?.kind === "tables" && selectedTablesList.slice(0, 4).map(t => (
              <Chip key={t} label={t} mono onRemove={() => toggleTable(t)} />
            ))}
            {selection?.kind === "tables" && selectedTablesList.length > 4 && (
              <span style={{ fontSize: 12, color: "var(--t3)" }}>+{selectedTablesList.length - 4} more</span>
            )}
          </div>

          {(error || missing) && !loadingTables && <span role="alert" style={{ fontSize: 12, color: "var(--red4)" }}>{error || "Remove unavailable tables to continue."}</span>}

          <Button disabled={saving} onClick={onCancel} variant="ghost" size="sm">Cancel</Button>
          {connId && <Button
            onClick={handleCreate}
            disabled={!canCreate}
            variant="default" size="sm"
            style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
          >
            {saving ? "Creating…" : "Create"}
          </Button>}
        </div>
      </div>
    </div>
  );
}

// ── Bits ────────────────────────────────────────────────────────────────────

function Checkbox({ checked }: { checked: boolean }) {
  return (
    <div style={{
      width: 16, height: 16, borderRadius: 4, flexShrink: 0,
      background: checked ? "var(--blue4)" : "var(--bg-2)",
      border: `1.5px solid ${checked ? "var(--blue4)" : "var(--b2)"}`,
      display: "flex", alignItems: "center", justifyContent: "center",
    }}>
      {checked && <Icon name={CHECK_ICON} size={9} color="var(--bg-0)" />}
    </div>
  );
}

function Chip({ label, onRemove, mono }: { label: string; onRemove: () => void; mono?: boolean }) {
  return (
    <span style={{
      display: "inline-flex", alignItems: "center", gap: 6,
      padding: "3px 6px 3px 10px", borderRadius: "var(--r2)",
      background: "var(--gray-a3)",
      fontSize: 12, color: "var(--t1)",
      fontFamily: mono ? "var(--font-mono)" : "var(--font-ui)", maxWidth: 180,
    }}>
      <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{label}</span>
      <Button variant="plain" size="xs"
        onClick={e => { e.stopPropagation(); onRemove(); }}
        style={{ background: "none", border: "none", cursor: "pointer", color: "var(--t3)", padding: 0, display: "flex" }}
      >
        <Icon name={CLOSE_ICON} size={11} />
      </Button>
    </span>
  );
}

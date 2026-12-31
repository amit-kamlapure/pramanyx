"use client";

/**
 * What an answer stood on, under it: each metric, Definition, spreadsheet or object a small mark that opens the app's own page
 * for it beside the conversation, so a person can check the answer without leaving it.
 */
import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { withUniqueKeys } from "@/lib/listKeys";
import { useNarrowScreen } from "@/lib/useNarrowScreen";
import { OBJECTS_SHOWN, answerSources, type AnswerSource } from "@/lib/answerSources";
import { getReceiptSources, type ReceiptSources } from "@/lib/api";
import { getTypeMap } from "@/lib/objectTypes";
import { useRichSchema } from "@/lib/schema-context";
import { listSheets } from "@/lib/sheets";
import { useExperience } from "@/lib/profiles";

const sourceTools = {
  metric: "semantic", definition: "semantic", document: "documents",
  object: "ontology", table: "catalog", sheet: "spreadsheets",
} as const;

export function AnswerSources({ receiptId, connectionId, onOpen }: {
  receiptId: string;
  connectionId: string;
  onOpen: (source: AnswerSource) => void;
}) {
  const { ready, allows } = useExperience();
  const ontology = ready && allows("ontology"), showSheets = ready && allows("spreadsheets");
  const [read, setRead] = useState<ReceiptSources | null>(null);
  const [failed, setFailed] = useState(false);
  const [sheets, setSheets] = useState<ReadonlyMap<string, { id: string; name: string }>>(new Map());
  const [entities, setEntities] = useState<readonly string[]>([]);
  const [all, setAll] = useState(false);
  useEffect(() => {
    let alive = true;
    setRead(null);
    setFailed(false);
    setAll(false);
    getReceiptSources(receiptId).then(async result => {
      if (!alive) return;
      if (result.connection_id && result.connection_id !== connectionId) {
        setFailed(true);
        return;
      }
      // Resolve each link once. A late ontology response must not change the
      // destination from a table to an object while someone is selecting it.
      const map = ontology && result.objects.length ? await getTypeMap(connectionId, result.schema_name).catch(() => null) : null;
      if (alive) {
        setEntities(map?.object_types.map(t => t.object_type) ?? []);
        setRead(result);
      }
    }).catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [receiptId, connectionId, ontology]);
  useEffect(() => {
    if (!showSheets || connectionId !== "sheets") return;
    let alive = true;
    listSheets().then(got => {
      if (!alive) return;
      const kept = got.sheets.flatMap(s => ("table" in s && s.table ? [[s.table.toLowerCase(), { id: s.id, name: s.name }] as const] : []));
      setSheets(new Map(kept));
    }).catch(() => { /* each table then opens as what it is on the ontology */ });
    return () => { alive = false; };
  }, [connectionId, showSheets]);
  const sources = useMemo(() => (ready && read ? answerSources(read, connectionId, sheets, entities)
    .filter(s => allows(sourceTools[s.kind])) : []), [ready, allows, read, connectionId, sheets, entities]);
  if (failed) return <p className="aug-fs-xs" data-testid="answer-sources-unread" style={{ margin: "6px 0 0", color: "var(--t3)" }}>What this answer stood on could not be read.</p>;
  if (!sources.length) return null;
  const objects = sources.filter(s => s.kind === "object" || s.kind === "sheet" || s.kind === "table");
  const held = sources.filter(s => s.kind === "metric" || s.kind === "definition" || s.kind === "document");
  const shown = [...held, ...(all ? objects : objects.slice(0, OBJECTS_SHOWN))];
  return (
    <div role="group" aria-label="What this answer stood on" data-testid="answer-sources" className="aug-fs-xs"
      style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 6, marginTop: 8, color: "var(--t3)" }}>
      <span>Sources</span>
      {shown.map(s => (
        <Button key={s.key} size="xs" variant="outline" data-testid="answer-source" data-kind={s.kind} title={s.title} onClick={() => onOpen(s)}
          style={{ maxWidth: 220 }}>
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{s.label}</span>
        </Button>
      ))}
      {objects.length > OBJECTS_SHOWN && (
        <Button size="xs" variant="ghost" aria-expanded={all} onClick={() => setAll(a => !a)}>{all ? "Fewer" : `${objects.length - OBJECTS_SHOWN} more`}</Button>
      )}
    </div>
  );
}

/** A table the ontology does not model: what it holds, from the connection's own schema. */
function TableSource({ connection, name, schemaName }: { connection: string; name: string; schemaName?: string }) {
  const { schema, loading, error } = useRichSchema(connection, schemaName);
  const bare = (name.split(".").pop() ?? name).toLowerCase();
  const table = schema?.tables.find(t => t.name.toLowerCase() === name.toLowerCase()) ?? schema?.tables.find(t => (t.name.split(".").pop() ?? t.name).toLowerCase() === bare);
  const said = (words: string) => <p className="aug-fs-sm" style={{ margin: 0, padding: 14, color: "var(--t2)" }}>{words}</p>;
  if (error) return said("This table's columns could not be read.");
  if (loading || !schema) return said("Reading the table…");
  if (!table) return said(`${name} is no longer on this connection.`);
  return (
    <div data-testid="source-table" style={{ flex: 1, minHeight: 0, overflowY: "auto", padding: 14 }}>
      <p className="aug-fs-sm" style={{ margin: "0 0 10px", color: "var(--t2)" }}>
        {table.columns.length === 1 ? "1 column" : `${table.columns.length} columns`}{table.row_count ? ` · ${table.row_count} rows` : ""}
      </p>
      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 6 }}>
        {withUniqueKeys(table.columns, c => c.name).map(([key, c]) => (
          <li key={key} className="aug-fs-sm" style={{ display: "flex", justifyContent: "space-between", gap: 12, minWidth: 0 }}>
            <span style={{ minWidth: 0, overflowWrap: "anywhere", color: "var(--t1)", fontFamily: "var(--font-mono)" }}>{c.name}</span>
            <span style={{ flexShrink: 0, color: "var(--t3)" }}>{c.type}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The source's own page, beside the conversation. It pushes the conversation over, and covers it only on a narrow screen. */
export function SourceBeside({ source, onClose, cover = false }: {
  source: AnswerSource; onClose: () => void;
  /** Over the conversation it was opened from, as in a panel too narrow to share: the Ask panel's way. */
  cover?: boolean;
}) {
  const narrow = useNarrowScreen();
  const { ready, allows } = useExperience();
  if (!ready || !allows(sourceTools[source.kind])) return null;
  return (
    <aside aria-label={`${source.label}, beside the conversation`} data-testid="source-beside"
      // the conversation | source split: the one rule kept, in --divide; the head parts by space (2026-11-20)
      style={{ display: "flex", flexDirection: "column", minHeight: 0, background: "var(--bg-1)", borderLeft: "1px solid var(--divide)",
        ...(cover ? { position: "absolute", inset: 0, zIndex: 30 } : narrow ? { position: "fixed", inset: 0, zIndex: 40 } : { flex: "0 0 clamp(380px, 46%, 820px)" }) }}>
      <div style={{ flex: "none", display: "flex", alignItems: "center", gap: 8, padding: "8px 10px 6px" }}>
        <span className="aug-fs-ui" title={source.label} style={{ flex: 1, minWidth: 0, color: "var(--t1)", fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{source.label}</span>
        <Button size="icon-sm" variant="ghost" aria-label="Close" title="Close" data-testid="source-beside-close" onClick={onClose}><Icon name="close" size={15} /></Button>
      </div>
      <SourceContent source={source} />
    </aside>
  );
}


/** The same permission check applies when a previously opened tab is reselected. */
export function SourceContent({source}:{source:AnswerSource}) {
  const {ready, allows} = useExperience();
  if (!ready || !allows(sourceTools[source.kind])) return <p>Source unavailable.</p>;
  return source.table
    ? <TableSource connection={source.table.connection} name={source.table.name} schemaName={source.table.schemaName} />
    : <iframe key={source.page} src={source.page} title={source.label}
        style={{ flex: 1, minHeight: 0, width: "100%", height:"100%", border: 0, background: "var(--bg-1)" }} />;
}

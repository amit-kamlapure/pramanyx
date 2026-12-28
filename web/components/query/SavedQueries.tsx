"use client";

import { Loading } from "@/components/ui/states";
import { useEffect, useState } from "react";
import { listSavedQueries, type SavedQuery } from "@/lib/api";
import { useOpenInQuery } from "@/lib/openInQuery";
import { formatDateTime } from "@/lib/format";
import { Page, MUTED, ROW } from "@/components/clarity/kit";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Button } from "@/components/ui/button";

type Props = {
  active: boolean;
  conn: string;
  connections: { id: string; name: string }[];
  onConnectionChange: (id:string) => void;
};

export function SavedQueries({active, conn, connections, onConnectionChange}: Props) {
  const open = useOpenInQuery();
  const [items, setItems] = useState<SavedQuery[]>();
  const [error, setError] = useState(false);
  const [retry, refresh] = useState(0);
  const [search, filter] = useState("");
  const [schema, setSchema] = useState("");
  const [id, select] = useState("");
  const source = connections.find(c => c.id === conn);
  const available = !!source;
  useEffect(() => {
    let current = true;
    setItems(undefined);
    setError(false);
    if (active && available) listSavedQueries(conn).then(rows => {
      if (current) setItems(rows.filter(q => q.connection_id === conn));
    }, () => { if (current) setError(true); });
    return () => { current = false; };
  }, [active, conn, available, retry]);
  const needle = search.trim().toLowerCase();
  const rows = items?.filter(q => q.connection_id === conn && (!schema || q.schema_name === schema)
    && [q.name,q.owner,q.schema_name,q.sql].some(x => x?.toLowerCase().includes(needle)));
  return <Page testId="saved-queries">
    <div style={{...ROW,flexWrap:"wrap",gap:8}}>
      <Input aria-label="Search saved queries" placeholder="Search by name, owner or SQL" value={search}
        onChange={e => filter(e.target.value)} style={{flex:"1 1 240px"}} />
      <SelectField aria-label="Connection" value={conn} onChange={e => onConnectionChange(e.target.value)}>
        {!source && <option value="">Choose connection</option>}
        {connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
      </SelectField>
      <SelectField aria-label="Schema" value={schema} onChange={e => setSchema(e.target.value)}>
        <option value="">All schemas</option>
        {[...new Set(items?.map(q => q.schema_name).filter(Boolean))].map(s => <option key={s}>{s}</option>)}
      </SelectField>
    </div>
    {!source ? <p>Choose a connection to see its queries.</p> : error ?
      <p role="alert">Couldn’t load saved queries. <Button onClick={() => refresh(v => v+1)}>Retry</Button></p>
      : !rows ? <Loading what="saved queries" /> : !rows.length ?
      <p style={MUTED}>{items?.length ? "No matches. Try another name or schema." : "No saved queries on this connection. Save a query in SQL Editor to find it here."}</p>
      : rows.map(q => <section key={q.id} style={{padding:"14px 0",borderBottom:"1px solid var(--card-edge)"}}>
        <div style={{...ROW,flexWrap:"wrap",gap:8}}>
          <div style={{flex:"1 1 250px",overflowWrap:"anywhere"}}>
            <strong>{q.name}</strong>
            <div className="aug-fs-sm" style={MUTED}>{source.name} · {q.schema_name || "Schema unspecified"} · {q.owner ? "Owner " + q.owner : "Owner unknown"} · Modified {formatDateTime(q.updated_at)}</div>
          </div>
          <Button variant="ghost" size="sm" aria-expanded={id===q.id} onClick={() => select(id===q.id?"":q.id)}>Preview</Button>
          <Button size="sm" disabled={!open || !q.sql.trim()} onClick={() => open?.({
            connId:conn, schemaName:q.schema_name || "", name:q.name, mode:"sql", sql:q.sql, paramDefs:q.param_defs,
          })}>Open draft</Button>
        </div>
        {id===q.id && <pre className="aug-fs-sm" style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere",maxHeight:280,overflow:"auto",padding:12,background:"var(--bg-2)"}}>{q.sql || "No SQL saved. Open this visual query in the builder."}</pre>}
      </section>)}
  </Page>;
}

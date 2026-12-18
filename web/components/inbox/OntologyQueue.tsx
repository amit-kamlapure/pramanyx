"use client";

import { useEffect, useState } from "react";

import { Card, Empty, ROW } from "@/components/clarity/kit";
import { ProposalsDrawer } from "@/components/OntologyPanel";
import { EntityTypeMap } from "@/components/ontology/EntityTypeMap";
import { PathImpact } from "@/components/ontology/PathImpact";
import { ReleaseStrip } from "@/components/ontology/ReleaseStrip";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Loading, ReadFailed } from "@/components/ui/states";
import { getCatalogTree, getOntology, type OntologyGraph } from "@/lib/api";
import { listOntologySchemas } from "@/lib/objectTypes";
import { defaultSchema } from "@/lib/schemaChoice";

type Connection = { id: string; name: string };
type Scope = { connection: string; schema: string; impact: boolean; version: number };

/** Only offer scopes this workspace can see. A link is a selection, never authority to fetch a connection. */
export function OntologyQueue({ workspaceId, connections, connection, onConnection, ...scope }: Scope & {
  workspaceId?: string; connections?: Connection[];
  onConnection: (id: string) => void; onSchema: (schema: string) => void;
}) {
  const [catalog, setCatalog] = useState<Connection[]>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (connections) return;
    let live = true;
    getCatalogTree(workspaceId).then(tree => {
      if (live) {
        setCatalog(tree.sections.flatMap(s => s.entries.map(c => ({ id: c.conn_id, name: c.name }))));
        setError("");
      }
    }).catch(e => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, [connections, workspaceId, retry, scope.version]);
  if (!connections && error) return <ReadFailed what="workspace connections" error={error}
    onRetry={() => { setError(""); setRetry(n => n + 1); }} />;
  if (!connections && !catalog) return <Loading what="workspace connections" />;
  const options = new Map((connections ?? catalog ?? []).map(c => [c.id, c.name]));
  const selected = connection || (options.size === 1 ? Array.from(options.keys())[0] : "");
  if (!options.size) return <Empty>No connections in this workspace.</Empty>;
  return (
    <Card label={scope.impact ? "Relationship impact" : "Ontology proposals"} testId="needs-ontology">
      <SelectField aria-label="Ontology connection" value={options.has(selected) ? selected : ""}
        onChange={e => onConnection(e.target.value)}>
        <option value="">Choose a connection</option>
        {Array.from(options, ([id, name]) => <option key={id} value={id}>{name}</option>)}
      </SelectField>
      {options.has(selected) ? <Schemas key={selected} connection={selected} {...scope} />
        : connection && <Empty>This connection is unavailable in this workspace.</Empty>}
    </Card>
  );
}

function Schemas({ connection, schema, onSchema, version, impact }: Scope & { onSchema: (name: string) => void }) {
  const [names, setNames] = useState<string[]>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let live = true;
    listOntologySchemas(connection).then(found => {
      if (live) { setNames([...new Set(found.filter(Boolean))]); setError(""); }
    }).catch(e => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, [connection, retry, version]);
  if (error) return <ReadFailed what="ontology schemas" error={error} onRetry={() => setRetry(n => n + 1)} />;
  if (!names) return <Loading what="ontology schemas" />;
  if (!names.length) return <Empty>No ontology schemas are available.</Empty>;
  // The catalog may include an unbuilt "default" placeholder alongside physical schemas.
  const preferred = names.filter(name => name !== "default");
  const selected = schema || defaultSchema(connection, preferred) || preferred[0] || names[0];
  return <>
    <SelectField aria-label="Ontology schema" value={names.includes(selected) ? selected : ""} onChange={e => onSchema(e.target.value)}>
      {!names.includes(selected) && <option value="">Choose a schema</option>}
      {names.map(name => <option key={name} value={name}>{name}</option>)}
    </SelectField>
    {names.includes(selected) ? <ScopeReview key={JSON.stringify([selected, version])} connection={connection}
      schema={selected} impact={impact} schemas={names} /> : <Empty>The requested schema is unavailable.</Empty>}
  </>;
}

/** Keep publication, impact acknowledgement, confirmation and refusal on their original controls. */
function ScopeReview({ connection, schema, impact, schemas }: Omit<Scope, "version"> & { schemas: string[] }) {
  const [revision, setRevision] = useState(0);
  const [release, setRelease] = useState(0);
  const [page, setPage] = useState<string | null>(null);
  const changed = () => setRelease(n => n + 1);
  return <>
    <div style={{ ...ROW, gap: 8, flexWrap: "wrap", marginTop: 8 }}>
      <ReleaseStrip connectionId={connection} schema={schema} version={release}
        onChanged={() => { setPage(null); setRevision(n => n + 1); }} />
    </div>
    {impact ? <Impact key={revision} connection={connection} schema={schema} schemas={schemas} /> : <>
      {page && <Button size="xs" variant="link" onClick={() => setPage(null)}>Back to proposals</Button>}
      <EntityTypeMap key={`explorer:${revision}`} connectionId={connection} schema={schema} view={page ? "register" : "review"}
        page={page} onPage={setPage} onReleaseChanged={changed} />
      {!page && <ProposalsDrawer key={`notes:${revision}`} connId={connection} schema={schema} onChanged={changed} />}
    </>}
  </>;
}

function Impact({ connection, schema, schemas }: { connection: string; schema: string; schemas: string[] }) {
  const [graph, setGraph] = useState<OntologyGraph>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let live = true;
    getOntology(connection, schema).then(g => { if (live) setGraph(g); })
      .catch(e => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, [connection, schema, retry]);
  if (error) return <ReadFailed what="ontology" error={error} onRetry={() => { setError(""); setRetry(n => n + 1); }} />;
  if (!graph) return <Loading what="ontology" />;
  return <PathImpact embedded connection={connection} schema={schema} graph={graph} schemas={schemas} />;
}

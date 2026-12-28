import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { getApiBase } from "@/lib/config";
import { countNoun, formatCount, formatTimestampWithOffset } from "@/lib/format";

type Row = { id: number; amount: number };
type Receipt = { operation: string; action: string; version: string; actor: string; at: string; total: number };
type Snapshot = {
  state: "empty" | "ready" | "held" | "pending"; reason: string;
  table: string; format: string; version: string; identity: string;
  rows: Row[]; history: Receipt[]; pending?: string | null;
};
type Change = {
  operation: string; action: "create" | "append" | "correct" | "restore" | "recover";
  expected: string; rows: Row[]; remove: number[]; restore: string;
};

const validName = /^[a-z][a-z0-9_]{0,39}$/;
const muted = { color: "var(--t2)" };

function parseChange(text: string, removals: string, current: Row[]) {
  const rows: Row[] = [];
  const remove: number[] = [];
  const existing = new Set(current.map(row => row.id));
  const seen = new Set<number>();
  let added = 0;
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    const pair = /^\s*(\d+)\s*,\s*([+-]?\d+)\s*$/.exec(line);
    if (!pair) return "Enter one ID and integer amount per line, separated by a comma.";
    const id = Number(pair[1]);
    const amount = Number(pair[2]);
    if (id < 1 || id > 1e9) return "IDs must be between 1 and 1,000,000,000.";
    if (Math.abs(amount) > 1e9) return "Amounts must be between −1,000,000,000 and 1,000,000,000.";
    if (seen.has(id)) return "Enter each ID only once.";
    seen.add(id);
    if (!existing.has(id)) added++;
    rows.push({ id, amount });
  }
  if (removals.trim()) {
    for (const token of removals.split(",")) {
      const id = Number(token);
      if (!/^\d+$/.test(token.trim()) || !existing.has(id)) return "Only existing IDs can be removed.";
      if (seen.has(id)) return "List each ID only once, either in Rows or in Remove IDs.";
      seen.add(id);
      remove.push(id);
    }
  }
  const size = current.length + added - remove.length;
  if (size < 1 || size > 500) return "Keep between 1 and 500 rows in the table.";
  return { rows, remove, append: added === rows.length && !remove.length };
}

function TableRows({ snapshot }: { snapshot: Snapshot }) {
  return <>
    <div role="status" className="flex flex-wrap gap-3">
      <span>{countNoun(snapshot.rows.length, "row")}</span>
      <strong>Total {formatCount(snapshot.rows.reduce((sum, row) => sum + row.amount, 0))}</strong>
    </div>
    <div style={{ maxHeight: 300, overflow: "auto" }}>
      <Table>
        <caption className="sr-only">Table rows</caption>
        <TableHeader><TableRow><TableHead>ID</TableHead><TableHead className="num">Amount</TableHead></TableRow></TableHeader>
        <TableBody>{snapshot.rows.map(row => <TableRow key={row.id}>
          <TableCell>{row.id}</TableCell><TableCell className="num">{formatCount(row.amount)}</TableCell>
        </TableRow>)}</TableBody>
      </Table>
    </div>
  </>;
}

function History({ history, version, busy, read }: {
  history: Receipt[]; version: string; busy: boolean; read: (version: string) => void;
}) {
  return <>
    <h2 className="font-semibold">Operation history</h2>
    <div style={{ overflow: "auto" }}>
      <Table>
        <caption className="sr-only">Operation history</caption>
        <TableHeader><TableRow>
          <TableHead>Version</TableHead><TableHead>Action</TableHead><TableHead className="num">Total</TableHead>
          <TableHead>Actor</TableHead><TableHead>Recorded</TableHead><TableHead>Operation ID</TableHead>
        </TableRow></TableHeader>
        <TableBody>{history.map(entry => <TableRow key={entry.operation}>
          <TableCell>{entry.version === version ? <span>Current · {version}</span>
            : <Button variant="ghost" disabled={busy} onClick={() => read(entry.version)}>Read version {entry.version}</Button>}
          </TableCell>
          <TableCell>{entry.action}</TableCell><TableCell className="num">{formatCount(entry.total)}</TableCell>
          <TableCell>{entry.actor}</TableCell><TableCell>{formatTimestampWithOffset(entry.at)}</TableCell>
          <TableCell><code>{entry.operation}</code></TableCell>
        </TableRow>)}</TableBody>
      </Table>
    </div>
  </>;
}

export function OwnedTables({ conn, busy, setBusy }: {
  conn: string; busy: boolean; setBusy: (value: boolean) => void;
}) {
  const [format, setFormat] = useState("iceberg");
  const [name, setName] = useState("");
  const [current, setCurrent] = useState<Snapshot>();
  const [preview, setPreview] = useState<Snapshot>();
  const [rows, setRows] = useState("");
  const [remove, setRemove] = useState("");
  const [error, setError] = useState("");
  const [operation, setOperation] = useState("");
  const [retry, setRetry] = useState<Change>();
  const url = getApiBase() + "/pipelines/" + encodeURIComponent(conn) + "/owned/" + format + "/" + name;
  const draft = rows.trim() || remove.trim() ? parseChange(rows, remove, current?.rows ?? []) : null;
  const change = typeof draft === "string" ? null : draft;
  const shown = preview ?? current;
  const canRestore = current?.state === "ready" && !current.pending && preview?.state === "ready"
    && !preview.pending && preview.identity === current.identity
    && preview.history[preview.history.length - 1]?.version === current.version;

  function clear() {
    setCurrent(undefined);
    setPreview(undefined);
    setRows("");
    setRemove("");
    setError("");
    setOperation("");
    setRetry(undefined);
  }

  async function request(version = "", body?: Change) {
    if (busy || !validName.test(name)) return;
    setBusy(true);
    setError("");
    setOperation(body?.operation ?? retry?.operation ?? "");
    try {
      const response = await fetch(url + (version ? "?version=" + encodeURIComponent(version) : ""), {
        cache: "no-store",
        ...(body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
      });
      if (!response.ok) {
        const detail = (await response.json().catch(() => null))?.detail;
        if (response.status >= 500 || response.status === 408) throw new Error();
        clear();
        setOperation(body?.operation ?? "");
        setError(typeof detail === "string" ? detail : "The request was refused. Check your access and reopen the table.");
        return;
      }
      const result: Snapshot = await response.json();
      if (result.table !== name || result.format !== format || (version && result.version !== version)) throw new Error();
      setRetry(undefined);
      if (!body) setOperation("");
      if (version) {
        // The preview is never the expected version for a write.
        setPreview(result);
      } else {
        setCurrent(result);
        setPreview(undefined);
        setRows("");
        setRemove("");
      }
    } catch {
      setCurrent(undefined);
      setPreview(undefined);
      if (body) setRetry(body);
      setError(body ? "The write could not be confirmed. Retry the same operation or reopen the table to check its status."
        : "Could not read the table. Open it again to retry.");
    } finally {
      setBusy(false);
    }
  }

  function write(action: Change["action"]) {
    if (!current || (action === "restore" && !canRestore)) return;
    const editing = action === "create" || action === "append" || action === "correct";
    const id = action === "recover" ? current.pending : crypto.randomUUID();
    if (!id || (editing && !change)) return;
    void request("", {
      action, operation: id, expected: current.version,
      rows: editing && change ? change.rows : [],
      remove: action === "correct" && change ? change.remove : [],
      restore: action === "restore" && preview ? preview.version : "",
    });
  }

  return <section className="grid gap-3 min-w-0" style={{ gridTemplateColumns: "minmax(0, 1fr)" }}>
    <div className="flex flex-wrap items-end gap-3">
      <div className="grid gap-2">
        <label htmlFor="owned-format">Format</label>
        <SelectField id="owned-format" aria-label="Format" disabled={busy} value={format}
          onChange={e => { clear(); setFormat(e.target.value); }}>
          <option value="iceberg">Iceberg</option>
          <option value="delta">Delta</option>
        </SelectField>
      </div>
      <div className="grid gap-2 flex-1">
        <label htmlFor="owned-name">Table name</label>
        <Input id="owned-name" value={name} disabled={busy} spellCheck={false} autoCapitalize="none" placeholder="test_orders"
          onChange={e => { clear(); setName(e.target.value); }} />
      </div>
      <Button variant={current || retry ? "secondary" : "default"} disabled={busy || !validName.test(name)} onClick={() => void request()}>Open table</Button>
    </div>
    {name && !validName.test(name) && <p role="alert">Start with a lowercase letter. Use up to 40 characters from a–z, 0–9 and underscore.</p>}
    {busy && <p role="status">{operation ? "Checking write…" : "Reading table…"}</p>}
    {error && <p role="alert">{error}</p>}
    {operation && operation !== shown?.pending && <p className="break-all">Operation ID {operation}</p>}
    {retry && <div className="flex flex-wrap items-center gap-2">
      <span>Retry {retry.action} on {format} · {name}</span>
      <Button disabled={busy} onClick={() => void request("", retry)}>Retry operation</Button>
    </div>}
    {shown && current && <>
      <p className="break-words">
        <strong>{shown.table}</strong> · {shown.format} · {preview ? "Historical version" : shown.state === "ready" ? "Current version" : "Last confirmed version"} {shown.version || "—"}
        {shown.identity && <> · Table identity <code>{shown.identity}</code></>}
      </p>
      {shown.reason && <p role={shown.state === "ready" ? "status" : "alert"}>{shown.reason}</p>}
      {shown.state === "ready" && <TableRows snapshot={shown} />}
      {preview ? <>
        {canRestore ? <p>Restoring writes these rows as a new version. Current version {current.version} stays in the history.</p>
          : <p role="alert">Restore is blocked. Go back to check the current version and any pending operation.</p>}
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" disabled={busy} onClick={() => void request()}>Back to current</Button>
          <Button disabled={busy || !canRestore} onClick={() => write("restore")}>Restore version</Button>
        </div>
      </> : current.pending ? <>
        <p className="break-all">Pending operation ID {current.pending}</p>
        <div><Button disabled={busy} onClick={() => write("recover")}>Recover operation</Button></div>
      </> : current.state === "held" || current.state === "pending" ? (
        <p>Editing is blocked. Reopen the table to check its status.</p>
      ) : <>
        {current.state === "empty" && <p>No table yet. Enter its first rows below.</p>}
        <label htmlFor="owned-rows">Rows</label>
        <Textarea id="owned-rows" rows={4} className="font-mono" spellCheck={false} disabled={busy} value={rows}
          placeholder={"1,10\n2,20"} onChange={e => setRows(e.target.value)} />
        <p style={muted}>Enter one ID,amount pair per line. Use unique IDs from 1 to 1,000,000,000 and whole amounts from −1,000,000,000 to 1,000,000,000. Keep 1 to 500 rows.</p>
        {current.state === "ready" && <>
          <label htmlFor="owned-remove">Remove IDs</label>
          <Input id="owned-remove" disabled={busy} value={remove} placeholder="Comma-separated IDs" onChange={e => setRemove(e.target.value)} />
          <p style={muted}>Append adds new IDs only. Correct adds or replaces rows and removes the listed IDs. Leave Rows blank to remove only.</p>
        </>}
        {typeof draft === "string" && <p role="alert">{draft}</p>}
        <div className="flex flex-wrap gap-2">
          {current.state === "empty" ? <Button disabled={busy || !change} onClick={() => write("create")}>Create table</Button>
            : <>
              <Button disabled={busy || !change?.append} onClick={() => write("append")}>Append rows</Button>
              <Button variant="secondary" disabled={busy || !change} onClick={() => write("correct")}>Correct rows</Button>
            </>}
        </div>
      </>}
      {!preview && current.history.length > 0 && <History history={current.history} version={current.version}
        busy={busy} read={version => void request(version)} />}
    </>}
  </section>;
}

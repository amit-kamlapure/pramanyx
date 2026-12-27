import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import type { components } from "@/lib/api.gen";
import { getApiBase } from "@/lib/config";
import { countNoun, formatCount } from "@/lib/format";
import { request, suggestedFormat } from "./IncrementalPipeline";

type Source = { catalog: string; table: string; columns: string[] };
type Result = components["schemas"]["LakeResult"];

function example(table: string, count = false) {
  const name = table.split(".").map(part => '"' + part + '"').join(".");
  return "SELECT " + (count ? 'COUNT(*) AS "row_count"' : "*") + "\nFROM " + name;
}

export function LakehouseSql({ conn, busy, setBusy }: {
  conn: string; busy: boolean; setBusy: (value: boolean) => void;
}) {
  const base = getApiBase() + "/pipelines/" + encodeURIComponent(conn) + "/lakehouse";
  const [sources, setSources] = useState<Source[]>([]);
  const [table, setTable] = useState("");
  const [format, setFormat] = useState("");
  const [version, setVersion] = useState("");
  const versionLabel = format === "iceberg" ? "Snapshot ID" : "Version";
  const validVersion = !version || (/^(0|[1-9][0-9]{0,18})$/.test(version) &&
    (version.length < 19 || version <= "9223372036854775807"));
  const [limit, setLimit] = useState("100");
  const [sql, setSql] = useState("");
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState<{ table: string; sql: string; format: string; catalog?: string }>();
  const [loading, setLoading] = useState(true);
  const selected = sources.find(s => s.table === table);
  const valid = Number.isInteger(Number(limit)) && Number(limit) >= 1 && Number(limit) <= 500;

  function edit(next: string) {
    setSql(next);
    setResult(undefined);
    setError("");
  }

  useEffect(() => {
    let live = true;
    request<Source[]>(base + "/tables").then(items => {
      if (!live) return;
      setSources(items);
      if (items.length) {
        const previous = refresh && items.find(s => s.table === refresh.table);
        const next = previous ?? items[0];
        setTable(next.table);
        if (!previous || previous.catalog !== refresh?.catalog) setVersion("");
        setFormat(previous && refresh ? refresh.format : suggestedFormat(next.catalog));
        edit(previous && refresh ? refresh.sql : example(next.table));
      } else setError("No readable base tables in the configured catalog and schema.");
    }).catch(e => { if (live) setError(e.message); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [base, refresh]);

  async function run() {
    setBusy(true);
    edit(sql);
    try {
      setResult(await request<Result>(base + "/query", {
        conn_id: conn, table, format, sql, limit: Number(limit), version: version || null,
      }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "The remote query did not complete.");
    } finally { setBusy(false); }
  }

  return <section aria-label="Trino query" className="grid gap-4 min-w-0">
    <div className="flex items-center gap-3 flex-wrap justify-between">
      <h2 className="text-lg font-semibold">Trino{selected && " · " + selected.catalog}</h2>
      <Button variant="secondary" disabled={loading || busy} onClick={() => {
        setLoading(true);
        setSources([]);
        setResult(undefined);
        setError("");
        setRefresh({ table, sql, format, catalog: selected?.catalog });
      }}>Refresh tables</Button>
    </div>
    {loading && <p role="status">Reading the registered Trino schema…</p>}
    {selected && <>
      <div className="grid gap-3" style={{ gridTemplateColumns: "repeat(auto-fit,minmax(160px,1fr))" }}>
        <label className="grid gap-2">Table format
          <SelectField disabled={busy} aria-label="Table format" value={format} onChange={e => { setFormat(e.target.value); setVersion(""); edit(sql); }}>
            {!format && <option value="" disabled>Choose format</option>}
            <option value="delta">Delta Lake</option><option value="iceberg">Apache Iceberg</option>
          </SelectField>
        </label>
        <label className="grid gap-2">Table
          <SelectField disabled={busy} aria-label="Lakehouse table" value={table}
            onChange={e => { setTable(e.target.value); setVersion(""); edit(example(e.target.value)); }}>
            {sources.map(s => <option key={s.table} value={s.table}>{s.table}</option>)}
          </SelectField>
        </label>
        <label className="grid gap-2">{versionLabel}
          <Input aria-label={versionLabel} inputMode="numeric" autoComplete="off" spellCheck={false}
            aria-invalid={!validVersion} placeholder="Latest or specified in SQL" disabled={busy}
            className="font-mono" value={version}
            onChange={e => { setVersion(e.target.value.trim()); edit(sql); }} />
        </label>
        <label className="grid gap-2">Row limit
          <Input type="number" min="1" max="500" disabled={busy} value={limit} onChange={e => { setLimit(e.target.value); edit(sql); }} />
        </label>
      </div>
      <details><summary>Columns · {formatCount(selected.columns.length)}</summary>
        <p className="my-2 break-words">{selected.columns.join(" · ")}</p>
      </details>
      <div className="flex items-center gap-2 flex-wrap">
        <label className="font-semibold flex-1" htmlFor="lake-query">SQL</label>
        <Button variant="ghost" disabled={busy} onClick={() => edit(example(table))}>Preview query</Button>
        <Button variant="ghost" disabled={busy} onClick={() => edit(example(table, true))}>Count query</Button>
      </div>
      <Textarea id="lake-query" value={sql} disabled={busy} maxLength={8000} rows={6}
        className="font-mono" spellCheck={false} onChange={e => edit(e.target.value)} />
      <p style={{ color: "var(--t2)" }}>The source owner manages writes and retention. Trino may scan the full table even with a row limit.
        {format === "delta" && " Earlier versions require an extra scan of one column to check file availability."}</p>
      {!validVersion && <p role="alert">Enter a whole number from 0 to 9223372036854775807 without leading zeros.</p>}
      {!valid && <p role="alert">Choose a whole number between 1 and 500.</p>}
      <div><Button disabled={busy || !format || !sql.trim() || !valid || !validVersion} onClick={() => void run()}>
        {busy ? "Checking format and running…" : "Run on Trino"}
      </Button></div>
    </>}
    {error && <p role="alert">{error}</p>}
    {result && <>
      <div className="flex items-center gap-2 flex-wrap">
        <p role="status" className="break-words min-w-0">{result.catalog}.{result.table} · {versionLabel} <code>{result.version}</code> · {countNoun(result.rows.length, "row")} · {formatCount(result.elapsed_ms)} ms
          {result.limited && " · More rows available beyond the limit"}</p>
        {!version && <Button variant="secondary" disabled={busy} onClick={() => setVersion(result.version)}>
          {format === "delta" ? "Pin version" : "Pin snapshot"}
        </Button>}
        {version && <Button variant="ghost" disabled={busy} onClick={() => { setVersion(""); edit(sql); }}>
          {format === "delta" ? "Clear version" : "Clear snapshot"}
        </Button>}
      </div>
      <div style={{ maxHeight: 400, overflow: "auto" }}>
        <Table>
          <TableHeader><TableRow>{result.columns.map((name, i) => <TableHead key={i}>{name}</TableHead>)}</TableRow></TableHeader>
          <TableBody>{result.rows.map((row, i) => <TableRow key={i}>{row.map((cell, j) => <TableCell key={j}>{cell}</TableCell>)}</TableRow>)}</TableBody>
        </Table>
      </div>
      <details><summary>Submitted SQL</summary><pre className="whitespace-pre-wrap break-words">{result.sql}</pre></details>
    </>}
  </section>;
}

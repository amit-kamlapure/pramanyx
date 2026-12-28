import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { getRelatedJoins, getTableColumns } from "@/lib/api";
import { reviewSchema, type ImpactReport } from "@/lib/schemaImpact";
import { formatCount, formatTimestamp } from "@/lib/format";

type Path = { column: string; open: string[] };
type Source = { conn: string; table: string };

async function joinPaths({ conn, table }: Source): Promise<Path[]> {
  const [schema, name] = table.split(".");
  const columns = await getTableColumns(conn, name, schema);
  if (!columns.length) throw new Error();
  const paths: Path[] = [];
  for (const { name: column } of columns.filter(c => /(?:^|_)id$/i.test(c.name))) {
    const result = await getRelatedJoins(conn, name, column, schema);
    if (result.join_map || result.column !== column || result.table !== name) throw new Error();
    paths.push({ column, open: result.joins.filter(j => j.openable || j.match === "declared")
      .map(j => j.other_table + "." + j.other_column) });
  }
  return paths;
}

const validName = /^[a-z_][a-z_0-9]{0,127}$/i;

export function SchemaImpact(source: Source) {
  return <Review key={JSON.stringify([source.conn, source.table])} {...source} />;
}

function Review({ conn, table }: Source) {
  const [field, setField] = useState("");
  const [next, setNext] = useState("");
  const [report, show] = useState<ImpactReport>();
  const [paths, setPaths] = useState<Path[]>();
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [renewed, setRenewed] = useState(false);
  const change = { table, field: field.trim(), replacement: next.trim() || undefined };
  const same = Boolean(next.trim() && field.trim().toLowerCase() === next.trim().toLowerCase());
  const ready = change.replacement && report?.present && !report.collision;
  const consumers = report?.consumers ?? [];
  const questions = consumers.filter(row => row.kind === "Saved query" && row.level !== "unknown");

  function clear() {
    show(undefined);
    fail("");
    setRenewed(false);
  }

  async function review(action: "preview" | "acknowledge" | "regenerate" | "exception", consumer = "") {
    wait(true);
    fail("");
    setRenewed(false);
    try {
      if (action === "preview") {
        show(undefined);
        const [result, joins] = await Promise.all([
          reviewSchema(conn, change, { action }),
          joinPaths({ conn, table }).catch(() => undefined),
        ]);
        show(result);
        setPaths(joins);
      } else if (report) {
        const revision = report.revision;
        show(await reviewSchema(conn, change, action === "acknowledge"
          ? { action, consumer, revision } : { action, revision }));
        setRenewed(action === "regenerate");
      }
    } catch (e) {
      show(undefined);
      fail(e instanceof Error ? e.message : "Check impact again.");
    } finally {
      wait(false);
    }
  }

  return <details>
    <summary className="cursor-pointer">Review schema changes</summary>
    <div className="grid gap-3 mt-3">
      <p>Check a field or preview a rename on {table}. This review leaves the source unchanged and sends no messages.</p>
      <div className="flex flex-wrap items-end gap-2">
        <label className="grid gap-2">Previous field
          <Input value={field} disabled={busy} maxLength={128}
            onChange={e => { setField(e.target.value); clear(); }} />
        </label>
        <label className="grid gap-2">New field (optional)
          <Input value={next} disabled={busy} maxLength={128}
            onChange={e => { setNext(e.target.value); clear(); }} />
        </label>
        <Button variant="secondary" disabled={busy || !validName.test(change.field) || same ||
          Boolean(change.replacement && !validName.test(change.replacement))} onClick={() => review("preview")}>
          {busy ? "Checking…" : change.replacement ? "Preview rename" : "Check impact"}
        </Button>
      </div>
      {same && <p role="alert">Choose a different field name.</p>}
      {error && <p role="alert">{error}</p>}
      {report && <section aria-label="Schema impact" className="grid gap-3">
        <strong>{change.field} {report.present ? "present in" : "missing from"} {table}</strong>
        {change.replacement && <p>{change.field} → {change.replacement} · {!report.present
          ? "After restoring the previous field, preview again and regenerate the review."
          : report.collision ? "The new field already exists. Choose another name."
          : report.acknowledged ? "Owners acknowledged all listed consumers."
          : "Owner acknowledgements are optional."}</p>}
        <p>Only visible definitions and saved answers are checked. Verified links come from field references in definitions or receipts.
          Private work by others and external consumers may be missing.</p>
        {report.unresolved && <div className="grid gap-2">
          <p role="alert">Some dependencies could not be verified. The change can still proceed.</p>
          {report.warning_log_failed && <p role="alert">The warning could not be logged.</p>}
          {report.exception_at && <p role="status">Exception recorded for this review on {formatTimestamp(report.exception_at)}.</p>}
          {report.can_record_exception && <div>
            <Button variant="secondary" disabled={busy} onClick={() => review("exception")}>Record exception</Button>
            <p className="aug-fs-sm">This adds an audit entry. Dependencies stay unresolved.</p>
          </div>}
        </div>}
        {report.warnings.map(warning => <p key={warning} role="alert">{warning}</p>)}
        {!consumers.length && <p>No matching consumers found in the items checked.</p>}
        {!change.replacement && <>
          <h3>Affected questions ({formatCount(questions.length)})</h3>
          <ul>{questions.map(q => <li key={q.id}>{q.name}</li>)}</ul>
        </>}
        {(["verified", "inferred", "unknown"] as const).map(level => {
          const rows = consumers.filter(row => row.level === level);
          if (!rows.length) return null;
          return <div key={level} className="grid gap-2">
            <h3 className="font-semibold">{level === "verified" ? "Verified" : level === "inferred" ? "Inferred" : "Unknown"} ({formatCount(rows.length)})</h3>
            <ul className="grid gap-2">{rows.map(row => <li key={row.id} className="flex flex-wrap items-center gap-2">
              <div className="flex-1 min-w-0 break-words">
                <strong>{row.name}</strong> · {row.kind}
                <p>{row.reason} {row.acknowledged_at ? "Owner acknowledged." : row.owner === "you" ? "You own this item."
                  : row.owner === "other" ? "Owned by someone else." : "Owner unknown."}</p>
              </div>
              {ready && row.can_acknowledge && !row.acknowledged_at && <Button variant="secondary" disabled={busy}
                aria-label={"Acknowledge " + row.name} onClick={() => review("acknowledge", row.id)}>Acknowledge</Button>}
            </li>)}</ul>
          </div>;
        })}
        <h3>Declared or openable catalog joins</h3>
        {!paths ? <p role="alert">Catalog joins could not be checked. Review ID fields separately.</p>
          : !paths.length ? <p>No fields named id or ending in _id found.</p>
          : <ul>{paths.map(p => <li key={p.column}>{p.column} · {p.open.join(", ") || "None"}</li>)}</ul>}
        {ready && <div className="grid gap-2">
          <p>After restoring the original schema, start a new review. Previous acknowledgements and exceptions apply only to the earlier review.</p>
          <div><Button variant="secondary" disabled={busy} onClick={() => review("regenerate")}>
            Regenerate after rollback
          </Button></div>
          {renewed && <p role="status">Impact regenerated. Previous acknowledgements no longer apply.</p>}
        </div>}
      </section>}
    </div>
  </details>;
}

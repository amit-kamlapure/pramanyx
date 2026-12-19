import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { request, type Book, type Library } from "@/components/notebooks/model";
import { getRelatedJoins, getTableColumns } from "@/lib/api";

type Impact = {
  removed: boolean;
  questions: string[];
  paths: { column: string; open: string[] }[];
};

// Read only the operator's visible notebooks. Match identifiers in the same
// cell, never execute the question or infer a replacement from value overlap.
export function SchemaImpact({ conn, table }: { conn: string; table: string }) {
  const [field, setField] = useState("");
  const [report, show] = useState<Impact>();
  const [busy, wait] = useState(false);
  const [error, fail] = useState(false);
  async function review() {
    wait(true);
    show(undefined);
    fail(false);
    try {
      const [schema, name] = table.split(".");
      const columns = await getTableColumns(conn, name, schema);
      if (!columns.length) throw new Error();
      const library = await request<Library>(conn);
      const questions: string[] = [];
      for (const summary of library.books) {
        const book = await request<Book>(conn, "/" + encodeURIComponent(summary.id));
        book.document.cells.forEach((cell, index) => {
          if (cell.kind !== "sql") return;
          const tokens: string[] = cell.source.toLowerCase().match(/[a-z_][a-z_0-9]*/g) ?? [];
          if (tokens.includes(name.toLowerCase()) && tokens.includes(field.trim().toLowerCase())) {
            questions.push(book.title + " · v" + book.revision + " · cell " + (index + 1));
          }
        });
      }
      const paths: Impact["paths"] = [];
      for (const { name: column } of columns.filter(c => /_id$/i.test(c.name))) {
        const result = await getRelatedJoins(conn, name, column, schema);
        if (result.join_map || result.column !== column || result.table !== name) throw new Error();
        paths.push({ column, open: result.joins.filter(j => j.openable || j.match === "declared")
          .map(j => j.other_table + "." + j.other_column) });
      }
      show({ questions, paths, removed: !columns.some(c => c.name.toLowerCase() === field.trim().toLowerCase()) });
    } catch {
      fail(true);
    } finally {
      wait(false);
    }
  }
  return <details>
    <summary className="cursor-pointer">Review schema changes</summary>
    <div className="grid gap-2 mt-3">
      <p>Find saved SQL cells mentioning this table and field. Includes text matches in comments. Review ID fields before changing a join.</p>
      <div className="flex gap-2">
        <Input aria-label="Previous field" placeholder="Previous field" value={field} disabled={busy}
          onChange={e => { setField(e.target.value); show(undefined); fail(false); }} />
        <Button variant="secondary" disabled={busy || !/^[a-z_]\w*$/i.test(field.trim())} onClick={review}>
          {busy ? "Checking…" : "Check impact"}
        </Button>
      </div>
      {error && <p role="alert">Could not check all notebooks and catalog joins. Refresh and try again.</p>}
      {report && <section aria-label="Schema impact" className="grid gap-2">
        <strong>{field.trim()} {report.removed ? "missing from" : "present in"} {table}</strong>
        <h3>Affected questions ({report.questions.length})</h3>
        <ul>{report.questions.map((q, i) => <li key={i}>{q}</li>)}</ul>
        <h3>Declared or openable catalog joins</h3>
        <ul>{report.paths.map(p => <li key={p.column}>{p.column} · {p.open.join(", ") || "None"}</li>)}</ul>
      </section>}
    </div>
  </details>;
}

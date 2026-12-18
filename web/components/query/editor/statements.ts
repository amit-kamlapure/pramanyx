import type { SQLDialect } from "@codemirror/lang-sql";
import type { StatementRange } from "@/lib/query/parserClient";

/** Use the editor dialect's tokens so the label and the run always use the same
 * revision, even when the diagnostics worker is busy. Only delimiter tokens split
 * statements. Keep interior comments, but leave surrounding notes in the editor. */
export function sqlStatements(sql: string, dialect: SQLDialect, offset = 0): StatementRange[] {
  const ranges: StatementRange[] = [];
  let from = -1;
  let to = 0;
  function finish() {
    if (from >= 0) {
      ranges.push({ from: offset + from, to: offset + to, text: sql.slice(from, to) });
      from = -1;
    }
  }
  dialect.language.parser.parse(sql).iterate({
    enter(node) {
      if (node.name === "LineComment" || node.name === "BlockComment") return false;
      if (node.name === ";") { finish(); return false; }
      if (node.from === node.to || node.node.firstChild) return;
      if (from < 0) from = node.from;
      to = node.to;
    },
  });
  finish();
  return ranges;
}

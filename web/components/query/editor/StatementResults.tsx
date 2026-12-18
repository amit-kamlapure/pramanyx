import { useEffect, useRef } from "react";
import { Button } from "@/components/ui/button";
import { countNoun, formatCount } from "@/lib/format";
import type { SqlRun } from "./useSqlRun";

export function StatementResults({ run, edited, select, show }: {
  run: SqlRun;
  edited: boolean;
  select: () => void;
  show: (index: number) => void;
}) {
  const { statements, results, stopped, index } = run;
  const successful = stopped?.index ?? statements.length;
  const active = index === -1 ? stopped?.index : index;
  const source = active == null || index >= successful ? undefined : statements[active];
  const buttons = useRef<HTMLDivElement>(null);
  useEffect(() => {
    buttons.current?.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [active, index]);
  const batch = statements.length > 1 || results.length > successful;
  const skipped = stopped ? statements.length - stopped.index - 1 : 0;
  const sql = source?.text ?? results[index]?.sql;
  return (
    <div className="aug-fs-xs" style={{ display: "flex", alignItems: "center", gap: 8, padding: "5px 12px",
      flexShrink: 0, background: "var(--bg-2)", color: "var(--t2)", flexWrap: "wrap" }}>
      {batch && (
        <div ref={buttons} role="group" aria-label="Statement results"
          style={{ display: "flex", gap: 4, overflowX: "auto", maxWidth: "100%" }}>
          {statements.map((statement, i) => {
            const stop = i === stopped?.index;
            const result = results[i];
            if (!stop && (!result || (stopped && i > stopped.index))) return null;
            return (
              <Button key={statement.from} size="xs" variant={active === i && index < successful ? "secondary" : "ghost"}
                aria-pressed={active === i && index < successful} title={statement.text}
                style={{ flexShrink: 0, color: stop ? "var(--amb4)" : undefined }}
                onClick={() => show(stop ? -1 : i)}>
                {formatCount(i + 1)} · {stop ? stopped.cancelled ? "Cancelled" : "Failed" :
                  countNoun(result.row_count, "row") + (result.truncated ? "+" : "")}
              </Button>
            );
          })}
          {results.slice(successful).map((related, i) => (
            <Button key={`related-${i}`} size="xs" variant={index === successful + i ? "secondary" : "ghost"}
              aria-pressed={index === successful + i} title={related.sql} style={{ flexShrink: 0 }}
              onClick={() => show(successful + i)}>
              {related.label || "Related rows"} · {countNoun(related.row_count, "row")}
            </Button>
          ))}
        </div>
      )}
      {!!skipped && <span style={{ color: "var(--amb4)" }}>{formatCount(skipped)} skipped</span>}
      {!!run.startedAt && results.length < statements.length && (
        <span role="status">Running {formatCount(results.length + 1)} of {formatCount(statements.length)}</span>
      )}
      {sql && <span className="aug-mono" title={sql} style={{ flex: "1 1 140px", whiteSpace: "nowrap",
        overflow: "hidden", textOverflow: "ellipsis" }}>{sql}</span>}
      {edited ? <span style={{ color: "var(--amb4)" }}>SQL edited since run</span> : source && (
        <Button size="xs" variant="ghost" onClick={select}>
          Select SQL · Ln {formatCount(run.document.slice(0, source.from).split("\n").length)}
        </Button>
      )}
    </div>
  );
}

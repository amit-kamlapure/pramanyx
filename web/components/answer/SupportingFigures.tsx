import type { SupportTable } from "@/lib/supportingFigures";

export function SupportingFigures({ tables }: { tables: SupportTable[] }) {
  return (
    <div className="flex min-w-0 flex-col gap-3" data-testid="supporting-figures">
      {tables.map(({ headers, rows, summaryColumn }, index) => (
        <div key={index} className="overflow-x-auto">
          <table aria-label={headers.join(" · ")} className="aug-text-ui w-full text-right tabular-nums">
            <thead className="text-zinc-400">
              <tr>{headers.map((title, i) => (
                <th key={i} scope="col" className="py-1.5 pl-3 first:pl-0 first:text-left font-medium"
                    style={{ overflowWrap: "anywhere" }}>{title}</th>
              ))}</tr>
            </thead>
            <tbody>{rows.map(([label, ...cells], i) => (
              <tr key={i} style={{ borderTop: "1px solid var(--divide)" }}>
                <th scope="row" className="text-left py-1.5 font-normal">{label}</th>
                {cells.map((cell, j) => <td key={j} className="pl-3 whitespace-nowrap">
                  {j + 1 === summaryColumn ? <strong>{cell}</strong> : cell}
                </td>)}
              </tr>
            ))}</tbody>
          </table>
        </div>
      ))}
    </div>
  );
}

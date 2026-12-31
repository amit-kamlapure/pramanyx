import { formatTableNumber, pct } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";
import type { periodComparison } from "@/lib/periodComparison";

type Comparison = NonNullable<ReturnType<typeof periodComparison>>;

function signed(n: number) {
  return (n > 0 ? "+" : n < 0 ? "−" : "") + formatTableNumber(Math.abs(n));
}

function relative({ before, change }: { before: number; change: number }) {
  if (!before) return "—";
  const magnitude = Math.abs(change / before);
  if (change && magnitude < 0.0005) return change > 0 ? "<+0.1%" : ">−0.1%";
  return (change > 0 ? "+" : change < 0 ? "−" : "") + pct(magnitude, 1);
}

export function PeriodComparison({ data }: { data: Comparison }) {
  const [from, to] = data.labels;
  if (data.kind === "ranges") {
    const { pair, days, ranges } = data;
    return (
      <div className="aug-text-ui tabular-nums">
        <div className="font-medium">Matched periods · {days} calendar {days === 1 ? "day" : "days"} each · {data.metric}</div>
        {data.labels.map((q, i) => (
          <div key={q} className="flex items-baseline gap-3 py-1">
            <span>{q}</span>
            <span className="text-zinc-400">{ranges[i]}</span>
            <span className="ml-auto">{formatTableNumber(i ? pair.after : pair.before)}</span>
          </div>
        ))}
        <div className="flex justify-between gap-2 py-2 font-medium" style={{ borderTop: "1px solid var(--divide)" }}>
          <span>{to} vs {from}</span>
          <span>{signed(pair.change)}{pair.before > 0 && " (" + relative(pair) + ")"}</span>
        </div>
      </div>
    );
  }
  const { pairs, total } = data;
  return (
    <div style={{ overflowX: "auto" }}>
      <table className="aug-text-ui w-full text-right tabular-nums whitespace-nowrap">
        <caption className="text-left pb-2">
          <strong>{from} to {to} · {data.metric}</strong>
          <span className="ml-2">{signed(total.change)}{total.before > 0 && " (" + relative(total) + ")"}</span>
        </caption>
        <thead className="text-zinc-400">
          <tr>
            <th scope="col" className="text-left font-normal capitalize">{data.dimension}</th>
            <th scope="col" className="pl-2 font-normal">{from}</th>
            <th scope="col" className="pl-2 font-normal">{to}</th>
            <th scope="col" className="pl-2 font-normal">Change</th>
            <th scope="col" className="pl-2 font-normal">Change %</th>
          </tr>
        </thead>
        <tbody>{withUniqueKeys([...pairs, total], p => p.name).map(([key, p]) => {
          return (
            <tr key={key} className={p === total ? "font-semibold" : ""} style={{ borderTop: "1px solid var(--divide)" }}>
              <th scope="row" className="text-left py-2" style={{ fontWeight: "inherit" }}>{p.name}</th>
              <td className="pl-2">{formatTableNumber(p.before)}</td>
              <td className="pl-2">{formatTableNumber(p.after)}</td>
              <td className="pl-2">{signed(p.change)}</td>
              <td className="pl-2">{relative(p)}</td>
            </tr>
          );
        })}</tbody>
      </table>
    </div>
  );
}

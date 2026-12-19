"use client";

import { Fragment, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { FormDialog } from "@/components/ui/dialog";
import { formatPreciseNumber } from "@/lib/format";

const fields = ["Units shipped", "Units returned", "Unit price", "Cost per kept unit", "Shipping per unit", "Handling per return", "Campaign spend"];
const columns = ["Baseline", "Proposal"];
const empty = () => fields.map(() => "");
const money = (cents: number) => formatPreciseNumber(cents / 100, {minimumFractionDigits: 2, maximumFractionDigits: 2});

// Bound inputs so products, signed differences and sums remain exact integer cents.
function read(values: string[]) {
  const [units, returns, price, cost, shipping, handling, spend] = values.map((raw, i) => {
    const v = raw.trim();
    if (i < 2) return /^\d{1,7}$/.test(v) ? Number(v) : NaN;
    if (!/^\d{1,5}(\.\d{1,2})?$/.test(v) && !(i === 6 && /^\d{1,10}(\.\d{1,2})?$/.test(v))) return NaN;
    const [whole, fraction = ""] = v.split(".");
    return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  });
  const kept = units - returns;
  const margin = kept * (price - cost) - units * shipping - returns * handling - spend;
  return {units, returns, price, cost, shipping, handling, spend, kept, margin};
}

export function MarginScenario({question}: {question: string}) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState(() => [empty(), empty()]);
  const [a, b] = rows.map(read);
  const incomplete = rows.some(row => row.some(x => !x.trim()));
  const invalid = [a, b].some(x => x.returns > x.units) ? "Returns cannot exceed units shipped."
    : incomplete ? "" : ![a, b].every(x => Number.isSafeInteger(x.margin))
    ? "Use whole units and nonnegative amounts with up to two decimals. Check the input limits below." : "";
  const effects: [string, number][] = [
    ["Volume", (b.units - a.units) * (a.price - a.cost - a.shipping)],
    ["Returns", (a.returns - b.returns) * (a.price - a.cost + a.handling)],
    ["Price", (b.price - a.price) * b.kept],
    ["Unit costs", (a.cost - b.cost) * b.kept + (a.shipping - b.shipping) * b.units + (a.handling - b.handling) * b.returns],
    ["Campaign spend", a.spend - b.spend],
  ];
  return <>
    <Button size="xs" variant="outline" aria-haspopup="dialog" onClick={() => setOpen(true)}>Compare margins</Button>
    <FormDialog open={open} onOpenChange={setOpen} title="Compare margins" width={640}
      description="What-if only · Use one currency and period. Nothing is saved to the decision.">
      <p className="aug-fs-sm mb-3">{question}</p>
      <div className="grid gap-2 items-center aug-fs-sm" style={{gridTemplateColumns:"1.35fr minmax(0,1fr) minmax(0,1fr)"}}>
        <span>Assumptions</span>{columns.map(c => <strong key={c}>{c}</strong>)}
        {fields.map((label,i) => <Fragment key={label}>
          <span>{label}</span>
          {columns.map((name,j) => <Input key={name} aria-label={name+" "+label} inputMode={i<2?"numeric":"decimal"}
            value={rows[j][i]} onChange={e => {
              const v = e.currentTarget.value;
              setRows(old => old.map((row,k) => j===k ? row.map((val,l) => l===i ? v : val) : row));
            }} />)}
        </Fragment>)}
      </div>
      <div className="flex flex-wrap gap-2 my-3">
        <Button size="xs" variant="secondary" onClick={() => setRows([rows[0], [...rows[0]]])}>Copy baseline</Button>
        <Button size="xs" variant="ghost" onClick={() => setRows([empty(), empty()])}>Clear assumptions</Button>
      </div>
      {invalid ? <p role="alert">{invalid}</p> : incomplete ? <p style={{color:"var(--t2)"}}>Enter all assumptions, including zero costs.</p> :
        <section aria-label="Margin comparison" aria-live="polite" className="grid gap-2 aug-fs-sm">
          <div>Contribution margin · {money(a.margin)} → {money(b.margin)}</div>
          <strong>Change · {money(b.margin-a.margin)}</strong>
          <dl>{effects.map(([label,value]) => <div className="flex justify-between" key={label}><dt>{label}</dt><dd>{money(value)}</dd></div>)}</dl>
        </section>}
      <details className="aug-fs-xs mt-3" style={{color:"var(--t2)"}}>
        <summary>Calculation and limits</summary>
        Revenue and product cost apply to kept units. Shipping applies to every unit sent. Returns receive a full refund and incur handling.
        Volume and returns use baseline rates. Rate changes use proposed quantities. These assumptions cannot establish causality.
        Use up to 7 digits for units, 5 before the decimal for rates and 10 for spend.
      </details>
    </FormDialog>
  </>;
}

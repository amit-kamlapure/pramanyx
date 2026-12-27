"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";

type PromiseLine = { id: string; units: number };
type Location = {
  id: string; kind: string; sku: string; unit: string;
  balance: number | null; balance_field: string | null;
  eligible: boolean; replenishes: string | null;
  currency: string; unit_cost: string; promises: PromiseLine[];
};
type Side = {
  location: Location; before: number; after: number;
  affected: (PromiseLine & { short_before: number; short_after: number })[];
};
type Move = { origin: string; destination: string; units: number };
type Scenario = { request: Move; cost: string; currency: string; origin: Side; destination: Side };
type Preview = { scenario: Scenario; preview_token: string; revision: number };
export type Inventory = {
  stock: Location[];
  transfers: { revision: number; scenario: Scenario }[];
};
const grid = "grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(min(155px,100%),1fr))]";
const row = "flex flex-wrap items-center gap-3";
const field = "grid gap-1 text-xs text-[var(--t2)]";

function Impact({ data }: { data: Scenario }) {
  return <div className="grid gap-2">
    <strong>{data.request.units} {data.origin.location.unit} · {data.origin.location.sku} · Transfer cost {data.currency} {data.cost}</strong>
    <div className={grid}>
      {([data.origin,data.destination]).map((side,i) => <div key={side.location.id} className="grid content-start gap-1 rounded-[var(--r2)] border border-[var(--b1)] p-3">
        <span className={field}>{i ? "Destination" : "Source"} · {side.location.kind}</span>
        <strong>{side.location.id} · {side.before} → {side.after}</strong>
        {side.affected.map(p => <div key={p.id}>{p.id} · short {p.short_before} → {p.short_after} of {p.units}</div>)}
        {!side.affected.length && <span>No change to promises</span>}
      </div>)}
    </div>
  </div>;
}

function EditLocation({ stock, fields, save }: {
  stock: Location[]; fields: string[]; save: (location: Location) => void;
}) {
  const [editing, edit] = useState("");
  const current = stock.find(l => l.id === editing);
  const [target, setTarget] = useState("");
  const [linked, link] = useState("");
  const [error, warn] = useState("");
  return <details open={!stock.length}>
    <summary>Register or update a stock location</summary>
    <form key={editing} className="grid gap-3 py-3" onSubmit={e=>{
      e.preventDefault();
      const data = new FormData(e.currentTarget);
      const read = (key:string) => String(data.get(key) ?? "").trim();
      const promises = read("promises").split(",").filter(s=>s.trim()).map(line=>{
        const [id, units, ...rest] = line.split("=");
        return {id:id.trim(), units:rest.length ? NaN : Number(units)};
      });
      const id = current?.id || read("id");
      if (!current && stock.some(s=>s.id===id)) return warn("Select this location to update it.");
      if (promises.some(p=>!p.id || !Number.isSafeInteger(p.units) || p.units<1) || new Set(promises.map(p=>p.id)).size!==promises.length)
        return warn("Enter a unique promise ID and a positive quantity for each commitment.");
      save({id, kind:current?.kind || read("kind"), sku:read("sku"), unit:read("unit"),
        balance:linked ? null : Number(read("balance")), balance_field:linked || null,
        replenishes:target || null, eligible:read("eligible")==="yes",
        unit_cost:read("cost"), currency:read("currency").toUpperCase(), promises});
    }}>
      <p>Register the destination first. For each source, choose the location it replenishes. Costs are per unit sent.</p>
      <div className={grid}>
        <label className={field}>Location<SelectField value={editing} onChange={e=>{
          edit(e.target.value); setTarget(stock.find(l=>l.id===e.target.value)?.replenishes || ""); link(stock.find(l=>l.id===e.target.value)?.balance_field || ""); warn("");
        }}>
          <option value="">New location</option>{stock.map(l=><option key={l.id}>{l.id}</option>)}
        </SelectField></label>
        <label className={field}>Location ID<Input required name="id" readOnly={!!current} defaultValue={editing} /></label>
        <label className={field}>Type<SelectField name="kind" disabled={!!current} defaultValue={current?.kind || "Store"}>
          <option>Store</option><option>Warehouse</option>
        </SelectField></label>
        <label className={field}>SKU<Input required name="sku" defaultValue={current?.sku}/></label>
        <label className={field}>Inventory unit<Input required name="unit" defaultValue={current?.unit}/></label>
        <label className={field}>Balance source<SelectField value={linked} onChange={e=>link(e.target.value)}>
          <option value="">Manual scenario</option>
          {Array.from(new Set([...fields,...(linked?[linked]:[])])).map(f=><option key={f}>{f}</option>)}
        </SelectField></label>
        {!linked && <label className={field}>On hand<Input required type="number" min="0" name="balance" defaultValue={current?.balance ?? ""}/></label>}
        <label className={field}>Replenishes<SelectField value={target} onChange={e=>setTarget(e.target.value)}>
          <option value="">No outbound route</option>{stock.filter(s=>s.id!==editing).map(s=><option key={s.id}>{s.id}</option>)}
        </SelectField></label>
        <label className={field}>Transfer eligibility<SelectField name="eligible" defaultValue={current?.eligible?"yes":"no"}>
          <option value="no">Blocked</option><option value="yes">Allowed in preview</option>
        </SelectField></label>
        <label className={field}>Cost per unit<Input required type="number" min="0" step="0.01" name="cost" defaultValue={current?.unit_cost}/></label>
        <label className={field}>Currency<Input required name="currency" maxLength={3} placeholder="USD" defaultValue={current?.currency}/></label>
      </div>
      <label className={field}>Promises in priority order, separated by commas
        <Input name="promises" placeholder="A=8, B=12" defaultValue={current?.promises.map(p=>p.id+"="+p.units).join(", ")}/>
      </label>
      {error && <p role="alert">{error}</p>}
      <div><Button type="submit">Save location</Button></div>
    </form>
  </details>;
}

export function StockTransfer({ item, writable, send, request }: {
  item: Inventory & { id:string; revision:number; fields:object }; writable:boolean;
  send:(op:string,args:Record<string,unknown>)=>void;
  request:<T>(path:string,body:object)=>Promise<T>;
}) {
  const routes = item.stock.filter(l=>l.replenishes);
  const [origin, setOrigin] = useState(routes[0]?.id || "");
  const route = routes.find(l=>l.id===origin);
  const [units, setUnits] = useState("10");
  const [preview, show] = useState<Preview>();
  const [error, warn] = useState("");
  const [busy, wait] = useState(false);
  async function simulate() {
    if (!route?.replenishes) return;
    wait(true); show(undefined); warn("");
    try {
      const data = await request<Preview>("/reviews/"+item.id+"/transfer-preview",{
        origin, destination:route.replenishes, units:Number(units)
      });
      if (data.revision!==item.revision) warn("This review changed. Refresh it before previewing again.");
      else show(data);
    } catch(e) { warn((e as Error).message); }
    finally { wait(false); }
  }
  return <section className="grid gap-4 rounded-[var(--r3)] border border-[var(--b1)] p-4">
    <strong>Stock transfer · simulation only</strong>
    <p>Uses the balances recorded in this review. Pinning saves a private receipt. Inventory and deliveries stay unchanged.</p>
    {writable && <>
      <EditLocation stock={item.stock} fields={Object.keys(item.fields)} save={location=>send("stock_location",{location})}/>
      {routes.length>0 ? <div className={row}>
        <label className={field}>Replenishment route<SelectField disabled={busy} value={origin} onChange={e=>{setOrigin(e.target.value);show(undefined);warn("");}}>
          {routes.map(l=><option key={l.id} value={l.id}>{l.id} → {l.replenishes}</option>)}
        </SelectField></label>
        <label className={field}>Units<Input type="number" min={1} disabled={busy} value={units} onChange={e=>{setUnits(e.target.value);show(undefined);warn("");}}/></label>
        <Button disabled={busy || !Number.isInteger(Number(units)) || Number(units)<1} onClick={simulate}>{preview?"Recheck preview":"Preview transfer"}</Button>
      </div> : <p>Add a source with a replenishment route to preview a transfer.</p>}
      {error && <p role="alert">{error}</p>}
      {preview && <><Impact data={preview.scenario}/><div><Button onClick={()=>send("pin_transfer",{transfer:preview.scenario.request,preview_token:preview.preview_token})}>Recheck and pin preview</Button></div></>}
    </>}
    {item.transfers.slice().reverse().map(t=><details key={t.revision}>
      <summary>Pinned preview #{t.revision} · {t.scenario.request.origin} → {t.scenario.request.destination}</summary>
      <Impact data={t.scenario}/>
    </details>)}
  </section>;
}

"use client";

/**
 * The setups of a what-if's pieces (2026-12-03, Pricing What-if on a canvas): how many scenarios a reader may save on the
 * sliders, and what a comparison reads — the view each saved scenario is worked out on, the sliders each row says, each
 * figure compared beside what it is read against, and its signals (a scenario Better, Worse or Mixed).
 */
import { SignalsEditor } from "@/components/charts/SignalsEditor";
import { Pick, Row } from "@/components/dashboards/PieceSetup";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import type { DashboardQueryDef } from "@/lib/dashboards/catalog";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { withUniqueKeys } from "@/lib/listKeys";
import type { Compared } from "@/lib/dashboards/scenarioCompare";
import type { TableSignal } from "@/lib/tableSignals";

const words = (s: string) => s.replace(/[_.-]+/g, " ").trim();
const SAVES = [0, 1, 2, 3, 4];
const FORMATS: { value: string; label: string }[] = [
  { value: "", label: "As a number" }, { value: "money", label: "Money" }, { value: "percent", label: "A percent (of a fraction)" }];

export function ScenarioInputsSetup({ p, set }: { p: Record<string, unknown>; set: (patch: Record<string, unknown>) => void }) {
  const saves = typeof p.saves === "number" ? p.saves : 0;
  return (
    <Row label="Scenarios a reader saves" hint={saves ? `Up to ${saves}, each in the reader's own browser, compared by a Scenario comparison.` : "None: the sliders are moved, never kept."}>
      <Pick label="Scenarios a reader saves" value={String(saves)} options={SAVES.map(n => ({ value: String(n), label: n ? `Up to ${n}` : "None" }))}
        onPick={v => set({ saves: Number(v) || null })} />
    </Row>
  );
}

/** The columns a view's rows hold: its query's measures and groups, and what it works out. */
function viewColumns(spec: DashboardSpec, view: string): string[] {
  const el = spec.elements[view];
  if (el?.type !== "QueryView") return [];
  const props = el.props as { query?: string; shown?: { worked?: { name: string }[] } };
  const def = (spec as unknown as { queries?: Record<string, DashboardQueryDef> }).queries?.[props.query ?? ""];
  const args = (def?.args ?? {}) as { measures?: { name?: string }[]; by?: string[] | string };
  const by = Array.isArray(args.by) ? args.by : typeof args.by === "string" ? [args.by] : [];
  return [...new Set([...(args.measures ?? []).map(m => String(m.name ?? "")), ...by.map(b => b.split(".").pop() ?? b),
    ...(props.shown?.worked ?? []).map(w => w.name)].filter(Boolean))];
}

export function ScenarioCompareSetup({ p, spec, set }: { p: Record<string, unknown>; spec: DashboardSpec; set: (patch: Record<string, unknown>) => void }) {
  const view = String(p.view ?? "");
  const views = Object.entries(spec.elements).filter(([, el]) => el.type === "QueryView")
    .map(([k, el]) => ({ value: k, label: String((el.props as { label?: string }).label ?? k) }));
  const columns = viewColumns(spec, view);
  const options = columns.map(c => ({ value: c, label: words(c) }));
  const compare = (Array.isArray(p.compare) ? p.compare : []) as Compared[];
  // every number a reader sets: a slider's is kept with each scenario; another (Months ahead) says what it reads now (2026-12-04)
  const sliders = Object.entries(spec.values ?? {}).filter(([, v]) => v.from?.by === "reader" && v.kind === "number");
  const inputs = (Array.isArray(p.inputs) ? p.inputs : []) as string[];
  const putRow = (i: number, patch: Partial<Compared>) => set({ compare: compare.map((c, j) => (j === i ? { ...c, ...patch } : c)) });
  const signals = (((p.viz ?? {}) as { signals?: TableSignal[] }).signals ?? []) as TableSignal[];
  // what its signals read: the table it draws, a scenario a row
  const tableColumns = ["Scenario", ...inputs.map(n => spec.values?.[n]?.label ?? n),
    ...compare.flatMap(c => (c.against ? [c.label, `${c.label} change`] : [c.label]))];
  return (
    <>
      <Row label="Worked out on" hint="The view whose rows each saved scenario is read again on: its formulas, its conditions, added up as it says.">
        <Pick label="Worked out on" value={view} options={views} onPick={v => set({ view: v })} />
      </Row>
      <Row label="Each row says" hint="The sliders' values each scenario was saved with; a value the sliders do not keep says what it reads now.">
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
          {sliders.map(([n, v]) => (
            <label key={n} className="aug-fs-sm" style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input type="checkbox" aria-label={`Say ${v.label}`} checked={inputs.includes(n)}
                onChange={e => set({ inputs: e.target.checked ? [...inputs, n] : inputs.filter(x => x !== n) })} />
              {v.label}
            </label>
          ))}
        </div>
      </Row>
      {withUniqueKeys(compare, c => c.column).map(([key, c], i) => (
        <Row key={key} label={`Compared · ${c.label}`} testid="scenario-compare-row"
          right={compare.length > 1 ? (
            <Button size="icon-xs" variant="ghost" aria-label={`Stop comparing ${c.label}`} onClick={() => set({ compare: compare.filter((_, j) => j !== i) })}>
              <Icon name="close" size={12} />
            </Button>
          ) : undefined}>
          <div style={{ display: "grid", gap: 4 }}>
            <Pick label="What is compared" value={c.column} options={options} onPick={v => putRow(i, { column: v })} />
            <Pick label="Against" value={c.against ?? ""} none="Nothing: the figure alone" options={options.filter(o => o.value !== c.column)}
              onPick={v => putRow(i, { against: v || null })} />
            <Pick label="Written as" value={c.format ?? ""} options={FORMATS} onPick={v => putRow(i, { format: (v || null) as Compared["format"] })} />
            <Input aria-label="Its name in the table" defaultValue={c.label} key={`${key}:${c.label}`}
              onBlur={e => { const t = e.target.value.trim(); if (t && t !== c.label) putRow(i, { label: t.slice(0, 60) }); }} />
          </div>
        </Row>
      ))}
      {compare.length < 6 && options.length > 0 && (
        <div style={{ padding: "0 14px 6px" }}>
          <Button size="xs" variant="outline" onClick={() => set({ compare: [...compare, { column: options[0].value, label: options[0].label }] })}>
            Compare another
          </Button>
        </div>
      )}
      <Row label="Signals" hint="A scenario marked by rules over its changes: Better when net sales and margin both rise, and so on.">
        <SignalsEditor signals={signals} columns={tableColumns.map(c => ({ v: c, t: c }))} valuesOf={() => []}
          onChange={next => set({ viz: { ...((p.viz ?? {}) as object), signals: next.length ? next : undefined } })} />
      </Row>
    </>
  );
}

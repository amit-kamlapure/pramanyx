"use client";

/**
 * The setup of a Metrics ledger placed on a canvas (2026-12-03): which governed metrics it lists and which it holds at the
 * top, the period it is read for — its own picker, or two of the canvas's days — the columns it shows, its rows under
 * their areas or as tiles, what an open row offers, who owns each metric, and what a metric chosen does to the canvas.
 */
import { useEffect, useState } from "react";

import { OPENS_WORDS, Pick, Row } from "@/components/dashboards/PieceSetup";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Icon } from "@/components/ui/icon";
import { getMetrics } from "@/lib/api";
import { LEDGER_COLUMNS, PERIOD_OPENS, type LedgerColumn } from "@/lib/dashboards/catalog";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { withUniqueKeys } from "@/lib/listKeys";

const COLUMN_WORDS: Record<LedgerColumn, string> = {
  trend: "Trend", previous: "vs the period before", year: "vs a year ago", target: "Target", expected: "Expected next", readout: "Readout",
};

const Tick = ({ label, checked, onChange }: { label: string; checked: boolean; onChange: (on: boolean) => void }) => (
  <label className="aug-fs-sm" style={{ display: "flex", gap: 6, alignItems: "center" }}>
    <Checkbox aria-label={label} checked={checked} onChange={e => onChange(e.target.checked)} />
    {label}
  </label>
);

export function MetricsLedgerSetup({ p, spec, connectionId, set }: {
  p: Record<string, unknown>; spec: DashboardSpec; connectionId: string; set: (patch: Record<string, unknown>, note: string) => void;
}) {
  const [all, setAll] = useState<{ name: string; label: string }[] | null>(null);
  useEffect(() => {
    let alive = true;
    getMetrics(connectionId).then(ms => {
      if (alive) setAll(ms.filter(m => (!m.status || m.status === "approved" || m.status === "certified")
        && (!(m as { connection?: string }).connection || (m as { connection?: string }).connection === connectionId))
        .map(m => ({ name: m.name, label: m.label || m.name.replace(/_/g, " ") })));
    }).catch(() => { if (alive) setAll([]); });
    return () => { alive = false; };
  }, [connectionId]);
  const chosen = Array.isArray(p.metrics) ? (p.metrics as string[]) : null;
  const pinned = Array.isArray(p.pinned) ? (p.pinned as string[]) : [];
  const hidden = Array.isArray(p.hidden) ? (p.hidden as LedgerColumn[]) : [];
  const days = Object.entries(spec.values ?? {}).filter(([, v]) => v.kind === "date")
    .map(([n, v]) => ({ value: n, label: `The value ${v.label}` }));
  const words = Object.entries(spec.values ?? {}).filter(([, v]) => v.kind === "text")
    .map(([n, v]) => ({ value: n, label: `Sets the value ${v.label}` }));
  const byDays = !!p.from || !!p.up_to;
  const labelOf = (n: string) => all?.find(m => m.name === n)?.label ?? n.replace(/_/g, " ");
  const movePin = (i: number, d: -1 | 1) => {
    const next = [...pinned];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    set({ pinned: next }, "a metric's place among the pinned changed by hand");
  };
  return (
    <>
      <Row label="Metrics" testid="ledger-setup-metrics" hint={chosen ? `${chosen.length} chosen, read as the catalogue defines each.` : "Every approved metric of the connection, as the Metrics page lists them."}>
        <Pick label="Which metrics" value={chosen ? "some" : "all"} options={[{ value: "all", label: "Every approved metric" }, { value: "some", label: "Some of them" }]}
          onPick={v => set({ metrics: v === "some" ? (all ?? []).map(m => m.name).slice(0, 60) : null }, "which metrics the ledger lists")} />
        {chosen && (
          <div style={{ display: "grid", gap: 4, maxHeight: 240, overflow: "auto", marginTop: 4 }}>
            {withUniqueKeys(all ?? [], m => m.name).map(([k, m]) => (
              <div key={k} style={{ display: "flex", alignItems: "center", gap: 6 }}>
                <Checkbox aria-label={`List ${m.label}`} checked={chosen.includes(m.name)}
                  onChange={e => {
                    const next = e.target.checked ? [...chosen, m.name] : chosen.filter(x => x !== m.name);
                    if (next.length) set({ metrics: next }, "which metrics the ledger lists");
                  }} />
                <span className="aug-fs-sm" style={{ flex: 1, minWidth: 0 }}>{m.label}</span>
              </div>
            ))}
          </div>
        )}
      </Row>
      <Row label="Pinned at the top" testid="ledger-setup-pinned" hint={pinned.length ? "Held at the top in this order, whatever a reader sorts by." : "None: every metric in the order the areas read."}>
        {pinned.map((n, i) => (
          <div key={n} data-testid="ledger-setup-pin" style={{ display: "flex", alignItems: "center", gap: 4 }}>
            <span className="aug-fs-sm" style={{ flex: 1, minWidth: 0 }}>{labelOf(n)}</span>
            <Button size="icon-xs" variant="ghost" aria-label={`Move ${labelOf(n)} up`} disabled={i === 0} onClick={() => movePin(i, -1)}><Icon name="chevu" size={12} /></Button>
            <Button size="icon-xs" variant="ghost" aria-label={`Move ${labelOf(n)} down`} disabled={i === pinned.length - 1} onClick={() => movePin(i, 1)}><Icon name="chevd" size={12} /></Button>
            <Button size="icon-xs" variant="ghost" aria-label={`Unpin ${labelOf(n)}`} onClick={() => set({ pinned: pinned.filter(x => x !== n) }, "a metric unpinned by hand")}><Icon name="close" size={12} /></Button>
          </div>
        ))}
        {pinned.length < 20 && (
          <Pick label="Pin a metric" value="" none="+ Pin a metric" options={(all ?? []).filter(m => !pinned.includes(m.name) && (!chosen || chosen.includes(m.name)))
            .map(m => ({ value: m.name, label: m.label }))} onPick={v => { if (v) set({ pinned: [...pinned, v] }, "a metric pinned by hand"); }} />
        )}
      </Row>
      <Row label="Period" testid="ledger-setup-period" hint={byDays ? "From the first day, up to the day after the last: compared with the same number of days just before." : "Its own picker, as the Metrics page's: a month is compared with the month before."}>
        <Pick label="Its period" value={byDays ? "days" : "own"} options={[{ value: "own", label: "Its own picker" },
          ...(days.length >= 2 ? [{ value: "days", label: "Two of the canvas's days" }] : [])]}
          onPick={v => set(v === "days" ? { from: days[0]?.value ?? null, up_to: days[1]?.value ?? null } : { from: null, up_to: null }, "where the ledger's period comes from")} />
        {byDays ? (
          <>
            <Pick label="From" value={String(p.from ?? "")} options={days} onPick={v => set({ from: v || null }, "the ledger's first day")} />
            <Pick label="Up to" value={String(p.up_to ?? "")} options={days} onPick={v => set({ up_to: v || null }, "the day after the ledger's last")} />
          </>
        ) : (
          <Pick label="Opens on" value={String(p.opens_on ?? "previous_month")} options={PERIOD_OPENS.filter(o => o !== "standing").map(o => ({ value: o, label: OPENS_WORDS[o] }))}
            onPick={v => set({ opens_on: v === "previous_month" ? null : v }, "the period the ledger opens on")} />
        )}
      </Row>
      <Row label="Columns" testid="ledger-setup-columns" hint="The metric and its figure always show; a column with nothing to say (no target set) stays away.">
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4 }}>
          {LEDGER_COLUMNS.map(c => (
            <Tick key={c} label={COLUMN_WORDS[c]} checked={!hidden.includes(c)}
              onChange={on => set({ hidden: on ? (hidden.filter(x => x !== c).length ? hidden.filter(x => x !== c) : null) : [...hidden, c] }, "the ledger's columns")} />
          ))}
        </div>
      </Row>
      <Row label="Laid out" testid="ledger-setup-layout">
        <Pick label="Opens as" value={String(p.view ?? "ledger")} options={[{ value: "ledger", label: "A row each" }, { value: "tiles", label: "A tile each" }]}
          onPick={v => set({ view: v === "ledger" ? null : v }, "how the ledger opens")} />
        <Tick label="Under their areas, each folding away" checked={!!p.grouped} onChange={on => set({ grouped: on || null }, "the ledger's rows under their areas")} />
        <Tick label="Who owns each metric, under its name" checked={p.trust !== false} onChange={on => set({ trust: on ? null : false }, "who owns each metric, said or not")} />
      </Row>
      <Row label="An open row" testid="ledger-setup-open" hint="Beside how it reads, what the platform knows and how it is measured.">
        <Tick label="What drove the move, by a dimension" checked={p.drivers !== false} onChange={on => set({ drivers: on ? null : false }, "what drove a move, offered or not")} />
        <Tick label="Watch it: a monitor set from the row" checked={p.watch !== false} onChange={on => set({ watch: on ? null : false }, "watching a metric, offered or not")} />
      </Row>
      <Row label="On click" testid="ledger-setup-click" hint={words.length ? "A metric chosen sets a word of the canvas to its name: the modules reading that word follow it." : "In Variables, make a word the reader sets, and a metric chosen here can set it."}>
        <Pick label="On click" value={String((p.on_click as { value?: string } | null)?.value ?? "")} none="Opens it in its row" options={words}
          onPick={v => set({ on_click: v ? { value: v } : null }, "what a metric chosen does")} />
      </Row>
    </>
  );
}

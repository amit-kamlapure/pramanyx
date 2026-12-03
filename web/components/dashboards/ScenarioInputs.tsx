"use client";

/**
 * The sliders of a what-if on a dashboard made from a file. Each is one of the dashboard's values a query card reads as `{{name}}`,
 * bound by the engine, and the reader's own. "As it is" puts each back where the scenario equals the file, a promise the draft
 * was held to before it was offered (`pramanyx/sheets/dashboard_draft.py`). It says it is a scenario, because none of this is data.
 */
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";

import { usePieces } from "@/components/dashboards/OntologyPieces";
import { Segmented } from "@/components/ui/segmented";
import { formatCount, pct } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";

interface Slider { min: number; max: number; step: number; unit: "percent" | "number"; play?: boolean | null }
export interface ScenarioPreset { label: string; values: Record<string, number> }

const AS_IT_IS = "As it is";
const said = (v: number, unit: string) => (unit === "percent" ? pct(v, Math.abs(v * 100 - Math.round(v * 100)) < 1e-9 ? 0 : 1) : formatCount(v));

export function ScenarioInputsPiece({ values, presets, saves = 0 }: { values: string[]; presets: ScenarioPreset[]; saves?: number }) {
  const { wire, valueOf, setValue, scenarios, saveScenario, removeScenario } = usePieces();
  const inputs = values.map(name => {
    const def = wire.values?.[name];
    const slider = def?.from?.by === "reader" ? (def.from as { slider?: Slider | null }).slider ?? null : null;
    const now = valueOf(name);
    const start = typeof def?.value === "number" ? def.value : 0;
    return { name, label: def?.label ?? name, slider, start, value: "value" in now && typeof now.value === "number" ? now.value : start };
  }).filter(i => i.slider);
  const asItIs: ScenarioPreset = { label: AS_IT_IS, values: Object.fromEntries(inputs.map(i => [i.name, i.start])) };
  // a reader's own saved scenarios after the author's, while the piece lets them save (2026-12-03, Pricing What-if)
  const saved: ScenarioPreset[] = saves > 0 ? scenarios.map(x => ({ label: x.name, values: x.values })) : [];
  const all = [asItIs, ...presets.filter(p => p.label !== AS_IT_IS), ...saved.filter(p => p.label !== AS_IT_IS && !presets.some(q => q.label === p.label))];
  const matches = (p: ScenarioPreset) => inputs.every(i => (p.values[i.name] ?? i.start) === i.value);
  const on = all.find(matches)?.label ?? "";
  const apply = (label: string) => {
    const p = all.find(x => x.label === label);
    if (!p) return;
    for (const i of inputs) setValue(i.name, (p.values[i.name] ?? i.start) === i.start ? undefined : p.values[i.name]);
  };
  return (
    <div data-testid="scenario-inputs" style={{ background: "var(--bg-2)", border: "1px solid var(--card-edge)", borderRadius: "var(--r3)", padding: "12px 16px" }}>
      {(all.length > 1 || saves > 0) && (
        <div style={{ display: "flex", justifyContent: "flex-end", alignItems: "center", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
          {all.length > 1 && <Segmented label="Scenarios" value={on} options={all.map(p => ({ value: p.label, label: p.label }))} onChange={apply} />}
          {saves > 0 && saved.some(p => p.label === on) && (
            <Button size="xs" variant="ghost" aria-label={`Remove ${on}`} onClick={() => removeScenario(on)}>Remove</Button>
          )}
          {saves > 0 && (
            <Button size="xs" variant="secondary" disabled={!!on || saved.length >= saves}
              title={saved.length >= saves ? `Up to ${saves} saved: remove one to save another.` : on ? `These are ${on} already.` : "Keep these values as a scenario to compare"}
              onClick={() => saveScenario(Object.fromEntries(inputs.map(i => [i.name, i.value])))}>Save scenario</Button>
          )}
        </div>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 12 }}>
        {withUniqueKeys(inputs, i => i.name).map(([key, i]) => (
          <Input key={key} label={i.label} slider={i.slider!} start={i.start} value={i.value}
            onSet={v => setValue(i.name, v === i.start ? undefined : v)} />
        ))}
      </div>
    </div>
  );
}

/** One slider. Its number follows the thumb as it moves; the cards read again when it lands, not at every step along the way. */
function Input({ label, slider, start, value, onSet }: { label: string; slider: Slider; start: number; value: number; onSet: (v: number) => void }) {
  const [moving, setMoving] = useState<number | null>(null);
  const shown = moving ?? value;
  const land = () => { if (moving !== null) { onSet(moving); setMoving(null); } };
  return (
    <label data-testid="scenario-input" style={{ display: "block", background: "var(--bg-3)", borderRadius: "var(--r2)", padding: "10px 12px" }}>
      <span style={{ display: "flex", justifyContent: "space-between", fontWeight: 500 }}>
        <span>{label}</span><span data-testid="scenario-input-value" style={{ fontVariantNumeric: "tabular-nums" }}>{said(shown, slider.unit)}</span>
      </span>
      <input type="range" className="aug-range" aria-label={label} min={slider.min} max={slider.max} step={slider.step} value={shown}
        style={{ width: "100%", margin: "8px 0 4px", display: "block",
          background: `linear-gradient(to right, var(--accent) ${((shown - slider.min) / (slider.max - slider.min)) * 100}%, var(--bg-4) 0)` }}
        onChange={e => setMoving(Number(e.target.value))} onPointerUp={land} onKeyUp={land} onBlur={land} />
      {slider.play ? <Player slider={slider} value={value} onSet={onSet} label={label} />
        : <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>In your file: {said(start, slider.unit)}</span>}
    </label>
  );
}

const SPEEDS = [{ value: "1", label: "1×" }, { value: "10", label: "10×" }, { value: "60", label: "60×" }];

/** A slider that plays (2026-12-03, Fulfilment Ops Command's hourly replay): one step a second at 1×, ten or sixty at
 *  10× and 60×, from where it is to its end, where it stops; Play from the end starts again; Restart goes back to the
 *  start. Every piece that reads the value follows it as it plays. */
function Player({ slider, value, onSet, label }: { slider: Slider; value: number; onSet: (v: number) => void; label: string }) {
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState("1");
  const now = useRef(value);
  now.current = value;
  const set = useRef(onSet);
  set.current = onSet;
  useEffect(() => {
    if (!playing) return;
    const tick = setInterval(() => {
      const next = Math.min(slider.max, now.current + slider.step);
      now.current = next;
      set.current(next);
      if (next >= slider.max) setPlaying(false);
    }, 1000 / Number(speed));
    return () => clearInterval(tick);
  }, [playing, speed, slider.max, slider.step]);
  const play = () => {
    if (now.current >= slider.max) { now.current = slider.min; set.current(slider.min); }
    setPlaying(true);
  };
  return (
    <span data-testid="scenario-player" style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}
      onClick={e => e.preventDefault()}>
      {playing
        ? <Button size="xs" variant="secondary" aria-label={`Pause ${label}`} onClick={() => setPlaying(false)}>Pause</Button>
        : <Button size="xs" variant="secondary" aria-label={`Play ${label}`} onClick={play}>Play</Button>}
      <Button size="xs" variant="ghost" aria-label={`Restart ${label}`} disabled={value === slider.min && !playing}
        onClick={() => { setPlaying(false); now.current = slider.min; set.current(slider.min); }}>Restart</Button>
      <span style={{ marginLeft: "auto" }}>
        <Segmented label={`Speed of ${label}`} value={speed} options={SPEEDS} onChange={setSpeed} />
      </span>
    </span>
  );
}

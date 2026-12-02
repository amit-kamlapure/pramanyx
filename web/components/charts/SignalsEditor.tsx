"use client";

/**
 * A table's signals, set up in the one chart editor (the user, 2026-12-02: "Is it possible to add signal column to any
 * table?" — "Both levels"). Two kinds (`lib/tableSignals.ts`):
 *
 *   - colour a column's values: the column, and the tone each of its values is drawn in;
 *   - a new column by rules: when every condition of a rule holds of a row — a column, how it compares, a value — the row
 *     gets the rule's word in its tone; the first rule that holds wins, and when none does, "otherwise".
 *
 * Every control is the platform's own (the select, the input, the button); a word or a number typed is kept when the
 * person leaves the field, so the table is not redrawn per letter.
 */
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { withUniqueKeys } from "@/lib/listKeys";
import {
  MAX_RULES, MAX_SIGNALS, SIGNAL_OPS, SIGNAL_OP_WORDS, SIGNAL_TONES, SIGNAL_TONE_WORDS,
  type SignalCondition, type SignalRule, type SignalTone, type TableSignal,
} from "@/lib/tableSignals";

interface Option { v: string; t: string }

/** Words typed, kept when the field is left or Enter is pressed. */
function Typed({ label, value, onKeep, width, numeric }: { label: string; value: string; onKeep: (v: string) => void; width?: number; numeric?: boolean }) {
  const [text, setText] = useState(value);
  const [seen, setSeen] = useState(value);
  if (seen !== value) { setSeen(value); setText(value); }
  const keep = () => { const t = text.trim(); if (t && t !== value) onKeep(t); else setText(value); };
  return (
    <Input aria-label={label} value={text} inputMode={numeric ? "decimal" : undefined} style={width ? { width } : undefined}
      onChange={e => setText(e.target.value)} onBlur={keep} onKeyDown={e => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
  );
}

function ToneSelect({ label, value, onPick }: { label: string; value: SignalTone; onPick: (t: SignalTone) => void }) {
  return (
    <SelectField aria-label={label} value={value} onChange={e => onPick(e.target.value as SignalTone)}>
      {SIGNAL_TONES.map(t => <option key={t} value={t}>{SIGNAL_TONE_WORDS[t]}</option>)}
    </SelectField>
  );
}

const typedValue = (text: string): number | string => (text.trim() !== "" && Number.isFinite(Number(text)) ? Number(text) : text);

export function SignalsEditor({ signals, columns, valuesOf, onChange }: {
  signals: TableSignal[]; columns: Option[]; valuesOf: (column: string) => string[]; onChange: (next: TableSignal[]) => void;
}) {
  const put = (i: number, s: TableSignal) => onChange(signals.map((x, j) => (j === i ? s : x)));
  const drop = (i: number) => onChange(signals.filter((_, j) => j !== i));
  const first = columns[0]?.v ?? "";
  const freshName = (stem: string) => { let n = stem; for (let i = 2; signals.some(s => s.name === n); i++) n = `${stem} ${i}`; return n; };
  return (
    <div data-testid="signals-editor" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {withUniqueKeys(signals, s => s.name).map(([k, s], i) => (
        <div key={k} data-testid="signal" style={{ display: "flex", flexDirection: "column", gap: 6, paddingBottom: 8, borderBottom: "1px solid var(--b0)" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            {s.from ? <span className="aug-fs-sm" style={{ color: "var(--t2)", flex: 1 }}>Colours the values of</span>
              : <Typed label="The signal column's name" value={s.name} onKeep={v => put(i, { ...s, name: v.slice(0, 60) })} />}
            <Button size="icon-xs" variant="ghost" aria-label={`Take the signal ${s.name} off`} onClick={() => drop(i)}><Icon name="close" size={12} /></Button>
          </div>
          {s.from ? (
            <FromColumn s={s} columns={columns} values={valuesOf(s.from)} onChange={next => put(i, next)} />
          ) : (
            <ByRules s={s} columns={columns} onChange={next => put(i, next)} />
          )}
        </div>
      ))}
      {!signals.length && (
        <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>
          None. A signal says what a row calls for — Promote, Watch, Investigate — in a word and a colour.
        </div>
      )}
      {signals.length < MAX_SIGNALS && first && (
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <Button size="xs" variant="outline" data-testid="signal-add-rules"
            onClick={() => onChange([...signals, { name: freshName("Signal"), rules: [{ when: [{ column: first, op: ">", value: 0 }], label: "Good", tone: "good" }],
              otherwise: { label: "Watch", tone: "neutral" } }])}>
            <Icon name="plus" size={12} /> A signal by rules
          </Button>
          <Button size="xs" variant="outline" data-testid="signal-add-from"
            onClick={() => onChange([...signals, { name: first, from: first, tones: {} }])}>
            <Icon name="plus" size={12} /> Colour a column&apos;s values
          </Button>
        </div>
      )}
    </div>
  );
}

function FromColumn({ s, columns, values, onChange }: { s: TableSignal; columns: Option[]; values: string[]; onChange: (s: TableSignal) => void }) {
  const tones = s.tones ?? {};
  return (
    <>
      <SelectField aria-label="The column" value={s.from ?? ""} onChange={e => onChange({ ...s, name: e.target.value, from: e.target.value, tones: {} })}>
        {columns.map(c => <option key={c.v} value={c.v}>{c.t}</option>)}
      </SelectField>
      {values.length ? withUniqueKeys(values, v => v).map(([k, v]) => (
        <div key={k} style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 120px", gap: 6, alignItems: "center" }}>
          <span className="aug-fs-sm" style={{ color: "var(--t1)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{v}</span>
          <ToneSelect label={`The colour of ${v}`} value={tones[v] ?? "neutral"} onPick={t => onChange({ ...s, tones: { ...tones, [v]: t } })} />
        </div>
      )) : <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>The table holds no values in this column yet.</div>}
    </>
  );
}

function ByRules({ s, columns, onChange }: { s: TableSignal; columns: Option[]; onChange: (s: TableSignal) => void }) {
  const rules = s.rules ?? [];
  const putRule = (i: number, r: SignalRule) => onChange({ ...s, rules: rules.map((x, j) => (j === i ? r : x)) });
  const putCond = (i: number, c: number, next: SignalCondition | null) => {
    const r = rules[i];
    const when = next ? r.when.map((x, j) => (j === c ? next : x)) : r.when.filter((_, j) => j !== c);
    putRule(i, { ...r, when });
  };
  const first = columns[0]?.v ?? "";
  return (
    <>
      {rules.map((r, i) => (
        <div key={`rule-${i}`} data-testid="signal-rule" style={{ display: "flex", flexDirection: "column", gap: 4, padding: "4px 0" }}>
          <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>{i === 0 ? "When" : "Else when"}</span>
          {r.when.map((c, ci) => (
            <div key={`c-${ci}`} style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 96px 72px auto", gap: 4, alignItems: "center" }}>
              <SelectField aria-label="The column it reads" value={c.column} onChange={e => putCond(i, ci, { ...c, column: e.target.value })}>
                {columns.map(o => <option key={o.v} value={o.v}>{o.t}</option>)}
              </SelectField>
              <SelectField aria-label="How it compares" value={c.op} onChange={e => putCond(i, ci, { ...c, op: e.target.value as SignalCondition["op"] })}>
                {SIGNAL_OPS.map(o => <option key={o} value={o}>{SIGNAL_OP_WORDS[o]}</option>)}
              </SelectField>
              <Typed label="What it compares with" value={String(c.value)} numeric onKeep={v => putCond(i, ci, { ...c, value: typedValue(v) })} />
              <Button size="icon-xs" variant="ghost" aria-label="Take the condition off" disabled={r.when.length < 2} onClick={() => putCond(i, ci, null)}>
                <Icon name="close" size={12} />
              </Button>
            </div>
          ))}
          <Button size="xs" variant="ghost" style={{ alignSelf: "flex-start" }}
            onClick={() => putRule(i, { ...r, when: [...r.when, { column: first, op: ">", value: 0 }] })}>and…</Button>
          <div style={{ display: "grid", gridTemplateColumns: "auto minmax(0, 1fr) 120px auto", gap: 4, alignItems: "center" }}>
            <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>it is</span>
            <Typed label="The signal's word" value={r.label} onKeep={v => putRule(i, { ...r, label: v.slice(0, 40) })} />
            <ToneSelect label="The signal's colour" value={r.tone} onPick={t => putRule(i, { ...r, tone: t })} />
            <Button size="icon-xs" variant="ghost" aria-label="Take the rule off" disabled={rules.length < 2}
              onClick={() => onChange({ ...s, rules: rules.filter((_, j) => j !== i) })}><Icon name="close" size={12} /></Button>
          </div>
        </div>
      ))}
      {rules.length < MAX_RULES && (
        <Button size="xs" variant="ghost" style={{ alignSelf: "flex-start" }} data-testid="signal-add-rule"
          onClick={() => onChange({ ...s, rules: [...rules, { when: [{ column: first, op: ">", value: 0 }], label: "Watch", tone: "warn" }] })}>
          <Icon name="plus" size={12} /> Another rule
        </Button>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "auto minmax(0, 1fr) 120px", gap: 4, alignItems: "center" }}>
        <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>Otherwise</span>
        <Typed label="The word when no rule holds" value={s.otherwise?.label ?? ""} onKeep={v => onChange({ ...s, otherwise: { label: v.slice(0, 40), tone: s.otherwise?.tone ?? "neutral" } })} />
        <ToneSelect label="The colour when no rule holds" value={s.otherwise?.tone ?? "neutral"}
          onPick={t => onChange({ ...s, otherwise: { label: s.otherwise?.label || "Watch", tone: t } })} />
      </div>
    </>
  );
}

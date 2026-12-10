/**
 * A WHAT-IF THE PERSON MOVES (audit R10, 2026-12-09). Asked "if the return rate in Jeans fell by 20%, what would net
 * revenue have been? Give me a control I can adjust", the coworker once left a formula in its trace and no control. The
 * agent now passes the formula, the figures answers gave and the one assumption to `what_if`; the platform checks each
 * figure against the answer it cites and works the formula along the whole range (`pramanyx/record/what_if.py`). What
 * comes back is drawn here as a control, and the figure is worked again as it moves — from the same formula and the
 * same numbers, by the app's own formula reader (`web/lib/dashboards/formula.ts`), never by another model call.
 *
 * Pure, so a test reads it.
 */
import { evalFormula, readFormula } from "../../../../web/lib/dashboards/formula.ts";

/** The step's reading of a `what_if` result: the what-if as checked, or `{ failed: why }`. */
export function whatIfOf(text) {
  let got = null;
  try { got = JSON.parse(String(text || "")); } catch { got = null; }
  if (!got || typeof got !== "object") return { failed: "The platform's answer could not be read." };
  if (got.drawn === false) return { failed: String(got.refused || "The platform did not draw it.") };
  const a = got.assumption;
  const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
  if (!a || typeof a !== "object" || [a.value, a.min, a.max, a.as_is].some((v) => num(v) === null) || !(a.min < a.max)) {
    return { failed: "The what-if came back without a range to move." };
  }
  const read = readFormula(String(got.formula || ""));
  if ("problem" in read) return { failed: `Its formula could not be read here: ${read.problem}` };
  const inputs = (Array.isArray(got.inputs) ? got.inputs : [])
    .filter((i) => i && typeof i.name === "string" && num(i.value) !== null)
    .map((i) => ({ name: i.name, label: String(i.label || i.name), value: i.value, answer: String(i.answer_id || "") }));
  return {
    label: String(got.label || ""), question: String(got.question || ""), formula: String(got.formula), unit: String(got.unit || ""),
    parsed: read.formula, inputs, connection: String(got.connection_id || ""),
    assumption: { name: String(a.name), label: String(a.label || a.name), value: a.value, asIs: a.as_is, min: a.min, max: a.max,
                  step: num(a.step) && a.step > 0 ? a.step : (a.max - a.min) / 100, unit: a.unit === "percent" ? "percent" : "number" },
    value: num(got.value), asIsValue: num(got.as_is_value), mustSay: Array.isArray(got.must_say) ? got.must_say.map(String) : [],
  };
}

/** The figure at one value of the assumption, worked from the what-if's own formula and figures; null when it gives none. */
export function workedAt(w, value) {
  const named = Object.fromEntries(w.inputs.map((i) => [i.name, i.value]));
  named[w.assumption.name] = value;
  const got = evalFormula(w.parsed, (name) => named[name] ?? null, () => null);
  return typeof got === "number" && Number.isFinite(got) ? got : null;
}

/** An assumption's value in words: a share as a percent, a number grouped. */
export function assumptionWords(value, unit) {
  if (unit === "percent") {
    const p = value * 100;
    return `${Math.abs(p - Math.round(p)) < 1e-9 ? Math.round(p) : p.toFixed(1)}%`;
  }
  return value.toLocaleString("en-US", { maximumFractionDigits: 4 });
}

/** A base figure in words, as precise as it was given: a share like 0.1094 is not rounded to 0.11. */
export function figureWords(value) {
  if (Math.abs(value) < 1 && value !== 0) return String(Number(value.toPrecision(4)));
  return value.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

/** A result in words, in its unit: money as money, a share as a percent, else a grouped number. */
export function resultWords(value, unit) {
  if (value === null) return "—";
  const u = String(unit || "").trim();
  const grouped = (digits) => value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  if (/^(usd|\$)$/i.test(u)) return `${value < 0 ? "−" : ""}$${grouped(2).replace(/^-/, "")}`;
  if (/^(eur|€)$/i.test(u)) return `${value < 0 ? "−" : ""}€${grouped(2).replace(/^-/, "")}`;
  if (u === "%") return `${(value * 100).toFixed(1)}%`;
  const whole = Math.abs(value) >= 100 || Number.isInteger(value);
  return `${grouped(whole ? 0 : 2)}${u ? ` ${u}` : ""}`;
}

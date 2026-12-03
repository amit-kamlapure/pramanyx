/**
 * A formula a person writes for a view's worked column (2026-12-03, Pricing What-if on a canvas: a scenario's net sales
 * is each month's sales, at the price the slider says, grown as many months as it is ahead). Arithmetic over the row's
 * own columns and the canvas's values — never code: it is read here, by these rules, and nothing else runs.
 *
 *   sales * (1 + @price / 100) * (1 + @growth / 100) ^ ahead
 *   if(@measure = "Units", units, sales)
 *
 * A name is one of the row's columns; `@name` a canvas value; a number, a word in quotes. `+ - * / ^`, comparisons
 * (`= != < <= > >=`, true as 1), and the functions below. A value that is not a number where one is needed, a division
 * by zero, or a column the row does not hold gives nothing (null), never a made-up zero.
 */

type Tok = { k: "num"; v: number } | { k: "str"; v: string } | { k: "id"; v: string } | { k: "val"; v: string } | { k: "op"; v: string };

export type Formula =
  | { k: "num"; v: number } | { k: "str"; v: string } | { k: "col"; name: string } | { k: "val"; name: string }
  | { k: "neg"; a: Formula } | { k: "bin"; op: string; a: Formula; b: Formula } | { k: "call"; fn: string; args: Formula[] };

export class FormulaError extends Error {}

const DAY = 86_400_000;

/** The functions a formula may call, each with how many arguments it takes. */
export const FUNCTIONS: Record<string, { min: number; max: number; says: string }> = {
  min: { min: 1, max: 8, says: "the least of them" },
  max: { min: 1, max: 8, says: "the greatest of them" },
  clip: { min: 3, max: 3, says: "clip(x, low, high): x held between low and high" },
  abs: { min: 1, max: 1, says: "how far from zero" },
  round: { min: 1, max: 2, says: "round(x, places)" },
  if: { min: 3, max: 3, says: "if(test, then, otherwise)" },
  months_between: { min: 2, max: 2, says: "months_between(day, day): whole months from the first to the second" },
  days_between: { min: 2, max: 2, says: "days_between(day, day)" },
  add_months: { min: 2, max: 2, says: "add_months(day, n): the day n months later, as a day" },
};

/** Whether a formula gives a day rather than a number: its outermost part is add_months. */
export const givesDay = (f: Formula) => f.k === "call" && f.fn === "add_months";

function tokens(src: string): Tok[] {
  const out: Tok[] = [];
  let i = 0;
  while (i < src.length) {
    const c = src[i];
    if (/\s/.test(c)) { i++; continue; }
    const num = /^(\d+\.?\d*|\.\d+)(e[+-]?\d+)?/i.exec(src.slice(i));
    if (num) { out.push({ k: "num", v: Number(num[0]) }); i += num[0].length; continue; }
    if (c === '"' || c === "'") {
      const end = src.indexOf(c, i + 1);
      if (end < 0) throw new FormulaError("A word in quotes is not closed.");
      out.push({ k: "str", v: src.slice(i + 1, end) });
      i = end + 1;
      continue;
    }
    const id = /^@?[A-Za-z_][A-Za-z0-9_]*/.exec(src.slice(i));
    if (id) {
      out.push(id[0].startsWith("@") ? { k: "val", v: id[0].slice(1) } : { k: "id", v: id[0] });
      i += id[0].length;
      continue;
    }
    const op = /^(<=|>=|!=|<>|==|[-+*/^(),<>=])/.exec(src.slice(i));
    if (op) { out.push({ k: "op", v: op[0] === "<>" ? "!=" : op[0] === "==" ? "=" : op[0] }); i += op[0].length; continue; }
    throw new FormulaError(`"${c}" is not part of a formula.`);
  }
  return out;
}

const BINDING: Record<string, number> = { "=": 1, "!=": 1, "<": 1, "<=": 1, ">": 1, ">=": 1, "+": 2, "-": 2, "*": 3, "/": 3, "^": 5 };

/** A formula read, or why it cannot be. */
export function parseFormula(src: string): Formula {
  const toks = tokens(src);
  let at = 0;
  const peek = () => toks[at];
  const isOp = (v: string) => peek()?.k === "op" && peek()!.v === v;
  const expect = (v: string) => { if (!isOp(v)) throw new FormulaError(`"${v}" was expected${peek() ? "" : " before the end"}.`); at++; };
  const primary = (): Formula => {
    const t = toks[at++];
    if (!t) throw new FormulaError("The formula ends too soon.");
    if (t.k === "num") return t;
    if (t.k === "str") return t;
    if (t.k === "val") return { k: "val", name: t.v };
    if (t.k === "op" && t.v === "(") { const e = expr(0); expect(")"); return e; }
    if (t.k === "op" && t.v === "-") return { k: "neg", a: expr(4) };
    if (t.k === "op" && t.v === "+") return expr(4);
    if (t.k === "id") {
      if (!isOp("(")) return { k: "col", name: t.v };
      const fn = t.v.toLowerCase();
      const def = FUNCTIONS[fn];
      if (!def) throw new FormulaError(`There is no function "${t.v}". There are: ${Object.keys(FUNCTIONS).join(", ")}.`);
      at++;
      const args: Formula[] = [];
      if (!isOp(")")) { args.push(expr(0)); while (isOp(",")) { at++; args.push(expr(0)); } }
      expect(")");
      if (args.length < def.min || args.length > def.max) throw new FormulaError(`${fn} takes ${def.says}.`);
      return { k: "call", fn, args };
    }
    throw new FormulaError(`"${t.v}" cannot start a part of a formula.`);
  };
  const expr = (min: number): Formula => {
    let left = primary();
    for (;;) {
      const t = peek();
      if (!t || t.k !== "op" || !(t.v in BINDING)) break;
      const p = BINDING[t.v];
      if (p < min) break;
      // ^ binds to the right (2^3^2 is 2^9): its right side may hold another; the others' may not hold their own
      at++;
      left = { k: "bin", op: t.v, a: left, b: expr(t.v === "^" ? p : p + 1) };
    }
    return left;
  };
  if (!toks.length) throw new FormulaError("The formula is empty.");
  const out = expr(0);
  if (at < toks.length) throw new FormulaError(`"${(toks[at] as { v: unknown }).v}" was not expected there.`);
  return out;
}

/** The columns and the canvas values a formula reads. */
export function formulaReads(f: Formula): { columns: string[]; values: string[] } {
  const columns = new Set<string>(), values = new Set<string>();
  const walk = (x: Formula) => {
    if (x.k === "col") columns.add(x.name);
    else if (x.k === "val") values.add(x.name);
    else if (x.k === "neg") walk(x.a);
    else if (x.k === "bin") { walk(x.a); walk(x.b); }
    else if (x.k === "call") x.args.forEach(walk);
  };
  walk(f);
  return { columns: [...columns], values: [...values] };
}

type V = number | string | null;

const asNum = (v: unknown): number | null => {
  if (v === null || v === undefined || v === "" || typeof v === "boolean") return typeof v === "boolean" ? Number(v) : null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
};

function moment(v: V): number | null {
  if (v === null) return null;
  let s = String(v).trim().replace(" ", "T");
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) s += "T00:00:00Z";
  else if (/[+-]\d{2}$/.test(s)) s += ":00";
  else if (!/(Z|[+-]\d{2}:?\d{2})$/.test(s)) s += "Z";
  const t = Date.parse(s);
  return Number.isNaN(t) ? null : t;
}

/** A formula's value for one row: `col` reads the row's column, `val` a canvas value. */
export function evalFormula(f: Formula, col: (name: string) => unknown, val: (name: string) => unknown): V {
  const go = (x: Formula): V => {
    switch (x.k) {
      case "num": return x.v;
      case "str": return x.v;
      case "col": case "val": {
        const v = x.k === "col" ? col(x.name) : val(x.name);
        if (v === null || v === undefined) return null;
        const n = asNum(v);
        return n !== null && typeof v !== "string" ? n : n !== null && /^\s*-?[\d.]+(e[+-]?\d+)?\s*$/i.test(String(v)) ? n : String(v);
      }
      case "neg": { const a = asNum(go(x.a)); return a === null ? null : -a; }
      case "bin": {
        const av = go(x.a), bv = go(x.b);
        if (x.op === "=" || x.op === "!=") {
          if (av === null || bv === null) return null;
          const an = asNum(av), bn = asNum(bv);
          const same = an !== null && bn !== null ? an === bn : String(av) === String(bv);
          return Number(x.op === "=" ? same : !same);
        }
        const a = asNum(av), b = asNum(bv);
        if (a === null || b === null) return null;
        switch (x.op) {
          case "+": return a + b;
          case "-": return a - b;
          case "*": return a * b;
          case "/": return b === 0 ? null : a / b;
          case "^": { const r = a ** b; return Number.isFinite(r) ? r : null; }
          case "<": return Number(a < b);
          case "<=": return Number(a <= b);
          case ">": return Number(a > b);
          case ">=": return Number(a >= b);
        }
        return null;
      }
      case "call": {
        if (x.fn === "if") {
          const t = asNum(go(x.args[0]));
          return t === null ? null : go(t !== 0 ? x.args[1] : x.args[2]);
        }
        const raw = x.args.map(go);
        if (x.fn === "add_months") {
          const t = moment(raw[0]), n = asNum(raw[1]);
          if (t === null || n === null) return null;
          const d = new Date(t);
          d.setUTCMonth(d.getUTCMonth() + Math.trunc(n));
          return d.toISOString().slice(0, 10);
        }
        if (x.fn === "months_between" || x.fn === "days_between") {
          const [a, b] = raw.map(moment);
          if (a === null || b === null) return null;
          if (x.fn === "days_between") return Math.round(((b - a) / DAY) * 100) / 100;
          const da = new Date(a), db = new Date(b);
          return (db.getUTCFullYear() - da.getUTCFullYear()) * 12 + db.getUTCMonth() - da.getUTCMonth();
        }
        const n = raw.map(asNum);
        if (n.some(v => v === null)) return null;
        const a = n as number[];
        switch (x.fn) {
          case "min": return Math.min(...a);
          case "max": return Math.max(...a);
          case "clip": return Math.min(a[2], Math.max(a[1], a[0]));
          case "abs": return Math.abs(a[0]);
          case "round": { const k = 10 ** (a[1] ?? 0); return Math.round(a[0] * k) / k; }
        }
        return null;
      }
    }
  };
  return go(f);
}

/** A formula read once, or the sentence that says why it cannot be. */
export function readFormula(src: string): { formula: Formula } | { problem: string } {
  try { return { formula: parseFormula(src) }; } catch (e) { return { problem: e instanceof FormulaError ? e.message : String(e) }; }
}

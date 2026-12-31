"""Concise, reader-facing arithmetic for reconciled comparisons."""
from __future__ import annotations

import re
from decimal import Decimal

from pramanyx.answer.scale import CURRENCY_CODES, LENGTH_LIMIT, finite_amount
from pramanyx.answer.written import written_figures

_SHORT = re.compile(
    r"\b(?:briefly|keep it short|no (?:steps|math|details|calculations)|without (?:steps|math|details|calculations)"
    r"|(?:chart|plot|graph) only|(?:one|two|\d+) (?:sentences?|lines?|words?)|tl;?dr)\b", re.I)
_TITLE = "How the numbers add up"


def wants_steps(question, said):
    return not (LENGTH_LIMIT.search(question or "") or _SHORT.search(question or "") or _TITLE in said
                or re.search(r"(?m)^\s*(?:1[.)]|step 1\b).*\n\s*(?:2[.)]|step 2\b)", said, re.I))


def numbered(items):
    """Use the existing answer prose renderer and keep the steps in the saved body."""
    if len(items) < 2:
        return ""
    return f"**{_TITLE}**\n\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(items, 1))


def category(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w][\w .&'’–-]{0,63}", value):
        return ""
    return re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", value.replace("_", " ")).strip()


def money(value, code):
    return ("−" if value < 0 else "") + written_figures(f"{abs(value):,.2f} {code.upper()}")


def difference(end, start, code, *, result=None):
    """Subtract negative numbers explicitly and never equate rounded operands to a different answer."""
    def operand(n):
        text = money(n, code)
        return f"({text})" if n < 0 else text

    def cents(n):
        return Decimal(f"{n:.2f}")

    if result is None:
        result = end - start
    exact = cents(end) - cents(start) == cents(result)
    op = "=" if exact else "≈"
    return f"{operand(end)} − {operand(start)} {op} {money(result, code)}"


def swing_steps(question, grids, said):
    """Explain the largest change from the three already reconciled period tables."""
    if not wants_steps(question, said):
        return ""
    swing, earlier, later = grids
    columns = swing["columns"]
    if len(columns) != 7:
        return ""
    code = columns[5].split("_")[-1]
    quarters = [column.split("_")[0] for column in columns[1:3]]
    if (code not in CURRENCY_CODES or not all(re.fullmatch(r"q[1-4]", q) for q in quarters)
            or quarters[0] >= quarters[1]
            or columns[1:] != [f"{q}_net_credit_{code}" for q in quarters] + [
                f"incoming_change_{code}", f"outgoing_change_{code}", f"net_credit_swing_{code}",
                "reconciliation_delta"]):
        return ""
    rows = [r for r in swing["rows"] if r[0] != "Total"]
    if not rows or any(finite_amount(r[5], signed=True) is None for r in rows):
        return ""
    biggest = max(abs(Decimal(str(r[5]))) for r in rows)
    leaders = [r for r in rows if abs(Decimal(str(r[5]))) == biggest]
    if len(leaders) != 1 or biggest < Decimal("0.005"):
        return ""
    row = leaders[0]
    name = category(row[0])
    if not name:
        return ""
    items = []
    for q, grid, expected in zip(quarters, (earlier, later), row[1:3]):
        if (grid["columns"][0] != columns[0] or grid["columns"][3:6] != [
                f"incoming_retained_{code}", f"outgoing_retained_{code}", f"net_change_{code}"]):
            return ""
        cell = next((r for r in grid["rows"] if r[0] == row[0]), None)
        if cell is None:
            return ""
        inc, out, net = [finite_amount(n, signed=True) for n in cell[3:6]]
        if None in (inc, out, net) or inc-out != net or net != finite_amount(expected, signed=True):
            return ""
        operation = (f"For {name}, subtract outgoing credit from incoming credit on switched assignments."
                     if not items else "Repeat for the later quarter.")
        items.append(f"**{q.upper()}** · {operation} {difference(inc, out, code)}.")
    first, last, incoming, outgoing, change = [finite_amount(n, signed=True) for n in row[1:6]]
    if (None in (first, last, incoming, outgoing, change) or last-first != change
            or incoming-outgoing != change or finite_amount(row[6]) != 0):
        return ""
    items.append(f"**Change in net credit** · Subtract {quarters[0].upper()} from {quarters[1].upper()}. "
                 f"{difference(last, first, code)}.")
    items.append(f"**Cross-check** · The change in incoming credit minus the change in outgoing credit "
                 f"gives the same result. {difference(incoming, outgoing, code)}.")
    return numbered(items)


def with_steps(summary: str, note: str) -> str:
    """Format an existing complete worked example once, preserving its wording.

    Only reuse a paragraph when it covers the measured operands and results,
    and every displayed subtraction is consistent at the precision shown.
    Partial explanations still receive the independent worked calculation.
    """
    summary = summary.rstrip()
    appended = summary + "\n\n" + note
    if not note.startswith(f"**{_TITLE}**") or "×" in note:
        return appended
    amount = r"[−+-]?[$€£¥₹]\d{1,3}(?:,\d{3})*\.\d{2}(?!\d)"
    terms = set(re.findall(amount, note.replace("+", "")))
    if len(terms) < 4:
        return appended
    equation = re.compile(rf"\(?({amount})\)?(?: incoming)?\s+[−-]\s+\(?({amount})\)?"
                          rf"(?: outgoing)?\s*=\s*({amount})", re.I)

    def value(term):
        return Decimal(re.sub(r"[$€£¥₹,]", "", term).replace("−", "-"))

    paragraphs = summary.split("\n\n")
    for i, paragraph in enumerate(paragraphs):
        if "\n" in paragraph or not re.search(r"\bworked example\b", paragraph[:80], re.I):
            continue
        equations = equation.findall(paragraph)
        if len(equations) < 3 or len(equations) != paragraph.count("="):
            continue
        if len(set(re.findall(r"[$€£¥₹]", paragraph))) != 1:
            continue
        if not terms.issubset({term.lstrip("+") for eq in equations for term in eq}):
            continue
        if any(value(x) - value(y) != value(z) for x, y, z in equations):
            continue
        # Keep qualifying prose and punctuation attached to the same step.
        items = re.split(r"(?<=\d[.;])\s+(?=[^=]*=)", paragraph)
        labels = re.findall(r"\bStep (\d+):\s+", paragraph, re.I)
        if labels == [str(n + 1) for n in range(len(labels))] and len(labels) >= 3:
            intro, *items = re.split(r"\bStep \d+:\s+", paragraph, flags=re.I)
            items[0] = intro + items[0]
            items = [s.strip() for s in items]
        if 3 <= len(items) <= len(equations) and all("=" in item for item in items):
            paragraphs[i] = numbered(items)
            return "\n\n".join(paragraphs)
    return appended

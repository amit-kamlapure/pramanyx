"""Explain a reconciled, count-weighted comparison at the reader's precision."""
from __future__ import annotations

import re
from decimal import Decimal

from pramanyx.answer.calculation_steps import category, difference, money, numbered, wants_steps
from pramanyx.answer.scale import CURRENCY_CODES, already_said, finite_amount


def _explain(row, entity, code, said, *, offset, worked):
    label, _, pooled, own, mean, effect = row[:6]
    name = category(label)
    if not name or any(n is None for n in (pooled, own, mean, effect)):
        return ""
    if (not 0 < own <= 100 or not 0 < pooled <= 100 or abs(effect) < Decimal("0.005")
            or f"{own:.2f}" == f"{pooled:.2f}" or (pooled-own)*mean*effect <= 0):
        return ""
    rate = money(mean, code)
    contribution = money(abs(effect), code)
    action = "subtracts" if effect < 0 else "adds"
    # Match facts locally to the category. A similar weight elsewhere in the
    # report is not evidence that this particular comparison was explained.
    nearby = " ".join(s for s in re.split(r"(?<=[.!?])\s+|\n+", said)
                      if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", s, re.I))
    # One rounded percentage cannot establish both sides of a small change.
    shares = set(re.findall(r"\d+(?:\.\d+)?\s*%", nearby))
    both = len(shares) >= 2 and already_said(own, nearby) and already_said(pooled, nearby)
    if both and rate in nearby and contribution in nearby and (not worked or "×" in nearby):
        return ""
    verb = "rises" if pooled > own else "falls"
    # Compute the difference before rounding the endpoints for display.
    # Avoid showing a spurious zero or choosing a centesimal tie when
    # the six-decimal receipt cannot resolve that rounding boundary.
    delta = abs(pooled - own)
    points = magnitude = ""
    if delta >= Decimal("0.005") and abs(delta % Decimal("0.01") - Decimal("0.005")) > Decimal("0.000001"):
        unit = "point" if f"{delta:.2f}" == "1.00" else "points"
        magnitude = f"{delta:.2f} percentage {unit}"
        points = f" ({'+' if pooled > own else '−'}{magnitude})"
    movement = f"{verb} from {own:.2f}% to {pooled:.2f}%{points}"
    change = f"The weight change for {name}" if both else f"The weight for {name} {movement}"
    detail = f"At {rate} per {entity}, that {action} {contribution}."
    if both and detail in said:
        return ""
    if points and (worked or (not both and contribution in nearby and rate not in nearby)):
        # A worked product uses the signed share as a fraction. Both displayed
        # operands are rounded, so never present this as an exact equality.
        fraction = (pooled - own) / 100
        ratio = f"{fraction:.6f}".replace("-", "−")
        if worked:
            direction = "downward" if effect < 0 else "upward"
            role = "largest offset" if offset else f"largest {direction} contribution"
            lead = f"The weight {movement}" if not both else f"The weight {verb} by {magnitude}"
            return (f"**{name}** · {lead}. The {role} is "
                    f"{ratio} × {rate} ≈ {money(effect, code)} per {entity}.")
        return f"{change}. Its contribution is {ratio} × {rate} ≈ {money(effect, code)} per {entity}."
    if contribution in nearby:
        if both:
            return f"{change} applies to an average of {rate} per {entity}."
        return f"{change}, with the average held at {rate} per {entity}."
    direction = "downward" if effect < 0 else "upward"
    role = "largest offset" if offset else f"largest {direction} contribution"
    # Keep the numbers when the lead already identifies the contributors.
    identified = re.search(r"\b(?:largest|biggest|strongest|main|led by|offsets?|driver|contributor)\b", nearby, re.I)
    if not identified:
        weight = "Its weight change" if both else f"Its weight {movement}"
        change = f"{name} accounts for the {role}. {weight}"
    if both:
        return f"{change} {action} {contribution} at {rate} per {entity}."
    return f"{change}. {detail}"


def weighting_note(question, columns, rows, said="", *, groups=None):
    """Explain the largest component on either side of the net change, skipping ties.

    Only called with the scoped breakdown that passed the two-grid reconciliation.
    Use the verified money values, not arithmetic on rounded display percentages.
    """
    if (not wants_steps(question, said) or not columns or len(columns) != 9 or not rows or len(rows) < 2
            or not all(isinstance(c, str) for c in columns)
            or any(not isinstance(r, (list, tuple)) or len(r) != 9 for r in rows)):
        return ""
    dim, count, _, _, _, amount, group, _, _ = columns
    code = amount.rsplit("_", 1)[-1]
    if (code not in CURRENCY_CODES or not re.fullmatch(r"[a-z][a-z_0-9]*", dim)
            or not re.fullmatch(r"[a-z][a-z_]*_count", count)
            or list(columns[2:6]) != ["pooled_share_pct", f"{group}_share_pct", f"{dim}_mean_{code}",
                                      f"mix_adjustment_{code}"]
            or list(columns[7:]) != [f"{group}_total_effect_{code}", "reconciliation_delta"]):
        return ""
    entity = count.removesuffix("_count").replace("_", " ")
    owner = category(rows[0][6])
    net = finite_amount(rows[0][7], signed=True)
    if not owner or net is None or abs(net) < Decimal("0.005"):
        return ""
    parts = []
    for row in rows:
        values = tuple(finite_amount(v, signed=True) for v in row[2:6])
        if (row[6] != rows[0][6] or finite_amount(row[7], signed=True) != net or finite_amount(row[8]) != 0
                or not category(row[0]) or any(v is None for v in values)):
            return ""
        parts.append((row[0], row[1], *values))
    parts.sort(key=lambda r: abs(r[5]), reverse=True)
    # A single large loss can itself be the offset to several smaller gains.
    # Label direction relative to the net change, not the first row.
    worked = bool(re.search(r"\b(?:step[ -]by[ -]step|worked example|show (?:the |your )?(?:math|arithmetic|working))\b",
                            question or "", re.I))
    explanations = []
    for offset in (False, True):
        candidates = [r for r in parts if (r[5]*net < 0) == offset and r[5]]
        if not candidates:
            continue
        if len(candidates) > 1 and candidates[0][5] == candidates[1][5]:
            return ""
        part = _explain(candidates[0], entity, code, said, offset=offset, worked=worked)
        if part and part not in said:
            explanations.append(part)
    if not explanations and groups is None:
        return ""
    intro = (f"For {owner}, each category’s weight changes from its share of this group’s {entity}s "
             "to its share across all groups. "
             f"We multiply that change by the category’s original average per {entity}.")
    if intro in said:
        return ""
    steps = [intro, *explanations]
    if groups is not None:
        # Identify the observed and standardized means by their aliases, never by rank.
        if groups["columns"][:5] != [group, count, f"observed_mean_{code}",
                                     f"standardized_mean_{code}", f"signed_adjustment_{code}"]:
            return ""
        top = next((r for r in groups["rows"] if r[0] == rows[0][6]), None)
        if top is None:
            return ""
        n, observed, adjusted, change = [finite_amount(x, signed=True) for x in top[1:5]]
        if None in (n, observed, adjusted, change) or n <= 0 or change != net:
            return ""
        if not explanations:
            # Both main contributions are already clear. Work one level back to the counts.
            label, count_value, _, own, _, _ = parts[0]
            steps.append(f"**{category(label)}** accounts for {Decimal(str(count_value)):,} of "
                         f"{owner}’s {n:,} {entity}s. That gives its original weight of {own:.2f}%.")
        if worked and len(parts) > 2:
            positive = sum((r[5] for r in parts if r[5] > 0), Decimal(0))
            negative = sum((r[5] for r in parts if r[5] < 0), Decimal(0))
            # These subtotals are computed from six-decimal cells. Skip them
            # if the uncertainty could change the final displayed cent.
            margin = Decimal("0.0000005") * len(parts)
            if (positive >= Decimal("0.005") and negative <= Decimal("-0.005")
                    and all(abs(abs(n) % Decimal("0.01") - Decimal("0.005")) > margin
                            for n in (positive, negative))):
                steps.append(f"**Combine all categories** · Increases total {money(positive, code)} per {entity} "
                             f"and decreases total {money(-negative, code)}. "
                             f"{difference(positive, -negative, code, result=net)} per {entity}.")
        steps.append(f"**Check the total** · The {len(parts)} contributions sum to the difference "
                     f"between the standardized and original averages before rounding. "
                     f"{difference(adjusted, observed, code, result=net)} per {entity}.")
    return numbered(steps)

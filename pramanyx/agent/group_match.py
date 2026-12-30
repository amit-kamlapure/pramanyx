"""Explicit shared dimensions between two independently authorized scopes."""

from __future__ import annotations

import math
import re
from decimal import Decimal, localcontext
from dataclasses import dataclass

from pramanyx.security.pii import MASKED_VALUE


class Hold(ValueError):
    """A bounded, user-readable refusal."""


HELP = (
    "Name two sources and one approved measure each. End with "
    "“on Source A.field = Source B.field as Region”. "
    "To see eligible fields, ask “Show match fields for Source A and Source B”."
)
_INTENT = re.compile(
    r"\b(?:join(?:ing|ed|s)?|match(?:ing|ed)?|align(?:ed)?|shared (?:business )?identit(?:y|ies))\b"
    r"|\.\w+\s*=",
    re.I,
)


@dataclass(frozen=True)
class Identity:
    label: str
    # Stored in resolved scope order, independent of the model's reading order.
    fields: tuple[str, str]
    request: str
    approval: str = ""


def scope_key(scope):
    return scope["connection"], scope.get("canvas_id") or "", scope.get("schema") or ""


# A negative constraint on one query must not switch it to cross-source matching.
# Keep explicit field equalities and any independent positive join request intact.
_NEGATED_JOIN = re.compile(
    r"\b(?:without|no|avoid|do not|don['’]t)\s+(?:(?:a|any|the)\s+)?"
    r"(?:(?:[\w-]+\s+)?filter\s+(?:or|and)\s+)?"
    r"(?:(?:[\w-]+)\s+)?join(?:s|ing|ed)?\b", re.I,
)


def requested(text):
    return bool(_INTENT.search(_NEGATED_JOIN.sub(" ", text)))


def join_audit(text: str) -> bool:
    """A join mentioned as a risk to a measure, only for one resolved scope."""
    intents = list(_INTENT.finditer(_NEGATED_JOIN.sub(" ", text)))
    if len(intents) != 1 or intents[0][0].casefold() != "join":
        return False
    return bool(
        re.search(r"\b(?:a|the|this|an)\s+(?:[\w-]+\s+){0,2}join\b", text, re.I)
        and re.search(r"\b(?:distort|inflat|overstat|overcount|duplicat|double[- ]?count|fan[- ]?out)\w*", text, re.I)
        and not re.search(r"\b(?:sources?|canvases|connections?|warehouses?|cross[- ]source)\b", text, re.I)
    )


def resolve(question, previous, scopes, *, lookup=None):
    """Parse a single qualified equality against already authorized names, never inferred aliases."""
    turns = [*previous.split("\nThen: "), question]
    if not any(requested(turn) for turn in turns):
        return None
    if len(scopes) != 2:
        if len(scopes) == 1 and not previous and join_audit(question):
            return None
        if len(scopes) == 1 and not re.search(
            r"\bjoin\b|\.\w+\s*=|match fields|shared (?:business )?identit|\bmatch\b.*\bwith\b",
            question,
            re.I,
        ):
            return None
        raise Hold(HELP)
    names = [s["name"].strip() for s in scopes]
    if len({n.casefold() for n in names}) != 2:
        raise Hold("Choose two sources with distinct names.")
    sources = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    discovery = re.fullmatch(
        rf"\s*show match fields for ({sources}) and ({sources})[.?!]?\s*",
        question,
        re.I,
    )
    if not previous and discovery:
        if len({n.casefold() for n in discovery.groups()}) != 2:
            raise Hold(HELP)
        return "fields"

    if any(
        re.search(
            r"\b(?:(?:left|right|full|outer|cross|anti|raw|row)\s+(?:outer\s+)?join|fuzzy|unmatched|row[- ]level)\b",
            turn,
            re.I,
        )
        for turn in turns
    ):
        raise Hold("Only exact inner matches of aggregated groups are supported.")
    side = rf"({sources})\.([A-Za-z_][A-Za-z0-9_]*)"
    clause = re.compile(
        rf"\b(?:on|using|by|map)\s+{side}\s*=\s*{side}"
        r"(?:\s+as\s+([^\W\d][\w -]{0,47}))?[.?!]?\s*$",
        re.I,
    )
    mappings = []
    for turn in turns:
        calendar = re.fullmatch(
            r"((?:match|join) .+?) (?:by|on) (?:the )?(calendar month|month of (?:the )?year)[.?!]?",
            turn.strip(),
            re.I,
        )
        if calendar:
            seasonal = calendar[2].lower().startswith("month")
            field = "month_of_year" if seasonal else "calendar_month"
            if any(
                not any(
                    m["match_fields"].get(field)
                    == ("seasonal month" if seasonal else "month")
                    for m in scope["catalog"]
                )
                for scope in scopes
            ):
                raise Hold(
                    "Both sources need an approved date. Seasonal totals also need additive measures."
                )
            mappings.append(Identity("Month", (field, field), calendar[1]))
            continue
        named = re.search(
            r"\busing (?:my )?shared (?:business )?identity ([^\W\d][\w -]{0,47})[.?!]?\s*$",
            turn,
            re.I,
        )
        if named:
            if not lookup or re.search(
                r"\.\w+\s*=|shared (?:business )?identity", turn[: named.start()], re.I
            ):
                raise Hold(HELP)
            mappings.append(
                lookup(scopes, named[1].strip(), turn[: named.start()].strip())
            )
            continue
        match = clause.search(turn)
        if not match:
            if re.search(r"\.\w+\s*=", turn):
                raise Hold(HELP)
            continue
        if re.search(r"\.\w+\s*=", turn[: match.start()]):
            raise Hold(HELP)
        a, x, b, y, label = match.groups()
        fields = {a.casefold(): x, b.casefold(): y}
        if fields.keys() != {n.casefold() for n in names}:
            raise Hold(HELP)
        left, right = (fields[n.casefold()] for n in names)
        mappings.append(
            Identity(
                (label or "Shared group").strip(),
                (left, right),
                turn[: match.start()].strip(),
            )
        )
    if len(mappings) != 1:
        raise Hold(HELP)
    identity = mappings[0]
    eligible(scopes, identity.fields)
    return identity


def eligible(scopes, fields):
    """Re-evaluate on the live permission-filtered catalogs, even for a saved name."""
    families = []
    for scope, field in zip(scopes, fields, strict=True):
        kinds = {
            metric["match_fields"][field]
            for metric in scope["catalog"]
            if field in metric["match_fields"]
        }
        if not kinds:
            raise Hold(
                "That mapping needs a readable category on each approved measure. "
                + HELP
            )
        families.append(kinds)
    if families[0].isdisjoint(families[1]):
        raise Hold(
            "These fields have incompatible types. Choose two categories of the same type."
        )


def exact_readings(identity, items):
    """Bind the entire simple request by title, with no model interpretation of names."""
    prefix = re.fullmatch(r"(?:match|join)\s+(.+)", identity.request, re.I)
    if not prefix or re.search(
        r"\b(?:for|in|during|where|since|before|after|last|top|bottom|and|or|with|by|\d+)\b",
        identity.label,
        re.I,
    ):
        return None
    text = prefix[1].casefold()
    readings = [
        (key, f"{m['label']} from {scope['name']}".casefold())
        for key, (scope, m) in items.items()
    ]
    pairs = [
        (a, b)
        for a, first in readings
        if text.startswith(first + " with ")
        for b, second in readings
        if text == first + " with " + second
    ]
    if len(pairs) > 1:
        raise Hold("A measure name is ambiguous. Choose narrower Data Canvases.")
    return pairs[0] if pairs else None


def choices(scopes):
    """Discovery returns scoped metadata only. Shared type alone never establishes identity."""
    rows = [
        [metric["label"], name, family, scope["name"]]
        for scope in scopes
        for metric in scope["catalog"]
        for name, family in metric["match_fields"].items()
    ]
    if len({r[3] for r in rows}) != 2:
        raise Hold("Both sources need an approved measure with a readable category.")
    if len(rows) > 240:
        raise Hold("More than 240 fields. Use narrower Data Canvases.")
    return (
        "Choose one field of the same type from each source and confirm they mean the same thing.",
        rows,
        [],
        ["Listed readable categories of approved measures. No group values were read."],
    )


def _groups(pairs):
    values = {}
    skipped = 0
    for key, value in pairs:
        # The guarded statement door can serialize SQL NULL as the string NULL.
        if key is None or not key.strip() or key.strip().casefold() in {"null", "none"}:
            skipped += 1
            continue
        if key.strip().casefold() == MASKED_VALUE.casefold() or key in values:
            raise Hold("A group was masked or ambiguous. No groups were matched.")
        values[key] = value
    return values, skipped


def render(identity, sides, tables, reasons):
    """Intersect whole, verified breakdowns. No normalization, fan-out or arithmetic."""
    left, right = sides
    a, missing_a = _groups(left["groups"])
    b, missing_b = _groups(right["groups"])
    seasonal = left.get("family") == right.get("family") == "seasonal month"
    monthly = left.get("family") == right.get("family") == "month"
    if seasonal:
        # Explicit seasonal request only. Both sources proved the reading is
        # additive and the calendar breakdown complete before this operation.
        def rollup(groups, side):
            totals = {}
            if groups:
                dates = (
                    min(groups)
                    if len(groups) == 1
                    else f"{min(groups)} to {max(groups)}"
                )
                side["label"] += f" · {dates}"
            with localcontext() as ctx:
                ctx.prec = 64
                for stamp, amount in groups.items():
                    month = stamp[-2:]
                    totals[month] = totals.get(month, Decimal(0)) + Decimal(str(amount))
            values = {}
            for key, total in totals.items():
                amount = (
                    int(total) if total == total.to_integral_value() else float(total)
                )
                # A decimal sum of floating-point values need not round-trip
                # through a JSON number. Allow one correctly rounded conversion,
                # rejecting overflow, underflow and unsafe integer magnitudes.
                if (
                    not total.is_finite()
                    or abs(total) > 2**53 - 1
                    or (total and not amount)
                    or (
                        isinstance(amount, float)
                        and abs(Decimal.from_float(amount) - total)
                        > Decimal.from_float(math.ulp(amount)) / 2
                    )
                ):
                    raise Hold("A seasonal total cannot be displayed accurately.")
                values[key] = amount
            return values

        a, b = rollup(a, left), rollup(b, right)
        reasons.append(
            "Summed each source’s approved monthly values across years before matching calendar months."
        )
    keys = sorted(a.keys() & b.keys())
    coverage = " ".join(
        f"{count} only in {source}."
        for count, source in (
            (len(a) - len(keys), left["source"]),
            (len(b) - len(keys), right["source"]),
        )
        if count
    )
    if missing_a + missing_b:
        coverage += f" Excluded {missing_a + missing_b} blank or null-like groups."
    if not keys:
        if monthly and a and b:

            def span(groups):
                return (
                    min(groups)
                    if len(groups) == 1
                    else f"{min(groups)} to {max(groups)}"
                )

            raise Hold(
                f"No shared months. {left['source']} ({span(a)}) and "
                f"{right['source']} ({span(b)}) cover different periods. "
                "For seasonal totals across years, try matching by month of year."
            )
        raise Hold(
            "No exact nonblank groups matched. Check the mapped categories, dates and filters."
        )
    if len(keys) > 120:
        raise Hold(
            "More than 120 matched groups. Narrow the dates or filters on both measures."
        )
    mapping = " = ".join(f"{s['source']}.{s['dimension']}" for s in sides)
    origin = "Your saved mapping" if identity.approval else "Your mapping"
    reasons.append(
        f"{origin} for {identity.label} · {mapping}. Matched exact group values after aggregation."
    )
    rows = [
        [side["label"], values[key], side["unit"], side["source"], key, identity.label]
        for key in keys
        for side, values in ((left, a), (right, b))
    ]
    if seasonal:
        months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
        for row in rows:
            row[4] = months[int(row[4]) - 1]
        identity_label = f"{identity.label} · Seasonal totals across years"
    else:
        identity_label = identity.label
    if len(a) == len(b) == len(keys) and not (missing_a or missing_b):
        coverage = ""
    headline = f"{identity_label} · {len(keys)} matched {'group' if len(keys) == 1 else 'groups'}. {coverage}".rstrip()
    return headline, rows, list(dict.fromkeys(tables)), reasons

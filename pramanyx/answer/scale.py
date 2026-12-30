"""Give a result scale using only a part and a measured base in that same result.

Never sum a displayed (possibly truncated) grid to infer a denominator. Never
read an earlier conversation's rows: its filters or reader may have changed.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from pramanyx.answer.written import written_figures

SCALE_RULE = (
    "Put one useful comparison in the answer now, before suggesting further work. "
    "For a subgroup's count and value within a clearly defined population, measure both "
    "that subset and its full base in the SAME SELECT using conditional aggregation. "
    "Use paired aliases subset_<measure> and total_<measure> for each additive metric "
    "(e.g. subset_units, total_units). Keep identical dates, units, eligibility, grain "
    "and deduplication. Vary only subgroup membership. Name the base in prose. "
    "For overlap or membership checks include the eligible count even if there are zero matches. "
    "Distinguish an empty base from no matches. State how many were checked. "
    "On a one-row comparison use the entity plural for counts and a currency suffix "
    "for money. Compare value per counted entity, never per order unless counting orders. "
    "For a ranking by an additive measure, use these same paired aliases for the group "
    "amount and the full total computed before limiting rows. Never infer a total from displayed rows. "
    "For a requested reconciliation of groups, return one signed <measure>_change "
    "per group plus a Total row in the same result. For rates, use a percentage-point gap in SQL. "
    "Respect requested output limits and exact columns. Never widen access, add a "
    "separate query for context, or guess missing figures."
)
LENGTH_LIMIT = re.compile(r"\b(?:just (?:the |a )?(?:answer|number|figure|table|sql)|"
                    r"(?:table|numbers?|figures?|sql|answer|rows?|json|csv) only|"
                    r"(?:no|without) (?:context|explanation|commentary|prose|percentages?|shares?)|"
                    r"one (?:word|sentence|line)|only (?:return|show|give))\b", re.I)
_NONADDITIVE = re.compile(r"\b(?:avg|average|median|rate|ratio|pct|percent|percentage|share|"
                         r"margin|growth|change|delta|rank|per|id|key|index|score|date|year|p\d+)\b")
CURRENCY_CODES = {"usd", "eur", "gbp", "inr", "jpy", "cad", "aud", "chf"}


def scale_rule(question: str) -> str:
    if LENGTH_LIMIT.search(question or ""):
        return ""
    if asks_unit_comparison(question):
        return SCALE_RULE + (
            " For a subgroup versus everyone, return a single row. Alongside the two count and two "
            "amount columns, return both ratios as subset_<measure>_per_<entity>_<currency> and "
            "total_<measure>_per_<entity>_<currency> to two decimals. The total includes the subgroup. "
            "Compute eligibility and distinct dimension membership over ALL filtered rows, separately "
            "from the amount counted once per key. Aggregate each branch to the entity before joining. "
            "Do not pick a representative dimension value or sum amounts after a one-to-many join. "
            "Count keys with conflicting identities or amounts as conflicting_keys in this same row. "
            "Use result_status for empty populations."
        )
    return SCALE_RULE


def asks_unit_comparison(question):
    """The requested benchmark includes the subgroup, unlike its complement."""
    q = question or ""
    return bool(re.search(r"\bper\s+\w+", q, re.I)
                and re.search(r"\b(?:versus|vs|compar\w*|against)\b", q, re.I)
                and re.search(r"\b(?:with|to|vs\.?|versus|against)\s+(?:that of |those of )?(?:the )?(?:all|overall)\b",
                              q, re.I))


def finite_amount(value, *, signed=False):
    try:
        n = Decimal(str(value))
    except (ValueError, InvalidOperation):
        return None
    return n if n.is_finite() and (signed or n >= 0) and abs(n) < Decimal("1e20") and n.as_tuple().exponent >= -12 else None


def _label(metric: str) -> str:
    words = metric.split("_")
    if words[-1] in CURRENCY_CODES:
        words.pop()
    if words and words[-1] == "count" and len(words) > 1:
        words.pop()
        if not words[-1].endswith("s"):
            words[-1] += "s"
    return " ".join(w.upper() if w in {"gmv", "arr", "mrr", "acv", "q1", "q2", "q3", "q4"} else w for w in words)


_ENTITIES = {"customer", "buyer", "order", "account", "member", "user", "vendor", "unit",
             "transaction", "subscriber", "visit", "ticket", "session", "shipment", "item", "sale"}
_AMOUNTS = {"gmv", "sales", "revenue", "spend", "cost", "value", "amount", "fees", "refunds",
            "net_sales", "gross_sales", "order_value", "net_revenue", "gross_revenue"}


def _visible_facts(parts):
    """Read the current card only. Its text can suppress an extra, never supply a figure."""
    for part in parts or ():
        if not isinstance(part, dict) or part.get("kind") != "fact_set":
            continue
        for fact in part.get("facts") or ():
            if isinstance(fact, dict) and fact.get("label") and fact.get("value") is not None:
                yield f'{fact["label"]} {fact["value"]}'.lower().replace("_", " ")


def _metric_mentions(facts, label):
    # Match the measure as well as the figure. Identical percentages for
    # different measures are common and carry different information.
    pattern = re.compile(rf"\b{re.escape(label.lower().removesuffix('s'))}s?\b")
    return " ".join(f for f in facts if pattern.search(f))


def comparison_card(question, columns, rows, headline, narrative):
    """Recognize a complete subgroup comparison and supply its missing context.

    The guarded lookup has already written the answer. Require independent
    agreement between both unit values and their underlying pairs. A partial
    result, a different denominator or a caption still needs the conversation.
    """
    if (not asks_unit_comparison(question) or LENGTH_LIMIT.search(question) or not narrative
            or len(rows) != 1 or len(columns) != len(rows[0]) or not all(isinstance(c, str) for c in columns)):
        return None
    values = dict(zip((c.lower() for c in columns), rows[0]))
    requires_key_check = re.search(r"\bonce per\b|\bdeduplicat\w*", question, re.I)
    conflicts = values.get("conflicting_keys", None if requires_key_check else 0)
    if len(values) != len(columns) or finite_amount(conflicts) != 0:
        return None
    values.pop("conflicting_keys", None)
    if str(values.pop("result_status", "ok")).strip().lower() != "ok":
        return None
    counts = [k[7:-1] for k in values if k.startswith("subset_") and k.endswith("s") and k[7:-1] in _ENTITIES]
    amounts = [k[7:] for k in values if k.startswith("subset_") and k[7:-4] in _AMOUNTS
               and k[-4] == "_" and k[-3:] in CURRENCY_CODES]
    if len(values) != 6 or len(counts) != 1 or len(amounts) != 1:
        return None
    entity, amount = counts[0], amounts[0]
    measure, code = amount.rsplit("_", 1)
    if not re.search(rf"\bper\s+{entity}\b", question, re.I):
        return None
    keys = (entity + "s", amount, f"{measure}_per_{entity}_{code}")
    cells = [finite_amount(values.get(prefix + k)) for k in keys for prefix in ("subset_", "total_")]
    if not all(cells):
        return None
    n, total, value, whole, avg, overall = cells
    if (not n < total or n != int(n) or total != int(total) or value > whole
            or abs(value / n - avg) > Decimal("0.005") or abs(whole / total - overall) > Decimal("0.005")):
        return None
    # Match complete displayed values, not a substring of another amount or a percentage.
    def figures(text):
        return {finite_amount(x) for x in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?!\w|\.\d|\s*%)",
                                               text.replace(",", "").replace("*", ""))}

    lead = figures(headline)
    visible = lead | figures(narrative)
    if not lead.intersection({n, value, avg, overall}) or not {n, value, avg, overall} <= visible:
        return None
    label = _label(amount)
    label = label[0].upper() + label[1:]
    facts = []
    if total not in visible:
        facts.append({"label": f"All eligible {entity}s", "value": f"{total:,}"})
    if whole not in visible:
        facts.append({"label": f"Total {label}", "value": written_figures(f"{whole:,.2f} {code.upper()}")})
    gap = (value * total / (whole * n) - 1) * 100
    if avg != overall and abs(gap) >= Decimal("0.005") and not already_said(abs(gap), headline + " " + narrative):
        direction = "higher" if gap > 0 else "lower"
        facts.append({"label": f"{label} per {entity} vs. overall", "value": f"{abs(gap):,.2f}% {direction}"})
    return {"kind": "fact_set", "title": "Overall figures include this group", "facts": facts} if facts else None


def _per_entity(pairs, said, facts):
    if len(pairs) != 2:
        return ""
    counts = [(m, a, b) for m, a, b in pairs if m.endswith("s") and m[:-1] in _ENTITIES]
    amounts = [(m, a, b) for m, a, b in pairs if m.rsplit("_", 1)[0] in _AMOUNTS and m.split("_")[-1] in CURRENCY_CODES]
    if len(counts) != 1 or len(amounts) != 1:
        return ""
    noun, n, total = counts[0]
    metric, v, whole = amounts[0]
    if n != int(n) or total != int(total) or not 0 < n < total or not 0 < v < whole:
        return ""
    # A comparison against the whole and one against the remainder
    # would give the same measure two different baselines.
    measure = _label(metric)
    covered = _metric_mentions(facts, measure)
    unit = rf"\bper[ -]+{noun[:-1]}s?\b|/\s*{noun[:-1]}s?\b|\b(?:avg\.?|average) {noun[:-1]}\b"
    if re.search(unit, said, re.I) or re.search(unit, covered):
        return ""
    first, rest = v / n, (whole - v) / (total - n)
    if round(first, 2) == round(rest, 2):
        return ""
    code = metric.split("_")[-1].upper()
    return written_figures(f"{measure[0].upper() + measure[1:]} per {noun[:-1]} averaged {first:,.2f} {code} in this group "
                           f"versus {rest:,.2f} {code} for the remaining {noun}.")


def _offset(names, rows, said):
    """Compare opposing contributions only when a labelled overall row reconciles."""
    changes = []
    for i, name in enumerate(names):
        tokens = [t for t in name.split("_") if t not in CURRENCY_CODES]
        if "change" not in tokens and "delta" not in tokens:
            continue
        metric = "_".join(t for t in tokens if t not in ("change", "delta"))
        if metric in _AMOUNTS or metric.removesuffix("s") in _ENTITIES:
            changes.append(i)
    groups = [i for i, name in enumerate(names)
              if re.search(r"(?:^|_)(?:group|category|cohort|segment|component|region|platform|channel)$", name)]
    if len(changes) != 1 or len(groups) != 1 or len(rows) < 3:
        return ""
    labels = [row[groups[0]] for row in rows]
    if not all(isinstance(k, str) and k.strip() for k in labels):
        return ""
    keys = [k.strip().lower() for k in labels]
    totals = [i for i, k in enumerate(keys) if re.fullmatch(r"(?:grand )?total|overall|all(?: [a-z ]+)?", k)]
    if len(totals) != 1 or len(set(keys)) != len(keys):
        return ""
    values = [finite_amount(row[changes[0]], signed=True) for row in rows]
    if None in values:
        return ""
    net = values.pop(totals[0])
    if net != sum(values) or not min(values) < 0 < max(values):
        return ""
    up = sum(v for v in values if v > 0)
    down = up - net
    pct = 100 * min(up, down) / max(up, down)
    if not Decimal("0.05") < pct < Decimal("99.95") or already_said(pct, said):
        return ""
    return (f"Gains offset {pct:.1f}% of the losses." if net < 0 else
            f"Losses absorbed {pct:.1f}% of the gains.")


def already_said(pct, said):
    return any(abs(Decimal(v) - pct) <= Decimal("0.051") for v in re.findall(r"(\d+(?:\.\d+)?)\s*%", said))


def _allocation_context(names, rows, said):
    """Explain unlike shares with their per-entity amounts, using only a reconciled allocation."""
    if len(names) in (18, 26):
        from pramanyx.answer.allocation import balanced_counts
        if not balanced_counts(names, rows):
            return ""
        # Older receipts predate directional counts. Keep one amount validator.
        names = names[:6] + names[9:]
        rows = [row[:6] + row[9:] for row in rows]
    if len(names) not in (15, 23) or not 3 <= len(rows) <= 20 or rows[-1][0] != "Total":
        return ""
    count = re.fullmatch(r"eligible_([a-z_]+)_count", names[6])
    code = names[3].rsplit("_", 1)[-1]
    if not count or code not in CURRENCY_CODES or not all(c.endswith("_retained_" + code) for c in names[1:3]):
        return ""
    entity = count[1]
    if names[3:10] != [f"incoming_retained_{code}", f"outgoing_retained_{code}", f"net_change_{code}",
                       f"eligible_{entity}_count", f"moved_{entity}_count",
                       "moved_amount_share_pct", f"moved_{entity}_share_pct"]:
        return ""
    if names[10:15] != [f"{m}_reconciliation_delta" for m in ("original", "new", "incoming", "outgoing", "net")]:
        return ""
    total = [finite_amount(v) for v in rows[-1][1:15]]
    if None in total or any(total[9:]):
        return ""
    whole, new, moved, outgoing, delta, n, k, value_pct, count_pct = total[:9]
    if (whole != new or moved != outgoing or delta or not 0 < moved < whole
            or k != int(k) or n != int(n) or not 0 < k < n):
        return ""
    # The measured total supplies the denominator. Peer rows only confirm
    # completeness, and cannot be used to reconstruct a missing total.
    labels = [r[0] for r in rows]
    if not all(isinstance(x, str) and x.strip() for x in labels) or len(set(labels)) != len(labels):
        return ""
    flows = [[finite_amount(v, signed=True) for v in r[1:6]] for r in rows[:-1]]
    if any(None in r or r[1]-r[0] != r[4] or r[2]-r[3] != r[4] for r in flows):
        return ""
    if [sum(col) for col in zip(*flows)] != total[:5]:
        return ""
    if (abs(100*moved/whole - value_pct) > Decimal("0.000001")
            or abs(100*k/n - count_pct) > Decimal("0.000001")
            or round(value_pct, 2) == round(count_pct, 2)):
        return ""
    first, rest = moved / k, (whole - moved) / (n - k)
    if len(names) > 15:
        if names[15:] != [f"switched_avg_retained_{code}", f"unchanged_avg_retained_{code}",
                          f"unchanged_{entity}_count", f"unchanged_retained_{code}", "share_gap_pp",
                          f"total_gross_{code}", f"total_deductions_{code}", "retention_reconciliation_delta"]:
            return ""
        extra = [finite_amount(v, signed=True) for v in rows[-1][15:]]
        if None in extra:
            return ""
        avg, other, unchanged, remaining, gap, gross, deducted, check = extra
        if (check or gross - deducted != whole or unchanged != n-k or remaining != whole-moved
                or abs(avg-first) > Decimal("0.000001") or abs(other-rest) > Decimal("0.000001")
                or abs(gap - (100*moved/whole - 100*k/n)) > Decimal("0.000001")):
            return ""
    visible = said.replace(",", "")
    if (round(first, 2) == round(rest, 2)
            or any(f"{v:.2f}" in visible for v in (first, rest))):
        return ""
    noun = entity if entity in _ENTITIES | {"bill", "invoice", "contract", "payment"} else "record"
    dimension = names[0] if names[0] in {"team", "channel", "region", "group", "category", "segment"} else "category"
    # A reader may already have the direction of the comparison. In that
    # case supply just the two measured averages, without explaining it again.
    if describes_average(said):
        return written_figures(
            f"Per {noun}, that was {first:,.2f} {code.upper()} for those that changed "
            f"{dimension} versus {rest:,.2f} {code.upper()} for those that stayed."
        )
    direction = "higher" if first > rest else "lower"
    return written_figures(
        f"The value share was {direction} because {noun}s that changed {dimension} averaged "
        f"{first:,.2f} {code.upper()} in retained value, versus {rest:,.2f} {code.upper()} for those that stayed."
    )


def describes_average(said):
    return bool(re.search(r"\b(?:switched|changed|moved|unchanged|stayed|switchers)\b[^.!?]{0,100}"
                 r"\b(?:averag\w*|per [a-z]+|worth)\b|"
                 r"\b(?:averag\w*|per [a-z]+)\b[^.!?]{0,100}\b(?:switched|changed|unchanged|switchers)\b",
                 said, re.I))


def requests_allocation_notes(question):
    return bool(scale_rule(question)
                and re.search(r"\b(?:shares?|percentages?|proportions?|pct)\b|%", question, re.I)
                and re.search(r"\breconcil", question, re.I))


def allocation_notes(question, columns, rows, said=""):
    """Compose requested portfolio checks from one validated, complete allocation only."""
    if len(columns) not in (18, 26) or not requests_allocation_notes(question):
        return ()
    # Eligibility, units, individual flows, totals, shares and any extra
    # columns must pass the same checks as the per-entity explanation.
    if not _allocation_context(columns, rows, ""):
        return ()
    row = rows[-1]
    unit = columns[3].rsplit("_", 1)[-1].upper()
    entity = columns[9][len("eligible_"):-len("_count")]
    if entity not in _ENTITIES | {"bill", "invoice", "contract", "payment"}:
        entity = "record"
    total, moved, n, k = [Decimal(str(row[i])) for i in (1, 3, 9, 10)]
    value_pct, count_pct = 100 * moved / total, 100 * k / n
    gap = value_pct - count_pct
    if abs(gap) < Decimal("0.005"):
        return ()
    direction = "higher" if gap > 0 else "lower"
    if describes_average(said):
        bridge = f"a gap of {abs(gap):.2f} percentage points. Switched"
    else:
        bridge = f"{abs(gap):.2f} percentage points {direction}, because switched"
    comparison = (
        f"Of {n:,} eligible {entity}s, {k:,} switched ({count_pct:.2f}%). They accounted for "
        f"{value_pct:.2f}% of retained value, {bridge} "
        f"{entity}s averaged {moved / k:,.2f} {unit} versus "
        f"{(total - moved) / (n - k):,.2f} {unit} for the {n - k:,} unchanged {entity}s."
    )
    gross = ""
    if len(columns) == 26:
        gross = (f" ({Decimal(str(row[23])):,.2f} {unit} gross less "
                 f"{Decimal(str(row[24])):,.2f} {unit} in deductions)")
    check = (
        f"Both allocations total {total:,.2f} {unit}{gross}. Incoming and outgoing each total "
        f"{moved:,.2f} {unit} across {k:,} {entity}s, leaving zero net change in value and count."
    )
    visible = said.replace(",", "")
    if any(already_said(v, visible) for v in (count_pct, value_pct)):
        comparison = ""
    if f"{total:.2f}" in visible:
        check = ""
    return tuple(written_figures(part) for part in (comparison, check) if part)


def scale_sentence(question, columns, rows, said="", *, parts=()) -> str:
    """Calculate shares and optionally compare unit values from explicit pairs."""
    if not scale_rule(question) or not columns or not rows or not isinstance(said, str):
        return ""
    if not isinstance(rows, (tuple, list)) or len(rows) > 1000 or not isinstance(columns, (tuple, list)):
        return ""
    if not all(isinstance(c, str) for c in columns):
        return ""
    names = [c.lower() for c in columns]
    if len(set(names)) != len(names) or any(not isinstance(r, (tuple, list)) or len(r) != len(names) for r in rows):
        return ""
    # A ranked row by itself may be a top-one preview, not a whole cohort.
    if len(rows) == 1 and any(c in names for c in ("rank", "row_number")):
        return ""
    facts = tuple(_visible_facts(parts))
    if allocation := _allocation_context(names, rows, " ".join((said, *facts))):
        return allocation
    offsets = " ".join(f for f in facts if re.search(r"\b(?:offset|absorbed|covered|recovered)\b", f))
    if len(rows) >= 3 and (offset := _offset(names, rows, said + " " + offsets)):
        return offset
    shares, pairs = [], []
    for i, name in enumerate(names):
        if not name.startswith("subset_"):
            continue
        metric = name[7:]
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,45}", metric) or _NONADDITIVE.search(metric.replace("_", " ")):
            continue
        label = _label(metric)
        if not label or "total_" + metric not in names:
            continue
        visible = said + " " + _metric_mentions(facts, label)
        j = names.index("total_" + metric)
        total = finite_amount(rows[0][j])
        if not total or any(finite_amount(row[j]) != total for row in rows):
            continue
        values = [finite_amount(row[i]) for row in rows]
        if any(v is None or v > total for v in values):
            continue
        if metric.removesuffix("_count").removesuffix("s") in _ENTITIES and any(
                v != int(v) for v in [total, *values]):
            continue
        if len(rows) == 1:
            part = values[0]
            pairs.append((metric, part, total))
            if (not part and metric.endswith("s") and metric[:-1] in _ENTITIES
                    and not re.search(rf"(?<![\d.]){int(total)}(?![\d.])", visible.replace(",", ""))):
                return f"None of the {int(total):,} eligible {label} matched."
        elif len(rows) >= 3 and values == sorted(values, reverse=True) and sum(values) == total:
            # Do not add overlapping populations or an arbitrary pair of rows.
            dimensions = [k for k, key in enumerate(names) if key in {
                "platform", "category", "region", "channel", "country", "market", "brand",
                "product", "segment", "group", "team"}]
            if len(dimensions) != 1:
                continue
            keys = [r[dimensions[0]] for r in rows]
            if not all(isinstance(k, str) and k.strip() for k in keys) or len(set(keys)) != len(keys):
                continue
            part = values[0] + values[1]
        else:
            continue
        pct = part * 100 / total
        if not Decimal("0.05") < pct < Decimal("99.95"):
            continue
        if already_said(pct, visible):
            continue
        shares.append(f"{pct:.1f}% of {label}")
    # The complement is a different denominator, even if the writer
    # expressed the requested comparison as "averaged ... across all".
    per = "" if asks_unit_comparison(question) else _per_entity(pairs, said, facts)
    if not shares:
        return per
    lead = "This group accounted for " if len(rows) == 1 else "The top two groups together accounted for "
    return (lead + " and ".join(shares[:2]) + ". " + per).strip()


def _report_context(question: str, report: dict) -> tuple[str, dict]:
    """Use only cited, final evidence, after filtering, never a hidden diagnostic."""
    if any(report.get(k) for k in ("evidence_status", "stopped", "answered_early", "partial")) or report.get("question_shape") == "check":
        return "", {}
    cited = [e.get("finding_id") for e in report.get("exhibits") or [] if isinstance(e, dict)]
    said = " ".join(str(report.get(k) or "") for k in ("headline", "executive_summary", "closing_summary"))
    for phase in report.get("phases") or []:
        if not isinstance(phase, dict):
            continue
        if phase.get("_hidden") or phase.get("status") in ("failed", "skipped") or phase.get("phase_id") == "intake":
            continue
        for f in phase.get("findings") or []:
            if not isinstance(f, dict) or not f.get("finding_id") or f["finding_id"] not in cited:
                continue
            if any(
                f.get(k) for k in ("_hidden", "error", "trust_caveat", "truncated", "partial")
            ):
                continue
            # A multi-exhibit answer can cite different periods or populations.
            # Never attach an unlabelled average from the first allocation to
            # the whole report. Its author can still cite scoped comparisons.
            if "moved_amount_share_pct" in (f.get("columns") or []) and any(
                    item != f["finding_id"] for item in cited):
                continue
            line = scale_sentence(question, f.get("columns"), f.get("rows"), said)
            if line:
                return line, f
    return "", {}


def report_scale(question: str, report: dict) -> str:
    return _report_context(question, report)[0]


def summary_with_scale(question: str, report: dict) -> str | None:
    """Place the explanation beside the two shares even when the lead covers another finding."""
    line, finding = _report_context(question, report)
    if not line:
        return None
    paragraphs = (report.get("executive_summary") or "").split("\n\n")
    target = 0
    columns = finding["columns"]
    if "moved_amount_share_pct" in columns and len(columns) in (15, 18, 23, 26):
        pos = columns.index("moved_amount_share_pct")
        shares = [finite_amount(v) for v in finding["rows"][-1][pos:pos+2]]
        for i, paragraph in enumerate(paragraphs):
            if paragraph.count("%") >= 2 and all(v is not None and already_said(v, paragraph) for v in shares):
                target = i
                break
    paragraphs[target] = (paragraphs[target].rstrip() + " " + line).strip()
    return "\n\n".join(paragraphs)

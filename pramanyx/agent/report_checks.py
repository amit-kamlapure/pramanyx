"""PE-2 — deterministic post-generation checks on a synthesized report.

The old synthesis prompt spent ~1,700 tokens per call LECTURING about sign
conventions, waterfall sums, grounding, and answering the question asked. These are
correctness CONTRACTS, and a contract belongs in code that verifies, not prose that
hopes: the repo's own benchmark receipt (deterministic guards > LLM machinery on
strong models) is the design authority here.

Each check returns violation sentences naming exactly what to fix — the shape a
one-shot retry can act on. Checks are conservative by construction: a check that
cannot decide says nothing, because a false violation costs a real retry (a whole
model call) and erodes trust in the ones that fire.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from pramanyx.kernel.stage_timer import stage

# Numbers as models write them: 1,234.56 · -18 · 406.08 · 67.6
_NUM_RE = re.compile(r"[-+]?\d[\d,]*\.?\d*")
_ISO_PERIOD = re.compile(r"\b((?:19|20)\d{2})-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?\b")


def _clean_number(token: str) -> str:
    """A matched token as the digits it means.

    🔴 The trailing dot is why this exists (found 2026-09-19 by DS-18, which reuses
    `check_grounding` over a synthesis step's input). `_NUM_RE` ends in `\\.?\\d*`, so a
    figure that ends a SENTENCE is captured with the full stop attached — "903." — and
    "903." is not in an evidence set holding "903". The guard therefore accused correctly
    quoted figures of being fabricated, but ONLY when they fell at the end of a sentence:
    "APAC did 903 orders." passed and "APAC did 903." did not.

    That is the expensive shape of wrong — it fires on where a number sits rather than on
    whether it is true, and this guard's own docstring notes that a false violation costs
    a real retry. `rstrip(".")` is safe for a real decimal: "903.5" does not end in a dot.
    """
    return token.replace(",", "").strip("+-").rstrip(".")
#: Sentence boundaries — the unit a violation is reported in, so the message shows the
#: claim rather than a bare number with no context.
# not after an abbreviation inside a sentence: split after "vs.", one sentence became three fragments and its
# withholding left "$60.99)." standing alone in the answer (theLook, 2026-11-27)
_SENTENCE_RE = re.compile(r"(?<=[.!?])(?<!\bvs\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bapprox\.)(?<!\bincl\.)(?<!\bcf\.)\s+")
#: Compact forms ("$2.1M", "480K") are legitimate roundings of evidence values this
#: module cannot cheaply verify — grounding skips them rather than crying wolf.
_COMPACT_SUFFIX = re.compile(r"[\d.]\s*[KMBkmb]\b")


#: The named statistical pitfalls this codebase enforces, by the number `docs/PITFALLS.md`
#: gives them. One vocabulary for three readers: the narrator prompt cites the numbers it must
#: avoid, every violation string below names the pitfall it caught, and a person reading the
#: report can look the number up. Adding a check means adding its number here and its row
#: there — `tests/unit/test_pitfalls_contract.py` fails if the two drift apart.
PITFALLS = {
    2: "non-significant is not no effect",
    3: "statistically significant is not important",
    11: "a mean from a handful of records is not a finding",
    12: "an effect reported without its size",
    15: "correlation asserted as causation",
    17: "a whole-population claim from a truncated slice",
    32: "a measured quantity replaced by a 0/1 flag",
    36: "a claim the run's own evidence does not contain",
}


def pitfall(number: int) -> str:
    """`#3 (statistically significant is not important):` — the prefix a violation leads with."""
    name = PITFALLS.get(number)
    return f"#{number} ({name}):" if name else f"#{number}:"


class Violation(str):
    """A violation is TWO sentences for TWO readers, and only one of them is this string.

    The string value is the REPAIR INSTRUCTION — second-person, imperative, the shape a
    one-shot model retry can act on ("replace each with the evidence's own value"). The
    `.disclosure` attribute is the READER sentence — third-person, past tense, what a person
    holding the PDF should be told ("One figure in the summary is derived, not quoted").

    Before CA-0 there was only the string, and when the retry could not clear it the
    instruction itself was concatenated into the customer-facing `confidence_justification`
    and rendered into the PDF. A str subclass keeps every existing caller (`" ".join`,
    `"\n- ".join`, logging) byte-identical while carrying the second sentence alongside.
    """

    disclosure: str
    #: The figures a grounding violation found untraced, as the prose wrote them — what
    #: `withhold_untraced` takes out when the repair attempt did not fix them.
    figures: tuple

    def __new__(cls, repair: str, disclosure: str = "", figures: tuple = ()):
        obj = super().__new__(cls, repair)
        obj.disclosure = disclosure or ""
        obj.figures = tuple(figures or ())
        return obj


def reader_disclosure(violations: list, *, repaired: bool = True) -> str:
    """The one sentence the REPORT carries when checks still fail after the repair attempt.

    Built from each violation's `.disclosure`; a plain string (a check that predates the
    Violation type, or a caller that passed its own) falls back to a neutral clause naming
    only the pitfall number, never the instruction text. Empty input → empty string."""
    parts: list[str] = []
    for v in violations or []:
        d = getattr(v, "disclosure", "") or ""
        if not d:
            m = re.match(r"#(\d+)", str(v))
            d = f"a deterministic check flagged the summary (#{m.group(1)})" if m else \
                "a deterministic check flagged the summary"
        d = d.strip().rstrip(".")
        if d and d not in parts:
            parts.append(d)
    if not parts:
        return ""
    # An answer in the analyst's own words (item 3) has no writer and so no repair attempt:
    # the disclosure says what happened, not what happens on the writer's path.
    lead = ("Deterministic checks after the repair attempt: " if repaired
            else "Deterministic checks on this answer: ")
    return lead + "; ".join(parts) + "."


def _float_or_none(s: str) -> Optional[float]:
    """A regex-matched token as a float, or None for the residue the pattern admits
    but float() does not ('.', ''). Expected-case parsing, not a swallowed failure."""
    try:
        return float(s)
    except ValueError:
        value = None
    return value


def _sign(v: float) -> int:
    return (v > 0) - (v < 0)


def _label_sign(label: str) -> Optional[int]:
    """The leading sign of an amount label ('-$287K' → -1, '+$120K' → +1). None when
    the label carries no explicit sign — an unsigned label is a style choice, not a
    provable contradiction."""
    s = (label or "").strip()
    if s.startswith("-"):
        return -1
    if s.startswith("+"):
        return 1
    return None


def check_signs(waterfall: list[dict]) -> list[str]:
    """Within one entry, amount_label and pct_of_total must not contradict."""
    out = []
    for w in waterfall or []:
        ls = _label_sign(str(w.get("amount_label") or ""))
        pct = w.get("pct_of_total")
        if ls is None or not isinstance(pct, (int, float)) or pct == 0:
            continue
        if ls != _sign(float(pct)):
            out.append(Violation(
                f"attribution_waterfall entry '{w.get('cause', '?')}' contradicts itself: "
                f"amount_label '{w.get('amount_label')}' and pct_of_total {pct} carry "
                "opposite signs — a cause pushed the metric one way, give both fields that sign.",
                f"the attribution entry '{w.get('cause', '?')}' carries contradictory signs"))
    return out


def check_waterfall_sums(waterfall: list[dict]) -> list[str]:
    """Signed contributions should account for roughly the whole change."""
    pcts = [float(w.get("pct_of_total")) for w in (waterfall or [])
            if isinstance(w.get("pct_of_total"), (int, float))]
    if len(pcts) < 2:
        return []
    total = sum(pcts)
    if 60.0 <= abs(total) <= 140.0:
        return []
    return [Violation(
        f"attribution_waterfall pct_of_total values sum to {total:.0f} — they should "
        "account for approximately ±100% of the change; add an 'Unexplained / residual' "
        "entry for the missing share instead of leaving it unaccounted.",
        f"the attribution entries account for {total:.0f}% of the change, not ~100%")]


def _question_numbers(question: str) -> list[str]:
    """Specific numeric claims in the question ('is $14', 'dropped 18%') — the things
    a report must engage with to have answered the question. A trailing bare dot is
    sentence punctuation, not a decimal point ('…is $14.' claims 14, not '14.')."""
    out = []
    # ISO calendar components are periods, not asserted amounts. Preserve
    # every number outside the date, including amounts in the same sentence.
    q = _ISO_PERIOD.sub(" ", question or "")
    for m in _NUM_RE.finditer(q):
        n = m.group(0).rstrip(".").strip("+-")
        digits = n.replace(",", "").replace(".", "")
        if not digits or n in ("0",):
            continue
        # a period is no claim (LuxExperience, 2026-11-30: "fiscal year 2025 compared with fiscal year 2024" failed this
        # check on every door and cost each a retry): a year, "the last 30 days", "Q3", "the top 10"
        before, after = q[max(0, m.start() - 12):m.start()].lower(), q[m.end():m.end() + 10].lower()
        if (re.fullmatch(r"(19|20)\d\d", digits) or re.match(r"\s*(days?|weeks?|months?|quarters?|years?|hours?)\b", after)
                or re.search(r"(\bq|\bh|\bfy|\btop|\blast|\bpast|\bnext|\bfirst|\bbottom)\s*$", before)):
            continue
        out.append(n)
    return out


def check_question_addressed(question: str, report_texts: str) -> list[str]:
    """A question that makes a NUMERIC claim ('total revenue is $14') is answered only
    by a report that engages that number — confirming, correcting, or disputing it.
    The $14 specimen's report never mentioned 14 anywhere."""
    q_nums = _question_numbers(question)
    if not q_nums:
        return []
    text_norm = (report_texts or "").replace(",", "")
    missing = [n for n in q_nums if n.replace(",", "") not in text_norm]
    if len(missing) < len(q_nums):
        return []          # it engaged at least one claimed figure — addressed
    figs = ", ".join(q_nums[:3])
    return [Violation(
        f"{pitfall(36)} the question makes a specific numeric claim ({figs}) and the "
        "report never mentions it — confirm the figure, correct it with the measured "
        "value, or state plainly that the premise does not hold.",
        f"the question's own figure ({figs}) was not addressed by the report (#36)")]


def _evidence_number_set(evidence: str) -> set[str]:
    """Every number in the evidence, normalised (commas stripped), plus common
    roundings (0–2 decimals) so '406.083' grounds a written '406.08'.

    A rate is stored as a fraction and written as a percentage, so the SAME number appears
    two ways: the evidence holds `0.8131868131868132` and the report says `81.32`. A
    raw-string comparison called that fabricated and, on the very first live run, shipped
    "these figures do not appear anywhere in FULL EVIDENCE" over three correct figures and
    knocked the report from HIGH to MEDIUM. Each value therefore also enters the set at
    percent scale (and, for a report that quotes the fraction, at fraction scale).
    """
    out: set[str] = set()

    # Zeros after a decimal point only: stripped from a whole number, 60410.18 rounded to "6041", and Q3's true
    # "$60,410" was withheld as untraced, its table row with it (2026-10-03).
    def _bare(text: str) -> str:
        return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"

    def _add_roundings(value: float) -> None:
        for dp in (0, 1, 2):
            out.add(_bare(f"{value:.{dp}f}"))
            out.add(_bare(f"{abs(value):.{dp}f}"))

    for n in _NUM_RE.findall(evidence or ""):
        clean = _clean_number(n)
        if not clean or clean == ".":
            continue
        out.add(clean)
        # Preserve exact SQL decimals at source precision even when prose
        # omits padding zeros beyond the usual two display places.
        out.add(_bare(clean))
        f = _float_or_none(clean)
        if f is None:
            continue
        _add_roundings(f)
        # Cross-scale: a fraction in [-1, 1] is quotable as a percent, and a percent is
        # quotable as the fraction it came from. Bounded to those ranges so an ordinary
        # magnitude (a 406.08 revenue figure) never manufactures a spurious 40608.
        if abs(f) <= 1.0:
            _add_roundings(f * 100.0)
        elif abs(f) <= 100.0:
            _add_roundings(f / 100.0)
    return out


#: Derivation scan bound — the O(n²) pair scan over distinct evidence values. Mirrors
#: pramanyx/explorer/verify.py; 48 distinct values cover any evidence log this module sees.
_DERIVE_CAP = 48


def _evidence_values(evidence: str, cap: int = _DERIVE_CAP) -> list[float]:
    """Distinct numeric values in the evidence, in order of appearance, bounded."""
    out: list[float] = []
    seen: set[float] = set()
    for n in _NUM_RE.findall(evidence or ""):
        clean = _clean_number(n)
        f = _float_or_none(clean) if clean and clean != "." else None
        if f is None:
            continue
        k = round(f, 6)
        if k in seen:
            continue
        seen.add(k)
        out.append(f)
        if len(out) >= cap:
            break
    return out


def _close(a: float, b: float, rel: float = 0.01) -> bool:
    return b != 0 and abs(a - b) <= abs(b) * rel + 1e-6


def _written_tolerance(written: str) -> float:
    """Half a unit in the last place the figure is written to: 8,022 → 0.5, 406.08 → 0.005."""
    decimals = len(written.split(".", 1)[1]) if "." in written else 0
    return 0.5 * 10 ** -decimals + 1e-9


#: What follows a figure written as a percentage.
_PERCENT_AFTER = re.compile(r"\s*(%|percent\b|per cent\b|pp\b|percentage[- ]points?\b|points?\b)", re.I)
#: A figure written with its scale in words ("$1.98 million"): read at that scale, to the precision written.
_SCALE_AFTER = re.compile(r"\s*(thousand|million|billion|mn|bn)\b", re.I)
_SCALES = {"thousand": 1e3, "million": 1e6, "mn": 1e6, "billion": 1e9, "bn": 1e9}

#: What follows a figure written as a multiple ("1.5x", "2.3 times").
_RATIO_AFTER = re.compile(r"\s*(x\b|×|times\b|-?fold\b)", re.I)
#: A significance THRESHOLD ("p > 0.05", "α = 0.01") is a convention the prose states, not a
#: measurement the evidence holds — the p-value measured is what the evidence carries.
_THRESHOLD_BEFORE = re.compile(r"(?:\bp(?:-value)?|α|\balpha)\s*[<>=≤≥]{1,2}\s*$", re.I)


def _derived_from_evidence(v: float, vals: list[float], written: str = "",
                           percent: bool = True, ratio: bool = False) -> bool:
    """True when `v` is arithmetic the evidence licenses: a percent change ((b−a)/a·100, either
    sign) or a share (b/a·100) of two evidence values within 1%, or their raw delta (b−a) to
    the precision `v` is written in.

    This is the credit the explorer's claim-grounding has carried since its first live run
    (`pramanyx/explorer/verify.py`) and the deep path's check did not: the Direkteingabe
    specimen's "+26.8%" — (37,925 − 29,903) / 29,903 — was the ONLY figure #36 flagged, and
    the message then presented the two correct quoted figures beside it as fabrications. A
    model that does correct arithmetic over the evidence is not inventing; refusing the
    arithmetic is the "restriction" half of the Track-A rule, not the "verification" half.

    Item 6 (2026-09-30) narrowed two credits that let a wrong total through once the true one
    is in the evidence. A DIFFERENCE is in the evidence's own units, so it must match to the
    precision it is written in, as a quoted figure must — at 1% a hand-added 1,299,882.88
    passed as "1,299,928.70 minus some row". A CHANGE or SHARE is a percentage, so it licenses
    only a figure written as one (``percent``) — at 1%, any 100 in the evidence made every
    figure near another value "a share of it"."""
    tol = _written_tolerance(written) if written else None
    for a in vals:
        if a == 0:
            continue
        for b in vals:
            if percent and (_close(v, (b - a) / a * 100.0) or _close(v, abs(b - a) / abs(a) * 100.0)
                            or _close(v, b / a * 100.0)):
                return True
            if (abs(v - (b - a)) <= tol) if tol is not None else _close(v, b - a):
                return True
            # a gap between two rates the evidence holds as fractions, written in percentage points: 0.4110 − 0.1951
            # is "a 21.59 percentage-point gap" (LuxExperience, 2026-11-27: a true sentence withheld as untraced)
            if percent and abs(a) <= 1 and abs(b) <= 1 and (
                    (abs(v - abs(b - a) * 100.0) <= tol) if tol is not None else _close(v, abs(b - a) * 100.0)):
                return True
            if ratio and _close(v, b / a):          # "Jeans took 1.5x Sweaters' revenue"
                return True
    return False


def _rounding_residual(segment: str, prose: str, evidence: str, value: float, written: str) -> bool:
    """Only credit a rounding difference proven by two cells and a quoted total in their row."""
    if not re.search(r"\bround(?:ing|ed)\b", segment, re.I) or "." not in written:
        return False
    unit = 10 ** -len(written.partition(".")[2])
    if abs(value) != unit:
        return False
    # A report can state the total in the headline and explain rounding in
    # its reconciliation. The operands and total must still share a result row.
    quoted = {_float_or_none(_clean_number(n)) for n in _NUM_RE.findall(prose)}
    for line in evidence.splitlines():
        cells = [c.strip() for c in line.split(" | ")]
        if not 3 <= len(cells) <= _DERIVE_CAP:
            continue
        nums = [float(_clean_number(c)) for c in cells if _NUM_RE.fullmatch(c)]
        for idx, total in enumerate(nums):
            if total not in quoted or abs(total) <= unit:
                continue
            others = nums[:idx] + nums[idx + 1:]
            if any(abs(abs(total - a - b) - unit) < unit * 1e-7 for i, a in enumerate(others)
                   for b in others[i + 1:] if abs(a) > unit and abs(b) > unit):
                return True
    return False


def _row_pair_sums(evidence: str) -> list[float]:
    """The sum of each two numbers in ONE row of a result table in the evidence (cells joined by
    ` | `) — two stages of one record added up. The fulfilment answer of 2026-10-01 said its
    centres took "3.95 to 4.01 days" from placed to delivered: each centre's two averages added,
    true to the digit, and the sentence was withheld as untraced. Within a row only: a sum across
    rows is a total, and a total is quoted from the TOTAL line or not at all (item 6)."""
    sums: list[float] = []
    for line in (evidence or "").splitlines():
        if " | " not in line:
            continue
        cells = [c.strip() for c in line.split(" | ")]
        nums = [f for f in (_float_or_none(_clean_number(c)) for c in cells if _NUM_RE.fullmatch(c))
                if f is not None]
        sums.extend(a + b for i, a in enumerate(nums) for b in nums[i + 1:])
    return sums


#: How many evidence values a PRECISE figure's difference is sought among (`_precise_difference`).
_DEEP_CAP = 400


def _precise_difference(f: float, written: str, vals: list[float]) -> bool:
    """Whether a figure written to five or more significant digits is exactly — to the precision written — the
    difference of two evidence values. "Revenue increased by $54,294.70" is 412,790.28 − 358,495.58, both in the cited
    result, which sat past the first values the derivation reads (theLook, 2026-11-27: withheld as untraced). At that
    precision a chance match among a few hundred values is negligible, which a percentage at 1% could never claim."""
    digits = len(re.sub(r"\D", "", written).lstrip("0"))
    if digits < 5:
        return False
    tol = _written_tolerance(written)
    ordered = sorted(set(vals))
    import bisect
    for a in ordered:
        for target in (a + abs(f), a - abs(f)):
            i = bisect.bisect_left(ordered, target - tol)
            if i < len(ordered) and abs(ordered[i] - target) <= tol and ordered[i] != a:
                return True
    return False


def _bare_num(f: float) -> str:
    text = f"{f:.6f}".rstrip("0").rstrip(".")
    return text or "0"


_OPERAND = r"[+\-−]?(?:\d{1,3}(?:,\d{3}){1,12}|\d{1,38})(?:\.\d{1,38})?"
_PERCENT_EQUATION = re.compile(
    rf"(?<![\w.,+\-−])(?P<paren>\(\s*)?(?P<num>{_OPERAND})\s*[/÷]\s*(?P<den>{_OPERAND})"
    rf"(?(paren)\s*\))\s*[×*x]\s*(?P<scale>100(?:\.0+)?)\s*[=≈]\s*(?P<pct>{_OPERAND})\s*(?:%|percent\b)",
    re.I)
_ARITHMETIC_OP = r"(?:[+\-−*/÷×=≈]|\bx\b)"


def _percentage_checks(segment: str, evidence: str) -> dict[int, bool]:
    """Verify a worked rate against a pair of distinct cells in one cited row.

    Credit the conversion factor only at its own location. A coincidental
    percentage elsewhere in the evidence cannot rescue incorrect arithmetic.
    """
    from fractions import Fraction

    def number(token: str) -> Fraction:
        return Fraction(token.replace(",", "").replace("−", "-"))

    checks = {}
    for equation in _PERCENT_EQUATION.finditer(segment):
        a, b, pct = map(number, equation.group("num", "den", "pct"))
        places = len(equation["pct"].partition(".")[2])
        # A matching subexpression cannot certify a longer equation.
        partial = (re.search(_ARITHMETIC_OP + r"\s*$", segment[:equation.start()], re.I)
                   or re.match(r"\s*" + _ARITHMETIC_OP, segment[equation.end():], re.I))
        valid = False
        if not partial and b and abs(a * 100 / b - pct) <= Fraction(1, 2 * 10**places):
            lines = evidence.splitlines()
            for i, line in enumerate(lines):
                if " | " not in line or (i + 1 < len(lines) and re.fullmatch(r"-+", lines[i + 1].strip())):
                    continue  # The line above the rule names the columns, including numeric pivot headers.
                cells = [number(c.strip()) for c in line.split(" | ") if re.fullmatch(_OPERAND, c.strip())]
                if a in cells and b in cells and (a != b or cells.count(a) >= 2):
                    valid = True
                    break
        if valid:
            checks[equation.end("scale")] = True
        checks[equation.end("pct")] = valid
    return checks


def _quotes_reconciled_count(segment: str, match: re.Match, counts: frozenset[tuple[str, str]]) -> bool:
    """Credit only a total stated with its measure. It cannot license other arithmetic."""
    before, after = segment[max(0, match.start() - 100):match.start()], segment[match.end():match.end() + 100]
    if not re.search(r"\b(?:reconciles? to|total|overall|combined|together|across all)\b",
                     re.split(r"[;\n]", before)[-1] + " " + re.split(r"[;,\n]", after)[0], re.I):
        return False
    if re.search(r"[€$£¥₹−+-]\s*$", before) or _PERCENT_AFTER.match(after) or _SCALE_AFTER.match(after):
        return False
    value = match.group().replace(",", "").rstrip(".")
    return any(value == total and (re.match(r"\s+" + re.escape(label) + r"\b", after, re.I)
                                   or re.search(r"\b" + re.escape(label) + r"\s*[:=]?\s*$", before, re.I))
               for total, label in counts)


def check_grounding(prose: str, evidence: str, *,
                    reconciled_counts: frozenset[tuple[str, str]] = frozenset()) -> list[str]:
    """Every substantial number in the report's headline prose must exist in the evidence —
    quoted, or DERIVED from it by the arithmetic an analyst is allowed to do.

    This used to scan only `**bold**` spans, because the narrator was told to bold the
    decisive figure and bold was therefore the report's own claim of decisiveness. The
    emphasis is gone from the prompts (it reached the reader on nearly every number, which
    is emphasis on none), so keying on it would leave a guard that matches nothing and
    still looks alive — the failure this codebase has hit before, where a check goes blind
    because its key stopped matching.

    Sentences replace bold spans. The SCOPE is unchanged: the caller passes headline +
    executive summary + closing summary, the three fields where a fabricated figure does
    the most damage. Compact forms ($2.1M) and tiny integers (list ranks, "3 sub-categories")
    are still skipped — unverifiable or trivially coincidental, and a false violation costs a
    real retry.

    CA-0: (1) a figure that is a percent change / share / delta of two evidence values is
    grounded (see _derived_from_evidence); (2) the violation names the FIGURES that failed,
    not the sentences that contain them — the old message quoted whole sentences, so a reader
    saw every correct number in the sentence accused alongside the one that was not."""
    if not prose or not evidence:
        return []
    # A dated observation can support its year label, but its day and month
    # cannot support counts or enter the arithmetic for a derived figure.
    original_evidence = evidence
    evidence = _ISO_PERIOD.sub(r"\1", evidence)
    have = _evidence_number_set(evidence)
    vals = _evidence_values(evidence)
    deep_vals = _evidence_values(evidence, cap=_DEEP_CAP)
    row_sums = _row_pair_sums(evidence)
    bad_figs: list[str] = []
    contexts: list[str] = []
    for original in _SENTENCE_RE.split(prose):
        segment = _ISO_PERIOD.sub(" ", original)
        compact = _COMPACT_SUFFIX.search(segment)
        equations = _percentage_checks(segment, original_evidence) if "100" in segment else {}
        if compact and not equations:
            continue
        # The grounded figures the sentence itself states are operands too: "rose by 1,117 (6,995 vs. 5,878)" derives
        # from the two it quotes, which a long evidence block can hold past the derivation's first values (theLook,
        # 2026-11-27: three true differences withheld).
        stated = [f for f in (_float_or_none(_clean_number(n)) for n in _NUM_RE.findall(segment))
                  if f is not None and (_clean_number(str(f)) in have or _bare_num(f) in have)]
        seg_vals = vals + [f for f in stated if f not in vals]
        for m in _NUM_RE.finditer(segment):
            n = m.group(0)
            clean = _clean_number(n)
            f = _float_or_none(clean) if clean else None
            if m.end() in equations:
                if not equations[m.end()]:
                    if n not in bad_figs:
                        bad_figs.append(n)
                    if original.strip() not in contexts:
                        contexts.append(original.strip())
                continue
            if compact:
                continue
            # A small WHOLE number is a rank, a count of segments or a list number —
            # coincidental and not worth a retry. A small figure written with decimals is a
            # measurement: "approximately 3.98 days across all centres" was an average the
            # model computed itself (2026-10-01), and it went unchecked because it was < 10.
            if f is None or (abs(f) < 10 and "." not in clean):
                continue
            if _THRESHOLD_BEFORE.search(segment[:m.start()]):
                continue
            # "$1.98 million" is the evidence's 1,981,316.41 at its written scale (theLook, 2026-11-27: read as a bare
            # 1.98, a true headline was withheld as untraced at two doors of three)
            scaled = _SCALE_AFTER.match(segment, m.end())
            if scaled:
                k = _SCALES[scaled.group(1).lower()]
                if any(abs(abs(v) - abs(f) * k) <= _written_tolerance(clean) * k for v in vals):
                    continue
            # "406.10" is the evidence's 406.1 written to cents — the set holds it without the zero
            bare = clean.rstrip("0").rstrip(".") if "." in clean else clean
            if clean in have or bare in have or _derived_from_evidence(
                    f, seg_vals, written=clean, percent=bool(_PERCENT_AFTER.match(segment, m.end())),
                    ratio=bool(_RATIO_AFTER.match(segment, m.end()))):
                continue
            if any(abs(f - s) <= _written_tolerance(clean) for s in row_sums):
                continue                    # two values of one row added, to the precision written
            if _precise_difference(f, clean, deep_vals):
                continue                    # a precise figure that is exactly two evidence values apart
            if reconciled_counts and _quotes_reconciled_count(segment, m, reconciled_counts):
                continue
            if _rounding_residual(segment, prose, evidence, f, clean):
                continue
            if clean not in bad_figs:
                bad_figs.append(n.strip("+-"))
            ctx = original.strip()
            if ctx and ctx not in contexts:
                contexts.append(ctx)
    if not bad_figs:
        return []
    figs = ", ".join(bad_figs[:6])
    where = "; ".join(f'"{c[:110]}"' for c in contexts[:2])
    return [Violation(
        f"{pitfall(36)} these figures are neither quoted from nor derived from the evidence: "
        f"{figs} (in {where}) — replace each with the evidence's own value or describe it "
        "qualitatively.",
        f"figures in the summary could not be traced to the evidence, quoted or derived: {figs} (#36)",
        figures=tuple(bad_figs))]


def withhold_untraced(synth: Any, violations: list, question: str = "",
                      record: Optional[list] = None) -> list[str]:
    """A figure the trace check still refuses after the one repair attempt is not published.

    Before item 6 (2026-09-30) it shipped: the Agent answer to "top 10 categories by revenue"
    said the ten made 1,299,882.88 together, the check named the figure, the repair kept it,
    and the only trace of the failure was a clause in the confidence note. Now each sentence
    of the headline, summary or bottom line that states such a figure is taken out, the
    summary says a figure was withheld (withheld is said, never implied), and the violation's
    reader sentence says so in place of repeating the figure. A headline that carried one is
    withheld with it, and the answer has no headline: it used to be replaced by the question,
    which headed the page with a sentence that answered nothing. Returns the figures withheld;
    empty leaves ``synth`` untouched.

    ``record`` receives each sentence taken out, as written — ``{"from", "text", "figures"}``
    — for the report to keep unshown. Without it the sentence was gone: the fulfilment answer
    of 2026-10-01 withheld its opening sentence and nothing said what that sentence had been."""
    held = [v for v in violations or [] if getattr(v, "figures", ())]
    figs = list(dict.fromkeys(fig for v in held for fig in v.figures))
    if not figs:
        return []
    pats = [(fig, re.compile(r"(?<![\d,.])" + re.escape(fig) + r"(?![\d,])")) for fig in figs]

    def _carried(text: str) -> list[str]:
        amounts = _ISO_PERIOD.sub(" ", text or "")
        return [fig for fig, p in pats if p.search(amounts)]

    # What is taken out is a LINE's unit: a table row whole, any other line by its sentences. Cut
    # by sentences alone, an answer's table was one "sentence" from a header cell's "Avg." to the
    # note beneath it, and an untraced figure in the note took the table too (2026-10-01, 22:37).
    def _units(text: str) -> list[list[str]]:
        return [[line] if line.lstrip().startswith("|") else [s for s in _SENTENCE_RE.split(line) if s.strip()]
                for line in text.split("\n")]

    def _kept(text: str, lines: list[list[str]]) -> str:
        kept = []
        for line, units in zip(text.split("\n"), lines):
            stay = [u for u in units if not _carried(u)]
            if not units or len(stay) == len(units):
                kept.append(line)           # untouched, blank lines and table rows as written
            elif stay:
                kept.append(" ".join(u.strip() for u in stay))
        return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()

    fields = {f: str(getattr(synth, f, "") or "") for f in ("executive_summary", "closing_summary")}
    lines = {f: _units(t) for f, t in fields.items()}
    out = [{"from": f, "text": u.strip(), "figures": _carried(u)}
           for f, ls in lines.items() for units in ls for u in units if _carried(u)]
    headline = str(getattr(synth, "headline", "") or "")
    if _carried(headline):
        out.insert(0, {"from": "headline", "text": headline.strip(), "figures": _carried(headline)})
    if not out:
        return []                           # not found where it was reported: say nothing new
    for f, text in fields.items():
        setattr(synth, f, _kept(text, lines[f]))
    if out[0]["from"] == "headline":
        synth.headline = ""
    removed = len(out)
    if record is not None:
        record.extend(out)
    one = len(figs) == 1
    note = (f"{'A figure' if one else 'Some figures'} in this answer could not be traced to the "
            f"query results, so {'the sentence' if removed == 1 else f'the {removed} sentences'} "
            f"stating {'it' if one else 'them'} {'was' if removed == 1 else 'were'} withheld.")
    summary = str(getattr(synth, "executive_summary", "") or "").rstrip()
    # A paragraph of its own under an answer laid out in lines — never the last row of its table.
    synth.executive_summary = (summary + ("\n\n" if "\n" in summary else " ") + note).strip()
    for v in held:
        v.disclosure = "a figure that could not be traced to the query results was withheld (#36)"
    return figs


#: Claim words a noise-level ranking cannot support. Tight on purpose: each asserts that a
#: named value STANDS OUT, which is exactly what a verdict of "not evidence of a difference"
#: denies. Descriptive language ("the highest shown", "tightly clustered") is untouched,
#: because a narrator saying what the rows contain is not overclaiming.
STANDOUT_CLAIM_RE = re.compile(
    r"\bsignificantl?y?\b|\boutliers?\b|\bbottlenecks?\b|\bdrivers?\b|\bdriving\b|\bdriven by\b"
    r"|\blocalized (?:issue|problem|performance)\b|\bunderperform\w*\b|\bproblem areas?\b", re.I)
#: The same words under a negation are the narrator AGREEING with the verdict — "does not
#: suggest a significant performance issue", "not statistically significant", "no outlier",
#: "insignificant". A live run prepended the verdict to two sentences that already said it,
#: because the scan matched the word and never read the three words before it. Prose that
#: agrees is left as written; only an unnegated claim is corrected.
NEGATED_CLAIM_RE = re.compile(
    r"\b(?:not|no|never|neither|nor|nothing|none|without|isn't|aren't|doesn't|don't|wasn't|"
    r"weren't|cannot|can't|hardly|barely)\b(?:\s+\w+){0,3}\s+"
    r"(?:significantl?y?|outliers?|bottlenecks?|drivers?|driving|driven by|"
    r"localized (?:issue|problem|performance)|underperform\w*|problem areas?)\b"
    r"|\binsignificant\w*\b|\bnon-significant\b", re.I)


def makes_unnegated_standout_claim(text: str) -> bool:
    """True when the prose asserts a standout that its own verdict denies — a claim word
    that is NOT inside a negation. Every negated match is removed first, so what remains
    is only the words used affirmatively."""
    stripped = NEGATED_CLAIM_RE.sub(" ", text or "")
    return bool(STANDOUT_CLAIM_RE.search(stripped))



#: The deterministic verdicts a ranking carries when its own order is not evidence. Matched
#: against `stat_note`, which is written by code (`_ranking_noise_caveat`), never by a model —
#: so this key cannot drift the way a phrase-matching guard on model prose would.
_NOISE_VERDICT_RE = re.compile(
    r"not evidence of a difference|not distinguishable from sampling noise|too small to average",
    re.I)
#: A label short enough to collide with ordinary words is not evidence that the finding was
#: cited. Four characters is where "Ilam" and "Marion" clear and "US"/"NM" do not.
_MIN_LABEL_LEN = 4


def check_noise_findings_not_cited(phases: Any, prose: str, headline: str = "") -> list[str]:
    """A standout named in the headline must not come from a ranking the statistics call noise.

    The live specimen: every geographic ranking carried "this ordering is not evidence of a
    difference … the shown groups hold 1–21 records each", the finding-level prose absorbed it
    ("likely driven by low sample sizes"), and the report's own headline still read "driven by
    localized state-level bottlenecks" over `Ilam | 3.2 | 5`. The synthesis was never shown the
    verdicts; now it is, and this verifies that being shown them changed the claim.

    High precision by construction: it fires only on a label that a code-written verdict has
    already flagged, taken from the top rows the narrator would reach for, and only when the
    SENTENCE naming that label makes an unnegated standout claim. The label alone is not
    enough — a live run wrote "delays remain stable, ranging from 0.56 days in South America
    to 0.65 days in Central Asia", a description explicitly framed as stable, and the check
    flagged Central Asia because the name appeared. A correct sentence cannot be retried into
    a different one, so the violation shipped and knocked a right report from HIGH to MEDIUM.
    A label is a word; this check is about claims.

    The HEADLINE is the exception to the sentence rule: a standout claim in the title scopes
    the whole report ("driven by localized state-level bottlenecks" over a summary that then
    names Ilam), so when the headline itself makes an unnegated standout claim, a noise-level
    label anywhere in the prose is cited under it. Before CA-0 this held by accident — the
    headline had no terminal period and fused with the first summary sentence; now that each
    field is its own sentence, the scope is stated instead of inherited.
    """
    if not prose:
        return []
    sentences = [s for s in _SENTENCE_RE.split(prose) if s.strip()]
    headline_claims = bool(headline) and makes_unnegated_standout_claim(headline)
    hits: list[str] = []
    for p in (phases or []):
        if not isinstance(p, dict) or p.get("_hidden"):
            continue
        for f in p.get("findings") or []:
            if not _NOISE_VERDICT_RE.search(str(f.get("stat_note") or "")):
                continue
            for row in (f.get("rows") or [])[:3]:
                if not row:
                    continue
                label = str(row[0]).strip()
                if len(label) < _MIN_LABEL_LEN or _float_or_none(label) is not None:
                    continue
                pat = re.compile(rf"\b{re.escape(label)}\b", re.I)
                if any(pat.search(s) and (headline_claims or makes_unnegated_standout_claim(s))
                       for s in sentences):
                    hits.append(label)
    if not hits:
        return []
    named = ", ".join(list(dict.fromkeys(hits))[:4])
    return [Violation(
        f"{pitfall(11)} the report names {named}"
        + " as standing out, but the finding each comes from carries a statistical verdict that its "
          "ordering is not evidence of a difference — say what the data supports (no group is "
          "distinguishable) or drop the claim; do not present a noise-level ranking as a driver.",
        f"{named} is cited as standing out from a ranking whose order is within noise (#11)")]


#: A p-value as the deterministic verdicts write it: "p = 2.376e-155", "p = 0.07168", "p = 1".
_P_VALUE_RE = re.compile(r"\bp\s*=\s*([0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)")
#: The report asserting that nothing is statistically distinguishable.
_ASSERTS_NOT_SIGNIFICANT_RE = re.compile(
    r"not\s+(?:statistically\s+)?significant|no\s+(?:statistically\s+)?significant"
    r"|statistically\s+insignificant|\binsignificant\b|p\s*[>≥]\s*0?\.05", re.I)


def check_significance_claims(phases: Any, prose: str) -> list[str]:
    """"Not significant" must not be pressed into service to mean "does not matter".

    The live specimen: the report reached the right conclusion — location does not explain
    shipping delay — and justified it with "variations … are not significant (p > 0.05)"
    while the finding it rests on carries **p = 2.376e-155**. The test is overwhelmingly
    significant and the effect is 1.1% of the variation; those are different statements, and
    collapsing them puts a false claim under a true conclusion, where nobody re-checks it.

    Fires only when the report ASSERTS non-significance and a code-written verdict in the
    same run reports a p-value under 0.05 — so a report that says "significant but
    immaterial", or one whose findings really are all null, is untouched.
    """
    if not prose or not _ASSERTS_NOT_SIGNIFICANT_RE.search(prose):
        return []
    smallest = None
    for p in (phases or []):
        if not isinstance(p, dict) or p.get("_hidden"):
            continue
        for f in p.get("findings") or []:
            for m in _P_VALUE_RE.finditer(str(f.get("stat_note") or "")):
                val = _float_or_none(m.group(1))
                if val is not None and (smallest is None or val < smallest):
                    smallest = val
    if smallest is None or smallest >= 0.05:
        return []
    return [Violation(
        f"{pitfall(3)} the report says the differences are not statistically significant, but this run's "
        f"own test reports p = {smallest:.3g} — the difference IS statistically significant "
        f"and too small to act on, which is a different claim. Say that the effect is real "
        f"but immaterial (name the share of variation it explains); do not call it "
        f"insignificant or cite p > 0.05.",
        f"the summary calls a difference not significant that this run's own test found significant (p = {smallest:.3g}) (#3)")]


def check_claim_type(claim_type: str, prose: str) -> list[str]:
    """The report may not claim more than its design licences.

    Every other check here catches an overreach after the model committed it, by matching a
    word — and each of those produced a false positive within two live runs. This one is
    different in kind: the licence is decided from the DESIGN before a word is written, the
    prompt states which verbs it admits, and this verifies the contract. Negated uses are
    never overreach, so the honest answer to a causal question — "shipping delay is not
    driven by location" — passes untouched.
    """
    from pramanyx.agent.claim_type import is_at_least, overreaching_sentences
    if not claim_type or is_at_least(claim_type, "causal"):
        return []
    hits = overreaching_sentences(prose, claim_type)
    if not hits:
        return []
    quoted = "; ".join(f'"{s[:90]}" ({v})' for s, v in hits[:3])
    short = "; ".join(f'"{s[:70]}…"' if len(s) > 70 else f'"{s}"' for s, _ in hits[:2])
    return [Violation(
        f"{pitfall(15)} this analysis licences {claim_type} claims only, but these sentences "
        f"assert more than that: {quoted}. Restate them as what was measured — a relationship "
        f"and its size — or say plainly that the design cannot establish a cause.",
        f"the design supports {claim_type} claims only; these sentences assert more: {short} (#15)")]


#: A currency named as a CODE in prose is a deliberate statement, and one the evidence never
#: carries is the narrator's own. Live (1f925796, 2026-10-14) every figure in a theLook answer
#: was written "CHF" — the data holds no currency at all, and the only CHF in the run was an
#: example in the narrator's own style rule. Symbols ("$", "€") are left alone: a symbol is a
#: convention a reader supplies, and the evidence rarely carries one either way.
_CURRENCY_CODE_RE = re.compile(r"\b(USD|EUR|GBP|CHF|JPY|INR|AUD|CAD|SGD|HKD|CNY|SEK|NOK|DKK|AED|BRL|MXN)\b")


def check_currency(prose: str, evidence: str, context: str = "") -> list[str]:
    """Every currency code the prose states appears in the evidence (a column such as `gmv_eur`,
    a value, a label) or in the question; one that appears nowhere is a unit the narrator
    invented. Conservative: a prose without a code says nothing."""
    stated = {m.group(1) for m in _CURRENCY_CODE_RE.finditer(prose or "")}
    if not stated:
        return []
    seen = (evidence or "") + " " + (context or "")
    low = seen.lower()
    invented = sorted(c for c in stated if c.lower() not in low)
    if not invented:
        return []
    codes = ", ".join(invented)
    return [Violation(
        f"{pitfall(36)} the figures are stated in {codes}, which no result, column or label of this run "
        "carries — state them in the currency the evidence carries, or with no currency at all.",
        disclosure=f"the figures were stated in {codes}, a currency no result of this run carries")]


def _closed(text: str) -> str:
    """A field as its own sentence: stripped, and ending in terminal punctuation."""
    t = (text or "").strip()
    if t and t[-1] not in ".!?":
        t += "."
    return t


@stage("analyst.report_checks")
def run_report_checks(synth: Any, question: str, evidence: str, phases: Any = None,
                      claim_type: str = "", *,
                      reconciled_counts: frozenset[tuple[str, str]] = frozenset()) -> list[str]:
    """All checks over one synthesis result. Returns violation sentences (empty =
    clean). ``synth`` is the pydantic ADASynthesisModel or anything with the same
    attribute names."""
    def _get(name, default=""):
        v = getattr(synth, name, default)
        return v if v is not None else default

    waterfall = [w.model_dump() if hasattr(w, "model_dump") else dict(w)
                 for w in (_get("attribution_waterfall", []) or [])]
    # Each field is closed with terminal punctuation before joining. The headline never ends
    # in a period, so the old plain join fused it with the first summary sentence into one
    # "sentence" — and check #15 then quoted the report's TITLE as an over-claiming sentence
    # (the Direkteingabe specimen: "Investigation into July 2026 Traffic Peak … (increase)").
    prose = " ".join(_closed(str(_get(f))) for f in
                     ("headline", "executive_summary", "closing_summary"))
    violations: list[str] = []
    violations += check_signs(waterfall)
    violations += check_waterfall_sums(waterfall)
    violations += check_question_addressed(question, prose + " " + " ".join(
        str(g) for g in (_get("data_gaps", []) or [])))
    violations += check_grounding(prose, evidence, reconciled_counts=reconciled_counts)
    violations += check_currency(prose + " " + " ".join(
        f"{getattr(r, 'action', '') or ''} {getattr(r, 'expected_impact', '') or ''}"
        for r in (_get("recommendations", []) or [])), evidence, question)
    violations += check_noise_findings_not_cited(phases, prose, headline=str(_get("headline")))
    violations += check_significance_claims(phases, prose)
    violations += check_claim_type(claim_type, prose)
    return violations


# ── Prose against the report's own tables (deep-analysis audit, 2026-12-10) ────────────────────────────────────────────
#
# The figure check above reads the headline and the two summaries, and skips any sentence with a compact figure in it
# ("$100.1K") — which in a deep report is nearly every sentence. A finding's own text was never read against its own
# rows. Run 1 of the audit said "Search traffic contributed $100.1K (57.0% of total change)" over a table whose Search
# rows add up to $111,988 (63.8%), and gave "Search 35–64" three different figures in one report — none of them the
# rows' $60,983.
#
# What is judged is narrow on purpose: a figure is CONTRADICTED only when the words before it NAME rows of a table (a
# label in a cell — "Search", "Q2 2026" — or a band range, "35–64") and the figure is near, but not equal to, what those
# rows give. A figure that is any cell of any table, or a total or share of one, stands. A figure no named rows explain
# is left to the summary check above: this pass corrects what it can compute, and says so, and guesses at nothing.

_FIG_RE = re.compile(
    r"(?P<sign>[+\-−–]?)\s?(?P<cur>[$€£¥₹])?\s?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<scale>\s?[KkMmBb](?![A-Za-z]))?"
    r"(?P<pct>\s?%)?")
_BAND_RE = re.compile(r"^(?:(\d{1,3})\s*-\s*(\d{1,3})|(\d{1,3})\s*\+|under\s?(\d{1,3}))$")
_RANGE_IN_TEXT = re.compile(r"(?<![\d$€£.])(\d{1,3})\s*[-–]\s*(\d{1,3})(?![\d%KkMm.])")
_SCALE = {"k": 1e3, "m": 1e6, "b": 1e9}
#: A column whose rows add up (a money amount, a count, a change, a share of a total). A rate, an average or a
#: percent change of each row does not: its sum means nothing.
_NOT_ADDITIVE = re.compile(r"pct_change|percent_change|growth|rate|avg|average|mean|aov|ratio|per_|_per|median|z_?score"
                           r"|stddev|sigma", re.I)
_SHARE_COL = re.compile(r"share|contribution|of_total|to_total|pct|percent", re.I)
_TOTAL_WORDS = re.compile(r"\b(total|overall|whole|combined|all)\b", re.I)
_CHANGE_WORDS = re.compile(r"\b(change|increase|growth|gain|rise|decline|drop|added|contributed|delta)\b|Δ", re.I)
_SCOPE_BREAK = re.compile(
    r"[;\n]|\b(?:overall|(?:sum|add)s? (?:up )?to|versus|vs|compared (?:with|to)|(?:up|down) from|"
    r"(?:after|before|following)(?=\s*$))\b", re.I)
_FOLLOWING_PERIOD = re.compile(
    r"^\s*(?:(?:in|during|for)\s+|\()(?:(?:calendar|fiscal)\s+)?(?:Q[1-4]|H[12]|(?:19|20)\d{2})\b", re.I)
_TIME_DIMENSION = re.compile(r"(?:^|_)(?:period|quarter|year|month|week|date|day)(?:_|$)", re.I)


def _norm_label(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).replace("_", " ").replace("–", "-").replace("—", "-")).strip().lower()


def _cell_float(cell: Any) -> Optional[float]:
    if isinstance(cell, bool) or cell is None:
        return None
    if isinstance(cell, (int, float)):
        return float(cell)
    text = str(cell).strip().replace(",", "")
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", text):
        return None
    try:
        return float(text)
    except ValueError:
        return None


_NEGATIVE_LABEL = re.compile(r"(?:no|without)[\s_]+(?:(?:an?|any)[\s_]+)?", re.I)


def _named_labels(labels: list[str], clause: str) -> dict[str, int]:
    """Bind whole category mentions. A positive label inside its opposite
    cannot select a row, even if that opposite isn't in the table.
    """
    distinct = dict.fromkeys(labels)
    negative: dict[str, list[str]] = {}
    for label in distinct:
        prefix = _NEGATIVE_LABEL.match(label)
        if prefix:
            negative.setdefault(label[prefix.end():], []).append(label)
    mentions = []
    for label in distinct:
        if len(label) < 2 or _cell_float(label) is not None:
            continue
        pattern = r"(?<![\w-])" + r"[\s_]+".join(
            re.escape(w).replace(r"\-", "[-–]") for w in label.split(" ")) + r"(?![\w-])"
        for hit in re.finditer(pattern, clause, re.I):
            prefix = re.search(r"\b" + _NEGATIVE_LABEL.pattern + "$", clause[:hit.start()], re.I)
            if prefix:
                # "without an X" can mean "No X" only when that row exists
                # unambiguously. A literal match takes priority below.
                opposite = negative.get(label, [])
                mentions.append((prefix.start(), -hit.end(), False, opposite[0] if len(opposite) == 1 else ""))
            else:
                mentions.append((hit.start(), -hit.end(), True, label))
    named = {}
    last = 0
    for start, neg_end, _, label in sorted(mentions, key=lambda x: (x[0], x[1], not x[2])):
        if start >= last:
            last = -neg_end
            if label:
                named[label] = len(clause) - last
    return named


class _Table:
    """One result table of the report, read once: its labels, its numbers, and which columns add up."""

    def __init__(self, columns: list, rows: list):
        self.columns = [str(c) for c in columns]
        self.rows = [list(r) for r in rows if isinstance(r, (list, tuple)) and len(r) == len(columns)]
        self.num: dict[int, list[Optional[float]]] = {}
        self.sparse: dict[int, list[Optional[float]]] = {}
        self.text: dict[int, list[str]] = {}
        for i, _ in enumerate(self.columns):
            vals = [_cell_float(r[i]) for r in self.rows]
            if self.rows and sum(v is not None for v in vals) >= max(1, len(self.rows) * 0.8):
                self.num[i] = vals
            elif any(v is not None for v in vals) and all(
                    r[i] is None or r[i] == "NULL" or v is not None for r, v in zip(self.rows, vals)):
                # A total-only measure is direct evidence on that row. It
                # cannot be summed as though it covered all the detail rows.
                self.sparse[i] = vals
            else:
                self.text[i] = [_norm_label(r[i]) for r in self.rows]
        # a share stored as a fraction (0.1489) is written as a percent (14.9%)
        self.fraction = {i for i, vals in self.num.items()
                         if _SHARE_COL.search(self.columns[i]) or _NOT_ADDITIVE.search(self.columns[i])
                         if all(v is None or abs(v) <= 1.5 for v in vals)}
        self.period_columns = [i for i, name in enumerate(self.columns) if _TIME_DIMENSION.search(name)]

    def spans_periods(self, rows: list[int]) -> bool:
        return any(len({_norm_label(self.rows[r][i]) for r in rows}) > 1 for i in self.period_columns)

    def additive(self, i: int) -> bool:
        return not _NOT_ADDITIVE.search(self.columns[i])

    def percentish(self, i: int) -> bool:
        return bool(_SHARE_COL.search(self.columns[i]) or re.search(r"pct|percent|rate|growth", self.columns[i], re.I))

    def scaled(self, i: int, v: float) -> float:
        return v * 100.0 if i in self.fraction else v

    def total(self, i: int, rows: Optional[list[int]] = None) -> float:
        vals = self.num[i]
        return sum(vals[r] or 0.0 for r in (range(len(vals)) if rows is None else rows))

    def bands(self) -> dict[int, list[Optional[tuple[int, int]]]]:
        out = {}
        for i, labels in self.text.items():
            spans = []
            for lab in labels:
                m = _BAND_RE.match(lab)
                if not m:
                    spans.append(None)
                elif m.group(1):
                    spans.append((int(m.group(1)), int(m.group(2))))
                elif m.group(3):
                    spans.append((int(m.group(3)), 200))
                else:
                    spans.append((0, int(m.group(4)) - 1))
            if labels and sum(s is not None for s in spans) >= len(labels) * 0.6:
                out[i] = spans
        return out

    def selections(self, clause: str) -> list[tuple[list[int], str, int]]:
        """The sets of rows the words NAME — each label named alone, and all of one column's named labels together —
        with what named them and how far before the figure the nearest of those words ends. A band range ("35–64")
        names the bands inside it."""
        filters: list[list[tuple[set[int], str, int]]] = []
        bands = self.bands()
        end = len(clause)
        for i, labels in self.text.items():
            options: list[tuple[set[int], str, int]] = []
            named = _named_labels(labels, clause)
            shown = {lab: str(self.rows[labels.index(lab)][i]).strip() for lab in named}     # as the table writes it
            for lab, dist in named.items():
                options.append(({r for r, x in enumerate(labels) if x == lab}, shown[lab], dist))
            if len(named) > 1:
                options.append(({r for r, x in enumerate(labels) if x in named}, " + ".join(shown.values()),
                                min(named.values())))
            if i in bands:
                for m in _RANGE_IN_TEXT.finditer(clause):
                    a, b = int(m.group(1)), int(m.group(2))
                    if f"{a}-{b}" in labels:
                        continue                     # a band named as itself is a label, above
                    inside = {r for r, sp in enumerate(bands[i]) if sp is not None and a <= sp[0] and sp[1] <= b}
                    if inside:
                        options.append((inside, f"{a}–{b}", end - m.end()))
            if options:
                filters.append(options)
        if not filters:
            return []
        out: list[tuple[list[int], str, int]] = [(list(range(len(self.rows))), "", 10 ** 6)]
        for options in filters[:3]:
            out = [(sorted(set(rows) & sel), (why + ", " + lab).strip(", "), min(dist, d))
                   for rows, why, dist in out for sel, lab, d in options]
        return sorted([x for x in out if x[0]], key=lambda x: x[2])

    def cells(self, rows: list[int] | range) -> list[float]:
        out: list[float] = []
        for vals in self.sparse.values():
            out.extend(vals[r] for r in rows if vals[r] is not None)
        for i, vals in self.num.items():
            for r in rows:
                v = vals[r]
                if v is not None:
                    out += [self.scaled(i, v), v] if i in self.fraction else [v]
        return out


def _figure_value(m: "re.Match") -> tuple[float, float, bool]:
    """A written figure as (value, half a unit in its last written place, is a percent)."""
    num = m.group("num").replace(",", "")
    scale = _SCALE.get((m.group("scale") or "").strip().lower(), 1.0)
    decimals = len(num.split(".", 1)[1]) if "." in num else 0
    value = float(num) * scale
    if m.group("sign") in ("-", "−", "–") and m.group("cur") or m.group("sign") == "-":
        value = -value
    return value, 0.5 * 10 ** -decimals * scale + 1e-9, bool(m.group("pct"))


def _judged(m: "re.Match", text: str) -> bool:
    """Whether a figure is one this pass reads: money, a compact figure, a percent or a grouped count — never a year,
    a band's bound, a statistic (z=3.05, 2.6σ) or a small bare number."""
    if not (m.group("cur") or m.group("scale") or m.group("pct") or "," in m.group("num")):
        return False
    before, after = text[max(0, m.start() - 3):m.start()], text[m.end():m.end() + 2]
    if re.search(r"[=<>≈]\s*$", before) or after.startswith(("σ", "pp", " pp", "x ", "×")):
        return False
    if _RANGE_IN_TEXT.match(text, m.start()):
        return False
    return True


def _written_like(m: "re.Match", value: float) -> str:
    """`value` written as the figure `m` was: its currency, scale, decimals and percent sign."""
    num = m.group("num").replace(",", "")
    decimals = len(num.split(".", 1)[1]) if "." in num else 0
    scale_txt = m.group("scale") or ""
    scale = _SCALE.get(scale_txt.strip().lower(), 1.0)
    body = f"{abs(value) / scale:,.{decimals}f}" if "," in m.group("num") or scale == 1.0 and abs(value) >= 1000 \
        else f"{abs(value) / scale:.{decimals}f}"
    sign = m.group("sign") or ""
    if value < 0:
        sign = "−" if sign == "−" else "-"
    elif sign in ("-", "−", "–"):
        sign = "+"
    sep = " " if m.group(0)[len(sign):].startswith(" ") else ""
    return f"{sign}{sep}{m.group('cur') or ''}{body}{scale_txt}{m.group('pct') or ''}"


def _tables_of(report: dict) -> list[_Table]:
    out = []
    for phase in report.get("phases") or []:
        for f in (phase or {}).get("findings") or []:
            if isinstance(f, dict) and f.get("columns") and f.get("rows") and not f.get("error"):
                out.append(_Table(f["columns"], f["rows"]))
    return out


#: A column that counts things: never what a money figure is read against (run 1 of 2026-12-10's re-run: "+$11.2K" for
#: Facebook was "corrected" to the sum of three sources' Q2 item counts, 11,068).
_COUNT_COL = re.compile(r"(count|items|orders|units|users|customers|sessions|visits|rows|events|^n_|_n$|num_|number)",
                        re.I)


_PERIOD_WORD = re.compile(r"(?:^|_)(?:q[1-4]|h[12]|obs|observed|comp|comparison|current|curr|prior|prev|previous|before|"
                          r"after|this|last|now|then|base|baseline|\d{4})(?=_|$)", re.I)


def _period_pairs(t: _Table, columns) -> list[tuple[int, int]]:
    """The pairs of a table's columns that are one measure in two periods — `q3_revenue` and `q2_revenue`,
    `obs_revenue` and `comp_revenue`, `revenue_2026` and `revenue_2025` — each pair both ways round."""
    stem = {i: _PERIOD_WORD.sub("", t.columns[i]).strip("_").lower() for i in columns}
    return [(i, j) for i in columns for j in columns
            if i != j and stem[i] and stem[i] == stem[j] and t.columns[i].lower() != t.columns[j].lower()]


def _expected(t: _Table, rows: list[int], value: float, percent: bool, near_change: bool,
              gate: float = 0.35, money: bool = False, derived: bool = True) -> Optional[float]:
    """What the named rows give for a figure of this kind — the candidate nearest the figure within ``gate`` of it
    (a share of the figure), or None. A figure of money is read against no column that counts things. The candidates
    are the rows' cells (one row named), their columns' sums and shares of the whole, and — for a table that holds two
    periods side by side — the change between two such columns, and its share of the whole change."""
    whole = len(rows) == len(t.rows)
    cands: list[tuple[float, int]] = []          # (value, preference: 0 = the kind of column the words point at)
    sums: dict[int, float] = {}
    for i in t.num:
        is_pct = t.percentish(i)
        if money and _COUNT_COL.search(t.columns[i]):
            continue
        if len(rows) == 1:
            v = t.num[i][rows[0]]
            if v is not None and is_pct == percent:
                cands.append((t.scaled(i, v), 0))
        if not t.additive(i):
            continue
        s = t.total(i, rows)
        if not is_pct:
            sums[i] = s
        changey = bool(re.search(r"change|delta|diff|contribution|increase", t.columns[i], re.I))
        pref = 0 if (changey == near_change) else 1
        if is_pct == percent:
            cands.append((t.scaled(i, s), pref))
        if percent and not is_pct and not whole:
            all_ = t.total(i)
            if all_:
                cands.append((s / all_ * 100.0, pref))
    # a change the table does not hold as a column — two periods' columns side by side — weighed last, only when no
    # column of its own comes near
    for i, j in (_period_pairs(t, sums) if derived else []):
        diff = sums[i] - sums[j]
        if not percent:
            cands.append((diff, 2))
        else:
            if sums[j]:
                cands.append(((sums[i] / sums[j] - 1) * 100.0, 2))
            whole_diff = t.total(i) - t.total(j)
            if not whole and whole_diff:
                cands.append((diff / whole_diff * 100.0, 2))
    if not cands:
        return None
    best = min(cands, key=lambda c: (c[1], abs(c[0] - value) / (abs(value) or 1.0)))
    near = [c for c in cands if abs(c[0] - value) <= gate * abs(value)]
    if not near:
        return None
    return min(near, key=lambda c: (c[1], abs(c[0] - value)))[0] if best not in near else best[0]


#: Words that make the next figure a statistic of the rows (a mean, a deviation), not a sum of them.
_STATISTIC_BEFORE = re.compile(r"\b(mean|average|avg|median|typical|σ|sd|std)\b[^.$€£\d]{0,12}$", re.I)


def _matches(value: float, tol: float, candidates: list[float]) -> bool:
    return any(abs(abs(c) - abs(value)) <= tol for c in candidates)


def _all_given(t: _Table, rows: list[int], percent: bool, money: bool) -> list[float]:
    """Every figure of this kind the named rows give — each candidate `_expected` weighs, not only the nearest."""
    out: list[float] = []
    saved: list[float] = []
    sums = {i: t.total(i, rows) for i in t.num if t.additive(i) and not t.percentish(i)
            and not (money and _COUNT_COL.search(t.columns[i]))}
    for i in t.num:
        if money and _COUNT_COL.search(t.columns[i]):
            continue
        is_pct = t.percentish(i)
        if len(rows) == 1 and t.num[i][rows[0]] is not None and is_pct == percent:
            saved.append(t.scaled(i, t.num[i][rows[0]]))
        if t.additive(i) and is_pct == percent:
            saved.append(t.scaled(i, t.total(i, rows)))
        if percent and t.additive(i) and not is_pct and len(rows) < len(t.rows) and t.total(i):
            saved.append(t.total(i, rows) / t.total(i) * 100.0)
    for i, j in _period_pairs(t, sums):
        if not percent:
            saved.append(sums[i] - sums[j])
        elif sums[j]:
            saved.append((sums[i] / sums[j] - 1) * 100.0)
            whole_diff = t.total(i) - t.total(j)
            if len(rows) < len(t.rows) and whole_diff:
                saved.append((sums[i] - sums[j]) / whole_diff * 100.0)
    out.extend(saved)
    return out


def _reported_effect(tables: list[_Table], clause: str, after: str, value: float, tol: float, percent: bool) -> bool:
    """A reference group's baseline can be an input to a separately measured effect.

    Prefer direct evidence for an effect over an approximate baseline match.
    For a share, also tie it to the preceding effect.
    """
    words = _norm_label(clause).replace("-", " ")
    contribution = re.search(r"\b(?:adds?|contributes?|accounts? for)\s*$", words)
    for table in tables:
        # A waterfall may instead give one row per step. Require matching
        # measure and units, and independently verify after minus before.
        if contribution and not percent and not table.selections(clause):
            numeric = {_norm_label(table.columns[i]): cells for i, cells in table.num.items()}
            for name, changes in numeric.items():
                if not re.search(r"\b(?:change|delta|effect)\b", name):
                    continue
                before, end = (numeric.get(re.sub(r"\b(?:change|delta|effect)\b", period, name))
                               for period in ("before", "after"))
                if before and end and any(
                    a is not None and b is not None and d is not None
                    and abs(d - value) <= tol and abs(b - a - d) <= tol * 2
                    for a, b, d in zip(before, end, changes)
                ):
                    return True
        if len(table.rows) != 1:
            continue
        for i, values in table.num.items():
            cell = values[0]
            if cell is None or table.percentish(i) != percent:
                continue
            if abs((table.scaled(i, cell) if percent else cell) - value) > tol:
                continue
            column = _norm_label(table.columns[i])
            if percent and re.match(r"\s*of (?:the )?gap\b", after, re.I):
                driver = re.fullmatch(r"(.+) (?:pct|percent|share) of gap", column)
                preceding = list(_FIG_RE.finditer(clause))
                if driver and preceding:
                    amount, precision, pct = _figure_value(preceding[-1])
                    if not pct and any(_norm_label(table.columns[j]).startswith(driver[1] + " effect")
                                       and vals[0] is not None and abs(vals[0] - amount) <= precision
                                       for j, vals in table.num.items()):
                        return True
            match = re.match(r"(.+?) effect\b", column)
            if not match:
                continue
            term = re.escape(match[1])
            if re.search(rf"\b{term}\b", words) and (contribution or re.search(
                    r"\b(?:effect|difference|contribution|change|changing)\b", words)):
                return True
            # Driver names can be paraphrased. Independently corroborate
            # the component using the other effect and the measured gap.
            if contribution:
                peers = {_norm_label(table.columns[j]): cells[0] for j, cells in table.num.items()
                         if j != i and cells[0] is not None and table.percentish(j) == percent}
                components = [v for k, v in peers.items() if re.search(r"\beffect\b", k) and abs(v) > tol]
                totals = [v for k, v in peers.items() if re.search(r"\b(?:total|combined|gap)\b", k)]
                if any(abs(cell + peer - total) <= 2 * tol for peer in components for total in totals if peer != total):
                    return True
    return False


def _verified_flow_terms(text, anchored, selected, figure):
    """Protect a complete subtraction only when its operands and signed
    result match the same category, currency and direction across exhibits.

    This is independent of how the writer introduces the equation. A minus
    before the second operand is not evidence for a negative net balance.
    """
    symbol = figure.group("cur")
    code = _FLOW_CURRENCY.get(symbol)
    if not code:
        return False
    amount = re.escape(symbol) + r"\s*(\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2})(?!\d)"
    pattern = rf"{amount}\s*[-−–]\s*{amount}\s*=\s*([+−–-]?)\s*{amount}"
    start = max(0, figure.start() - 64)
    for eq in re.finditer(pattern, text[start:figure.end() + 80]):
        if not (start + eq.start() <= figure.start("cur") < start + eq.end()):
            continue
        left, right, sign, result = eq.groups()
        a, b, change = (float(n.replace(",", "")) for n in (left, right, result))
        if sign in ("-", "−", "–"):
            change = -change
        if abs(a - b - change) > 0.011:
            return False
        table, picks = selected
        rows, name, gap = picks[0]
        if len(rows) != 1 or not name:
            return False
        facts = list(_flow_rows(anchored, table, name, gap))
        for direction in ("incoming", "outgoing"):
            deltas = {c[f"{direction}_change_{code}"] for c in facts if f"{direction}_change_{code}" in c}
            if len(deltas) != 1:
                continue
            delta = deltas.pop()
            values = [pair[direction] for c in facts if (pair := _balanced_flow(c, code))]
            if len(values) == 2 and abs(change - delta) <= 0.00500001 and any(
                abs(x - y - delta) < 1e-6 and abs(x - a) <= 0.00500001 and abs(y - b) <= 0.00500001
                for x, y in (values, values[::-1])
            ):
                return True
    return False


_FLOW_CURRENCY = {"€": "eur", "$": "usd", "£": "gbp", "₹": "inr", "¥": "jpy"}


def _flow_rows(anchored, table, name, gap):
    for candidate, options in anchored:
        idx, label, distance = options[0]
        if (distance != gap or len(idx) != 1 or label != name or candidate.columns[0] != table.columns[0]
                or 0 not in candidate.text or candidate.text[0][idx[0]] != _norm_label(name)):
            continue
        yield {candidate.columns[i]: vals[idx[0]] for i, vals in candidate.num.items() if vals[idx[0]] is not None}


def _balanced_flow(cells, code):
    incoming, outgoing, net = (cells.get(f"{k}_{code}") for k in
                               ("incoming_retained", "outgoing_retained", "net_change"))
    if None not in (incoming, outgoing, net) and abs(incoming - outgoing - net) < 1e-6:
        return dict(incoming=incoming, outgoing=outgoing, net=net)


def _quarter_flow_value(anchored, selected, clause, after, currency):
    """Resolve a period's incoming/outgoing amount against its own credit table.

    A summary and both detail tables can have the same leading dimension.
    Bind a quarter via its measured net, never the position of the exhibit.
    """
    code = _FLOW_CURRENCY.get(currency)
    if not code or len(anchored) < 2:
        return None
    # In "Q3 minus Q1 incoming credit was $x − $y = $z", each
    # operand belongs to a different detail table. Require an equation
    # before interpreting a lone amount as an operand rather than a delta.
    amount = re.escape(currency) + r"\s*[\d,]+(?:\.\d+)?"
    equation = re.search(
        rf"\b(?:(q[1-4])\s+(?:minus|[-−–])\s+(q[1-4])\s+)?(incoming|outgoing)(?: credit)?"
        rf"(?: change| changed by| change of)?(?: was| is|:)?\s*(?:({amount})\s*(?:[-−–]\s*({amount})\s*[=≈]\s*)?)?$", clause, re.I)
    progression = re.search(
        rf"\b(incoming|outgoing)(?: credit)?(?: \w+){{0,3}}? from\s*(?:({amount})\s+to\s*)?$", clause, re.I)
    if progression and (progression[2] or re.match(rf"\s+to\s+{amount}", after, re.I)):
        # Natural chronological order ("rose from a to b") is the reverse
        # of the subtraction ("b minus a"). Both operands are unsigned here.
        quarters, direction, operand = [], progression[1].lower(), 0 if progression[2] else 1
    elif equation and (equation[5] or (equation[4] and re.match(r"\s*[=≈]", after))
                     or (not equation[4] and re.match(rf"\s*[-−–]\s*{amount}\s*[=≈]", after))):
        quarters = [equation[1].lower(), equation[2].lower()] if equation[1] else []
        direction = equation[3].lower()
        operand = 2 if equation[5] else 1 if equation[4] else 0
    else:
        periods = re.findall(r"\bq[1-4]\b", clause, re.I)
        flow = (re.match(r"\s+(?:in )?(incoming|outgoing)\b", after, re.I)
                or re.search(r"\b(incoming|outgoing)(?: credit)?(?: of| was| totaled)?\s*$", clause, re.I))
        if len(set(q.lower() for q in periods)) != 1 or not flow or re.search(
                r"\b(?:change in|swing in|difference in) (?:incoming|outgoing)\b", clause[-50:], re.I):
            return None
        quarters, direction, operand = [periods[-1].lower()], flow[1].lower(), None
    table, picks = selected
    rows, name, gap = picks[0]
    if len(rows) != 1 or not name:
        return None
    balances = {f"{q}_net_credit_{code}": set() for q in quarters}
    candidates, changes = [], set()
    for cells in _flow_rows(anchored, table, name, gap):
        change = cells.get(f"{direction}_change_{code}")
        if change is not None:
            changes.add(change)
        for key in balances:
            if key in cells:
                balances[key].add(cells[key])
        if pair := _balanced_flow(cells, code):
            candidates.append((pair["net"], pair[direction]))
    if not quarters:
        # When the prose omits the quarter names, only the measured
        # directional change can identify the order of subtraction.
        if len(candidates) != 2 or len(changes) != 1:
            return None
        change = changes.pop()
        pairs = {(a, b) for _, a in candidates for _, b in candidates if abs(a - b - change) < 1e-6}
        if len(pairs) != 1:
            return None
        a, b = pairs.pop()
        if progression:
            return (a, b)[operand], False
        return (a, -b, a - b)[operand], True
    values = []
    for q in quarters:
        matches = [v for net, v in candidates if balances[f"{q}_net_credit_{code}"] == {net}]
        if len(matches) != 1:
            return None
        values.append(matches[0])
    if operand is None:
        return values[0], False
    # The subtraction operator is included in the second figure's sign.
    return (values[0], -values[1], values[0] - values[1])[operand], True


def _check_text(text: str, tables: list[_Table]) -> tuple[str, list[dict]]:
    """One field's text with each contradicted figure rewritten to what its named rows give, and the corrections."""
    if not text or not tables:
        return text, []
    fixes: list[dict] = []
    out, last = [], 0
    starts = [0] + [m.end() for m in _SENTENCE_RE.finditer(text)]
    for m in _FIG_RE.finditer(text):
        # Equation totals are normally outside this pass. Only a pair of
        # reconciled flow tables can establish a signed result here.
        equation_total = bool(m.group("cur") and re.search(r"[=≈]\s*$", text[max(0, m.start()-3):m.start()]))
        if not equation_total and not _judged(m, text):
            continue
        sentence_start = max(s for s in starts if s <= m.start())
        # A comparison or a switch to overall totals can change the subject.
        clause = _SCOPE_BREAK.split(text[sentence_start:m.start()])[-1]
        if _STATISTIC_BEFORE.search(clause):
            continue
        # the table whose named rows sit nearest before the figure is the one it speaks of
        anchored = [(t, picks) for t in tables if (picks := t.selections(clause))]
        if not anchored:
            continue
        t, picks = min(anchored, key=lambda tp: tp[1][0][2])
        # A breakdown key can also appear as an annotation in its parent
        # table (e.g. a region versus a platform's largest region). On an
        # exact tie, check the row labelled by that key before deriving a
        # replacement from unrelated parent totals.
        if len(anchored) > 1:
            _, label, distance = picks[0]
            for candidate, selections in anchored:
                rows, name, gap = selections[0]
                if (gap == distance and len(rows) == 1 and _norm_label(name) == _norm_label(label)
                        and next(iter(candidate.text.values()))[rows[0]] == _norm_label(label)):
                    t, picks = candidate, selections
                    break
        value, tol, percent = _figure_value(m)
        money = bool(m.group("cur"))
        after = text[m.end():m.end() + 30]
        if money and len(anchored) > 1:
            flow = _quarter_flow_value(anchored, (t, picks), clause, after, m.group("cur"))
            if flow is not None and (not equation_total or flow[1]):
                # A named flow is an exact measurement. A nearer total or a
                # swing from a different exhibit must never replace it.
                # A leading minus may be the subtraction operator in a
                # displayed calculation, not the sign of the ledger entry.
                expected, equation = flow
                if not equation and m.group("sign") in ("-", "−", "–"):
                    expected = -abs(expected)
                if abs(value - expected) > tol:
                    written = _written_like(m, expected)
                    fixes.append({"was": m.group(0).strip(), "now": written.strip(), "rows": picks[0][1]})
                    out.extend((text[last:m.start()], written))
                    last = m.end()
                continue
        if equation_total:
            continue
        near_change = bool(_CHANGE_WORDS.search(clause[-60:] + " " + after))
        # the whole said as the whole: "of the $175.6K", "the total $175.6K increase", "$175.6K in total"
        says_whole = bool(re.search(r"(?:\bof the|\bout of|\b(?:total|overall|whole|combined|entire|all))\s*[+$€£]?\s*$",
                                    clause, re.I) or _TOTAL_WORDS.search(after[:16]))
        totals = [t.scaled(i, t.total(i)) for i in t.num if t.additive(i)]
        # what the named rows give, of any candidate kind: a figure that is one of them stands
        if any(_matches(value, tol, [c for c in _all_given(t, rows, percent, money)]) for rows, _why, _d in picks):
            continue                                   # what the named rows give
        if _matches(value, tol, [c for rows, _w, _d in picks if len(rows) == 1 for c in t.cells(rows)]):
            continue                                   # a cell of the one row named (in a group, a cell is chance)
        # The period can follow the figure ("Q3 ... after 4,067 in Q2").
        # A preceding label alone cannot contradict a recorded period value.
        if t.period_columns and _FOLLOWING_PERIOD.match(after) and _matches(value, tol, t.cells(range(len(t.rows)))):
            continue
        whole_total = _matches(value, tol, totals)
        if whole_total and says_whole:
            continue                                   # the table's total, said as one
        strict = [p for p in picks if len(p[0]) < len(t.rows)]
        verdict = None
        # the table's own columns first, across every set of rows named; a change between two of its periods' columns
        # only when none of those comes near
        for derived in (False, True):
            for rows, why, _d in (strict if whole_total else picks):
                # A label can pick a row in each quarter. Their sum cannot
                # replace a period value, even if it happens to be close.
                if t.spans_periods(rows):
                    continue
                # the whole table's total said of some of its rows: what those rows give, however far from it
                exp = _expected(t, rows, value, percent, near_change, gate=float("inf") if whole_total else 0.35,
                                money=money, derived=derived)
                if exp is not None and abs(exp - value) > tol:
                    verdict = (exp, why)
                    break
            if verdict:
                break
        if verdict is None or _reported_effect(tables, clause, after, value, tol, percent):
            continue
        if money and len(anchored) > 1 and _verified_flow_terms(text, anchored, (t, picks), m):
            continue
        exp, why = verdict
        written = _written_like(m, exp)
        fixes.append({"was": m.group(0).strip(), "now": written.strip(), "rows": why})
        out.append(text[last:m.start()])
        out.append(written)
        last = m.end()
    if not fixes:
        return text, []
    out.append(text[last:])
    return "".join(out), fixes


def _said_fixes(fixes: list[dict]) -> str:
    parts = [f"“{f['was']}” read {f['now']} in the rows for {f['rows']}" for f in fixes[:4]]
    more = f" (and {len(fixes) - 4} more)" if len(fixes) > 4 else ""
    return "Corrected against its own table: " + "; ".join(parts) + more + "."


# ── a claim that something is absent, read against the report's own tables ─────────────────────────────────────────
#: Words that say a thing is not there: "not available in evidence", "not reported", "incomplete", "missing".
_ABSENT_AFTER = re.compile(
    # "Not shown to affect demand" denies an inference. A table containing
    # the subject alone cannot establish that inference.
    r"\s*(?:\b(?:is|are|was|were)\s+)?(?:\b(?:not|n't)\s+(?:available|reported|provided|included|present|shown(?!\s+to\b)|given|"
    r"visible|broken\s+down|in\s+(?:the\s+)?evidence)\b|\bunavailable\b|\bincomplete\b|\bmissing\b|\babsent\b)", re.I)
#: The same said the other way round: "the evidence does not include a traffic-source split", "no channel breakdown".
_ABSENT_BEFORE = re.compile(r"\b(?:(?:does|do|did)\s+not|doesn't|don't|didn't)\s+(?:contain|include|have|show|report|"
                            r"break\s+down)\s+(?P<subj>[^.;,]+)|\bno\s+(?P<subj2>[\w\s&-]+?)\s+(?:is|are|was|were)?\s*"
                            r"(?:available|reported|provided|given)\b", re.I)
#: Words that name the KIND of thing said to be absent, not the thing: "breakdown", "split", the periods every deep
#: run's tables compare.
_GENERIC = frozenset("""a an the and or of by for per in on to its their this that these those other any all each
    breakdown breakdowns split splits data detail details figure figures number numbers information info evidence
    result results segment segments level levels view views table tables dimension dimensions revenue-level
    quarter quarters quarterly month months monthly year years yearly week weeks weekly day days daily period periods
    q1 q2 q3 q4 visible only also further""".split())


def _stem(word: str) -> str:
    w = word.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _words(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[A-Za-z][A-Za-z0-9]*", str(text).replace("_", " "))}


def _holder(subject: str, tables: list[_Table]) -> Optional[str]:
    """The report's own table that holds what ``subject`` names, said as the reader would — or None. A table holds it
    when every word of the subject is a word of its columns or labels, at least one of them a column it breaks down by
    (a text column) or one of its labels, over two or more rows. A thing no single table names stays said."""
    want = {w for w in _words(subject) if w not in _GENERIC and len(w) > 1}
    if not want:
        return None
    for t in tables:
        if len(t.rows) < 2:
            continue
        cols = set().union(*(_words(c) for c in t.columns))
        dims = set().union(*(_words(t.columns[i]) for i in t.text)) if t.text else set()
        # a label is a short name ("Search", "35-44"), never a sentence a table of notes holds
        labels = set().union(*(_words(x) for i in t.text for x in t.text[i] if len(x.split()) <= 5)) if t.text else set()
        if want <= (cols | labels) and want & (dims | labels):
            by = next((t.columns[i] for i in t.text if want & _words(t.columns[i])), None) or next(iter(t.text.values()), None)
            name = str(by).replace("_", " ") if isinstance(by, str) else "its labels"
            return f"its table by {name} holds {len(t.rows)} rows"
    return None


def _absence_claims(text: str, tables: list[_Table]) -> tuple[str, list[dict]]:
    """``text`` without each clause that says a thing is absent which the report's own tables hold, and what was
    dropped. A sentence goes whole; a clause after a semicolon goes alone, its sentence kept."""
    if not text or not tables:
        return text, []
    dropped: list[dict] = []
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?])(\s+)", text):
        if not sentence.strip():
            out.append(sentence)
            continue
        clauses = re.split(r"(;\s*)", sentence)
        kept: list[str] = []
        for c in clauses:
            if re.fullmatch(r";\s*", c):
                kept.append(c)
                continue
            subject = None
            m = _ABSENT_AFTER.search(c)
            if m:
                subject = c[:m.start()].rsplit(",", 1)[-1]          # "By channel, Search grew" — the words after it
            b = _ABSENT_BEFORE.search(c)
            holds = (_holder(subject, tables) if subject else None) or \
                (_holder(b.group("subj") or b.group("subj2") or "", tables) if b else None)
            if holds:
                dropped.append({"was": c.strip().rstrip(".;"), "now": "", "rows": holds})
                if kept and re.fullmatch(r";\s*", kept[-1]):
                    kept.pop()                     # "…share; other categories not reported" keeps "…share"
                continue
            kept.append(c)
        body = "".join(kept).strip()
        if body and not re.search(r"[.!?]$", body) and re.search(r"[.!?]\s*$", sentence):
            body += sentence.rstrip()[-1]
        if body:
            out.append(body if not sentence[:1].isspace() else sentence[: len(sentence) - len(sentence.lstrip())] + body)
        elif out and not out[-1].strip():
            out.pop()                              # the space before a sentence that went
    return "".join(out).strip(), dropped


def _said_dropped(dropped: list[dict]) -> str:
    parts = [f"“{d['was']}” — {d['rows']}" for d in dropped[:4]]
    more = f" (and {len(dropped) - 4} more)" if len(dropped) > 4 else ""
    return "Dropped as untrue against its own tables: " + "; ".join(parts) + more + "."


def reconcile_with_tables(report: dict) -> list[dict]:
    """Read every figure a deep report states in prose against the report's OWN result tables, and rewrite each one
    the named rows contradict — the finding's claim, interpretation and key figures, each stage's summary, the headline
    and both summaries. A correction is said where it was made (the finding's caveat, or a line under the summary),
    never silent. A clause that says a thing is absent — "Traffic source breakdown not available in evidence" — which
    one of those tables holds is dropped, and said the same way (``now`` empty). Returns the corrections,
    ``{"where", "was", "now", "rows"}``."""
    tables = _tables_of(report)
    if not tables:
        return []
    done: list[dict] = []
    for p_i, phase in enumerate(report.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        phase_fixes: list[dict] = []
        for f_i, f in enumerate(phase.get("findings") or []):
            if not isinstance(f, dict):
                continue
            own: list[dict] = []
            for field in ("claim", "interpretation"):
                if isinstance(f.get(field), str):
                    f[field], fixed = _check_text(f[field], tables)
                    own += [{**x, "where": f"phases[{p_i}].findings[{f_i}].{field}"} for x in fixed]
            for k in f.get("key_numbers") or []:
                if not isinstance(k, dict):
                    continue
                for field in ("value", "delta"):
                    if isinstance(k.get(field), str) and k[field].strip():
                        # a key figure's own words are its label
                        new, fixed = _check_text(f"{k.get('label') or ''}: {k[field]}", tables)
                        if fixed:
                            k[field] = new.split(": ", 1)[1] if ": " in new else k[field]
                            own += [{**x, "where": f"phases[{p_i}].findings[{f_i}].key_numbers.{field}"} for x in fixed]
            gone: list[dict] = []
            for field in ("claim", "interpretation"):
                if isinstance(f.get(field), str):
                    f[field], dropped = _absence_claims(f[field], tables)
                    gone += [{**x, "where": f"phases[{p_i}].findings[{f_i}].{field}"} for x in dropped]
            if own or gone:
                note = " ".join(n for n in (_said_fixes(own) if own else "", _said_dropped(gone) if gone else "") if n)
                f["trust_caveat"] = (str(f.get("trust_caveat") or "").rstrip() + " " + note).strip()
                done += own + gone
        if isinstance(phase.get("summary"), str):
            phase["summary"], fixed = _check_text(phase["summary"], tables)
            phase_fixes += [{**x, "where": f"phases[{p_i}].summary"} for x in fixed]
            if fixed:
                phase["summary"] = phase["summary"].rstrip() + " " + _said_fixes(fixed)
            phase["summary"], dropped = _absence_claims(phase["summary"], tables)
            phase_fixes += [{**x, "where": f"phases[{p_i}].summary"} for x in dropped]
            if dropped:
                phase["summary"] = (phase["summary"].rstrip() + " " + _said_dropped(dropped)).strip()
        done += phase_fixes
    head: list[dict] = []
    head_gone: list[dict] = []
    for field in ("headline", "executive_summary", "closing_summary"):
        if isinstance(report.get(field), str):
            report[field], fixed = _check_text(report[field], tables)
            head += [{**x, "where": field} for x in fixed]
            report[field], dropped = _absence_claims(report[field], tables)
            head_gone += [{**x, "where": field} for x in dropped]
    # a gap the report lists that its own tables fill is no gap (run 2a0e1d72: "Traffic source revenue breakdown by
    # quarter not provided in evidence" over a table of the five traffic sources' revenue in both quarters)
    for key in ("data_gaps", "gaps"):
        if isinstance(report.get(key), list):
            kept = []
            for g_i, gap in enumerate(report[key]):
                if isinstance(gap, str):
                    left, dropped = _absence_claims(gap, tables)
                    if dropped and not left.strip():
                        head_gone += [{**x, "where": f"{key}[{g_i}]"} for x in dropped]
                        continue
                kept.append(gap)
            report[key] = kept
    if head or head_gone:
        summary = str(report.get("executive_summary") or "").rstrip()
        note = " ".join(n for n in (_said_fixes(head) if head else "", _said_dropped(head_gone) if head_gone else "") if n)
        report["executive_summary"] = (summary + ("\n\n" if "\n" in summary else " ") + note).strip()
        done += head + head_gone
    if done:
        report["corrected_against_tables"] = done
    return done

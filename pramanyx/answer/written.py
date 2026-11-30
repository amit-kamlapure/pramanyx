"""Every figure in an answer written one way, whichever door and whichever engine wrote it (2026-11-30).

The quick path's headline, narrative and "What stands out" lines, the conversation's answers and the analyst's deep
report all go through `written_figures`: LuxExperience's quick answer said "€2,850,890.61" while its deep report said
"refunds per return 205 EUR to 294 EUR" — two products to a reader.
"""
from __future__ import annotations

import re

_BARE_BIG = re.compile(r"(?<![\d.,])(\d{5,})((?:\.\d+)?)(?!\d|,\d)")   # a comma that ends the clause is no digit group
_NAMES_A_NUMBER = re.compile(r"(?:\bids?|#|\bno\.?|\bnumber|\bcode|\bzip|\bpostal|\bsku|\bref)\s*[:=]?\s*$", re.I)
_CODE_SPAN = re.compile(r"```.*?```|`[^`\n]*`", re.S)


_BARE_FOUR = re.compile(r"(?<![\d.,])(\d{4})((?:\.\d+)?)(?!\d|,\d)")
#: A figure carrying more decimals than a reader reads: "1724491.1717701145", "82.43927027115595". Not a version or an
#: address ("1.2.3", "10.0.0.1"): no dot or digit on either side.
_LONG_DECIMAL = re.compile(r"(?<![\w.,])(\d+)\.(\d{3,})(?!\d|\w|\.\d)")
_CODE_AFTER = re.compile(r"(?<![\w$€£¥₹₩])(-?)(\d[\d,]*(?:\.\d+)?)\s?(USD|EUR|GBP|JPY|INR|KRW|BRL|AUD|CAD)\b")
_CODE_SIGN = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "INR": "₹", "KRW": "₩", "BRL": "R$", "AUD": "A$", "CAD": "C$"}


def written_figures(text: str) -> str:
    """Every figure in an answer as an answer writes it, whatever door it came through (2026-11-30: the Ask panel wrote
    "2,850,890.61 EUR" and "1689" where the coworker wrote "€2,850,890.61" and "1,689"):
    - thousands separated from four digits up — a whole number from 1900 to 2100 is read as a year and left;
    - a currency written as a code after the figure written as its sign before it ("87.23 USD" → "$87.23");
    - a figure to two decimals ("$1,724,491.1717701145" → "$1,724,491.17", the Data Canvas, 2026-12-01), a fraction
      below one to four, since it may be a rate read as a percent;
    never an identifier ("order #48213", "user id 10442") nor anything inside code, which are names, not amounts."""
    def rounded(m: "re.Match", seg: str) -> str:
        if _NAMES_A_NUMBER.search(seg[max(0, m.start() - 16):m.start()]):
            return m.group(0)
        value = float(f"{m.group(1)}.{m.group(2)}")
        places = 2 if value >= 1 else 4
        return f"{value:.{places}f}".rstrip("0").rstrip(".") if value < 1 else f"{value:.{places}f}"

    def put(m: "re.Match", seg: str) -> str:
        if _NAMES_A_NUMBER.search(seg[max(0, m.start() - 16):m.start()]):
            return m.group(0)
        return f"{int(m.group(1)):,}{m.group(2)}"

    def put_four(m: "re.Match", seg: str) -> str:
        if not m.group(2) and 1900 <= int(m.group(1)) <= 2100:
            return m.group(0)
        return put(m, seg)

    def signed(seg: str) -> str:
        return _CODE_AFTER.sub(lambda m: f"{m.group(1)}{_CODE_SIGN[m.group(3)]}{m.group(2)}", seg)

    def plain(seg: str) -> str:
        seg = _LONG_DECIMAL.sub(lambda m: rounded(m, seg), seg)
        seg = _BARE_BIG.sub(lambda m: put(m, seg), seg)
        seg = _BARE_FOUR.sub(lambda m: put_four(m, seg), seg)
        return signed(seg)
    out, last = [], 0
    text = text or ""
    for c in _CODE_SPAN.finditer(text):
        out.append(plain(text[last:c.start()]))
        out.append(c.group(0))
        last = c.end()
    out.append(plain(text[last:]))
    return "".join(out)


#: The deep report's sentences a reader reads — never its SQL, ids, rows or column names.
_REPORT_PROSE = ("headline", "executive_summary", "total_change_label", "confidence_justification", "closing_summary",
                 "metric_definition", "gaps")
_PHASE_PROSE = ("summary",)
_FINDING_PROSE = ("title", "interpretation", "stat_note", "trust_caveat", "claim")


def written_report(report: dict) -> dict:
    """The analyst's report with every sentence a reader reads written by `written_figures`, in place; returned."""
    if not isinstance(report, dict):
        return report
    for k in _REPORT_PROSE:
        if isinstance(report.get(k), str):
            report[k] = written_figures(report[k])
    for i, g in enumerate(report.get("data_gaps") or []):
        if isinstance(g, str):
            report["data_gaps"][i] = written_figures(g)
    for w in report.get("attribution_waterfall") or []:
        if isinstance(w, dict):
            for k in ("cause", "amount_label"):
                if isinstance(w.get(k), str):
                    w[k] = written_figures(w[k])
    for r in report.get("recommendations") or []:
        if isinstance(r, dict):
            for k in ("action", "expected_impact"):
                if isinstance(r.get(k), str):
                    r[k] = written_figures(r[k])
    for e in report.get("exhibits") or []:
        if isinstance(e, dict) and isinstance(e.get("claim"), str):
            e["claim"] = written_figures(e["claim"])
    for ph in report.get("phases") or []:
        if not isinstance(ph, dict):
            continue
        for k in _PHASE_PROSE:
            if isinstance(ph.get(k), str):
                ph[k] = written_figures(ph[k])
        for f in ph.get("findings") or []:
            if isinstance(f, dict):
                for k in _FINDING_PROSE:
                    if isinstance(f.get(k), str):
                        f[k] = written_figures(f[k])
    return report

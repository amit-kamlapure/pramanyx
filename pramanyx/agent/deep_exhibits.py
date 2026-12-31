"""Quick and Deep analysis supply evidence to Viz. Keep presentation out of SQL and citations out of prose."""
from __future__ import annotations

import re

NUMERIC_OUTPUT = (
    "Viz renders charts from numeric results. Return one row per category or period and a separate "
    "numeric column for each series, side by side for comparisons. Keep signed changes numeric, "
    "preserve units in column names and keep totals out of category bars. Never draw text charts "
    "with SQL, repeated characters, padding, ASCII bars or Unicode blocks. Reuse an existing "
    "result if it already contains the requested series."
)

# Match drawing characters, not arbitrary REPEAT calls, indentation or zero-padded keys.
_BLOCKS = r"[\u2580-\u259f■▪●▮]"
_BAR = r"[#*=+|.\-\u2580-\u259f■▪●▮━─]"
_TEXT_CHART = re.compile(
    rf"\b(?:repeat|replicate)\s*\(\s*N?['\"]{_BAR}+['\"]"
    rf"|\b[lr]pad\s*\(\s*['\"]\s*['\"]\s*,[^;]*?,\s*N?['\"]{_BAR}+['\"]\s*\)"
    r"|\b(?:sparkline|sparkbar|bar)\s*\("
    r"|\b(?:chr|char|nchar)\s*\(\s*(?:96[01]\d|962[0-9]|963[01])\s*\)"
    rf"|{_BLOCKS}{{2,}}", re.I)
_BLOCK_RUN = re.compile(rf"{_BLOCKS}{{2,}}")
_DRAWN = re.compile(rf"{_BLOCKS}+|([#*=|])\1{{3,}}")
_COMMENTS = re.compile(r"""('(?:''|[^'])*'|"(?:""|[^"])*")|--[^\n]*|/\*.*?\*/""", re.S)


def text_chart_sql(sql: str) -> bool:
    return bool(_TEXT_CHART.search(_COMMENTS.sub(r"\1 ", sql or "")))


def drawn_series(text: str) -> bool:
    return bool(_BLOCK_RUN.search(text) or re.search(r"(?m)^.*\S[ \t]+([#*=|])\1{3,}", text))


def without_drawings(text: str) -> str:
    """Discard decorative chart blocks, never infer values from their widths."""
    if not drawn_series(text):
        return text
    text = re.sub(r"```[\s\S]*?(?:```|$)", lambda m: "" if drawn_series(m[0]) else m[0], text)
    kept = []
    for line in text.splitlines():
        if re.search(r"\b(?:each|one|per) block\b|\b(?:scale|bars?)\b.*[▀-▟]", line, re.I):
            continue
        if drawn_series(line):
            line = re.sub(r"[ \t]+", " ", _DRAWN.sub("", line)).strip()
            if not re.search(r"\d", line):
                continue
        kept.append(line)
    return "\n".join(kept).strip()


def text_chart_rows(rows: list) -> bool:
    # Covers generated glyphs and expressions which cannot be identified from SQL alone.
    return any(isinstance(cell, str) and _BLOCK_RUN.search(cell)
               for row in rows for cell in row)


# Only the reader's copy changes. Keep structured references, source rows and SQL intact.
_ID = r"(?:adhoc|baseline|decomp|xsec|why|dimensional|behavioral)(?:_\d+)+"
_CITATION = re.compile(
    rf"[ \t]*[\[(]\s*(?:(?:finding|result|source)(?:[ _]id)?[: ]+)?[\x60*]*{_ID}[\x60*]*\s*[\])]", re.I)
_BARE = re.compile(rf"(?<!\w)[\x60*]*{_ID}[\x60*]*(?!\w)", re.I)


def reader_text(text: str) -> str:
    """Drop parenthetical references and give bare subjects a readable name."""
    clean = _BARE.sub("the result", _CITATION.sub("", without_drawings(text)))
    if _DRAWN.search(clean):
        clean = "\n".join(re.sub(r"[ \t]+", " ", _DRAWN.sub("", line)).strip() for line in clean.splitlines())
    return clean.strip() if clean != text else text


def clean_report(report: dict) -> None:
    def clean_fields(item, *keys):
        for key in keys:
            if isinstance(item.get(key), str):
                item[key] = reader_text(item[key])

    clean_fields(report, "headline", "executive_summary", "closing_summary", "confidence_justification")
    if report.get("data_gaps"):
        report["data_gaps"] = [reader_text(g) for g in report["data_gaps"]]
    for rec in report.get("recommendations") or []:
        clean_fields(rec, "action", "expected_impact")
    for phase in report.get("phases") or []:
        clean_fields(phase, "summary")
        for finding in phase.get("findings") or []:
            clean_fields(finding, "claim", "interpretation")

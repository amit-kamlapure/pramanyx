"""The `Pramanyx` SDK's source, and a page as a host gives it to its frame (Arc CA, CA-2).

One SDK (`sdk.js`) for every host: the web app inlines it into the frame it draws, the test (`apps/test.py`) into the page
it opens. Both put the frame's content policy first, so a page runs under the same rules wherever it runs.

With it goes the platform's own chart drawing (`charts.bundle.js`, built by `npm run build:app-charts` from the web app's
`shapeAnswer` and `queryChartSpec`): a part set up in Edit's chart editor is drawn by the very code an answer's chart
and a dashboard card are drawn by.
"""
from __future__ import annotations

import functools
import html as _html
import re
from pathlib import Path
from typing import Optional

_SOURCE = Path(__file__).with_name("sdk.js")
_CHARTS = Path(__file__).with_name("charts.bundle.js")
#: The platform's own result table (`npm run build:app-table`), given only to a frame whose page draws one.
_TABLE = Path(__file__).with_name("table.bundle.js")
#: A page that draws the platform's table: through the SDK, or a part its kept edits draw as one.
_DRAWS_TABLE = re.compile(r'Pramanyx\.table\s*\(|"as"\s*:\s*"table"')
_HEAD = re.compile(r"<head\b[^>]*>", re.I)
_HTML = re.compile(r"<html\b[^>]*>", re.I)


@functools.lru_cache(maxsize=1)
def source() -> str:
    return _CHARTS.read_text(encoding="utf-8") + "\n" + _SOURCE.read_text(encoding="utf-8")


@functools.lru_cache(maxsize=1)
def table_source() -> str:
    """The platform's table for a frame, written so nothing in it closes the script it is placed in."""
    return _TABLE.read_text(encoding="utf-8").replace("</script", "<\\/script") if _TABLE.exists() else ""


def draws_table(page: str) -> bool:
    return bool(_DRAWS_TABLE.search(page or ""))


def framed(page: str, policy: str, *, table: Optional[bool] = None) -> str:
    """The page with its content policy and the SDK placed before anything of its own, as its frame runs it — and the
    platform's table before the SDK when the page draws one (``table`` None: when it does, read off the page)."""
    with_table = draws_table(page) if table is None else table
    first = (f'<meta http-equiv="Content-Security-Policy" content="{_html.escape(policy, quote=True)}">'
             + (f"<script>{table_source()}</script>" if with_table and table_source() else "")
             + f"<script>{source()}</script>")
    m = _HEAD.search(page)
    if m:
        return page[:m.end()] + first + page[m.end():]
    m = _HTML.search(page)
    if m:
        return page[:m.end()] + "<head>" + first + "</head>" + page[m.end():]
    return "<!doctype html><html><head>" + first + "</head><body>" + page + "</body></html>"

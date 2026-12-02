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

_SOURCE = Path(__file__).with_name("sdk.js")
_CHARTS = Path(__file__).with_name("charts.bundle.js")
_HEAD = re.compile(r"<head\b[^>]*>", re.I)
_HTML = re.compile(r"<html\b[^>]*>", re.I)


@functools.lru_cache(maxsize=1)
def source() -> str:
    return _CHARTS.read_text(encoding="utf-8") + "\n" + _SOURCE.read_text(encoding="utf-8")


def framed(page: str, policy: str) -> str:
    """The page with its content policy and the SDK placed before anything of its own, as its frame runs it."""
    first = (f'<meta http-equiv="Content-Security-Policy" content="{_html.escape(policy, quote=True)}">'
             f"<script>{source()}</script>")
    m = _HEAD.search(page)
    if m:
        return page[:m.end()] + first + page[m.end():]
    m = _HTML.search(page)
    if m:
        return page[:m.end()] + "<head>" + first + "</head>" + page[m.end():]
    return "<!doctype html><html><head>" + first + "</head><body>" + page + "</body></html>"

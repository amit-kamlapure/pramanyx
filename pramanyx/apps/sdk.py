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
#: The platform's own result table and figure (`npm run build:app-web`), given only to a frame whose page draws one.
_WEB = Path(__file__).with_name("web.bundle.js")
#: A page that draws the platform's table or figure: through the SDK, or a part its kept edits draw as one.
_DRAWS_WEB = re.compile(r'Pramanyx\.(?:table|figure)\s*\(|"as"\s*:\s*"(?:table|figure)"')
_HEAD = re.compile(r"<head\b[^>]*>", re.I)
_HTML = re.compile(r"<html\b[^>]*>", re.I)


@functools.lru_cache(maxsize=1)
def source() -> str:
    return _CHARTS.read_text(encoding="utf-8") + "\n" + _SOURCE.read_text(encoding="utf-8")


@functools.lru_cache(maxsize=1)
def web_source() -> str:
    """The platform's table and figure for a frame, written so nothing in it closes the script it is placed in."""
    return _WEB.read_text(encoding="utf-8").replace("</script", "<\\/script") if _WEB.exists() else ""


def draws_web(page: str) -> bool:
    return bool(_DRAWS_WEB.search(page or ""))


def framed(page: str, policy: str, *, web: Optional[bool] = None) -> str:
    """The page with its content policy and the SDK placed before anything of its own, as its frame runs it — and the
    platform's table and figure before the SDK when the page draws one (``web`` None: when it does, read off the page)."""
    with_web = draws_web(page) if web is None else web
    first = (f'<meta http-equiv="Content-Security-Policy" content="{_html.escape(policy, quote=True)}">'
             + (f"<script>{web_source()}</script>" if with_web and web_source() else "")
             + f"<script>{source()}</script>")
    m = _HEAD.search(page)
    if m:
        return page[:m.end()] + first + page[m.end():]
    m = _HTML.search(page)
    if m:
        return page[:m.end()] + "<head>" + first + "</head>" + page[m.end():]
    return "<!doctype html><html><head>" + first + "</head><body>" + page + "</body></html>"

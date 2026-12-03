"""What a custom app's page must be before it is kept (Arc CA, CA-1): read, never run.

A custom app is one HTML document a model wrote. It runs in a frame with no origin of its own and reaches the platform only
through the `Pramanyx` SDK the host injects, so what can be said of it by reading is said here, each refusal in words the
model that wrote it can act on:

- it is a whole document, and not larger than a page should be;
- its scripts, styles and fonts come from the page itself or from the CDNs the frame's content policy allows;
- it opens no connection of its own (`fetch`, `XMLHttpRequest`, `WebSocket`, `EventSource`, `sendBeacon`): its data comes from the
  platform, as the reader may see it, and nowhere else;
- it keeps nothing in the browser's storage, which a frame with no origin does not have;
- every part of it is marked (`data-pramanyx-block`), which is its Structure, and how its test finds a part that drew nothing.

What reading cannot say — that it draws, that its queries answer, that its controls work — its test says (`apps/test.py`).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

#: The largest page kept. anfra's largest demo app is 740 KB (a slide deck with images inline); 2 MB leaves room.
MAX_BYTES = 2_000_000

#: Where a page may load a script or a stylesheet from — the frame's content policy (`content_policy`) says the same.
SCRIPT_HOSTS = ("cdn.jsdelivr.net", "cdnjs.cloudflare.com", "unpkg.com")
STYLE_HOSTS = SCRIPT_HOSTS + ("fonts.googleapis.com",)
FONT_HOSTS = ("fonts.gstatic.com",) + SCRIPT_HOSTS

_SRC = re.compile(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
_LINK = re.compile(r"<link\b[^>]*\bhref\s*=\s*[\"']([^\"']+)[\"'][^>]*>", re.I)
_IMPORT = re.compile(r"\bimport\s*(?:[\w{}\s*,]+from\s*)?[\"'](https?://[^\"']+)[\"']|\bimport\(\s*[\"'](https?://[^\"']+)[\"']")
_HOST = re.compile(r"^https://([^/:]+)")
#: A connection a page opens on its own, by the name a script calls it.
_NETWORK = {
    "fetch": re.compile(r"(?<![\w.$])fetch\s*\("),
    "XMLHttpRequest": re.compile(r"\bXMLHttpRequest\b"),
    "WebSocket": re.compile(r"\bWebSocket\s*\("),
    "EventSource": re.compile(r"\bEventSource\s*\("),
    "sendBeacon": re.compile(r"\bsendBeacon\s*\("),
}
_STORAGE = re.compile(r"\b(localStorage|sessionStorage|indexedDB)\b")
_BLOCK = re.compile(r"\bdata-pramanyx-block\s*=")
#: The house (the user, 2026-12-02: "Our team design styles, font selections font sizes are not followed"; "The chart style
#: is also not Vega Light"): charts through Pramanyx.chart in the platform's Vega-Lite theme, colours as tokens, the
#: platform's two fonts, sizes on its type scale.
_OTHER_CHARTS = re.compile(r"(echarts|chart\.js|chartjs|apexcharts|highcharts|plotly|recharts|nvd3|billboard|amcharts|"
                           r"google\.visualization|frappe-charts|c3\.min|vega-embed)", re.I)
_RAW_COLOR = re.compile(r"(#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|oklch|lab|lch)\(\s*[0-9.])")
_FONT_FAMILY = re.compile(r"font-family\s*:\s*([^;\"'}]+)", re.I)
_FONT_SIZE = re.compile(r"font-size\s*:\s*([0-9.]+)(px|rem|em|pt)\b", re.I)
#: The type scale (`web/styles/type.css`): every size a page may set.
TYPE_SCALE = (11, 12, 13, 14, 15, 18, 22, 28, 34, 40)
_DOCUMENT = re.compile(r"<html\b", re.I)


@dataclass(frozen=True)
class Read:
    """What reading a page found: ``refused`` sentences keep it from being kept; ``noted`` ones are said beside it."""
    refused: tuple[str, ...] = ()
    noted: tuple[str, ...] = ()
    blocks: int = 0
    scripts: tuple[str, ...] = field(default_factory=tuple)

    @property
    def accepted(self) -> bool:
        return not self.refused


def page_hash(html: str) -> str:
    """The page's identity: a test's verdict belongs to exactly the page it opened."""
    return hashlib.sha256((html or "").encode("utf-8")).hexdigest()[:16]


def _host(url: str) -> str:
    m = _HOST.match(url.strip())
    return m.group(1).lower() if m else ""


def read(html: str) -> Read:
    """Read a page as it would be kept: every refusal at once, so the model that wrote it can fix them together."""
    from pramanyx.apps import edits
    whole = html or ""
    # what a person changed in Edit is kept beside the page as data (`apps/edits.py`), checked there: the page's own
    # code is what is read here
    text = edits.without(whole)
    refused: list[str] = []
    noted: list[str] = []
    size = len(whole.encode("utf-8"))
    if not text.strip():
        return Read(refused=("The page is empty. A custom app is one whole HTML document.",))
    if size > MAX_BYTES:
        refused.append(f"The page is {size:,} bytes; a custom app is at most {MAX_BYTES:,}. Load libraries from a CDN "
                       "rather than pasting them in, and leave out inline images it does not need.")
    if not _DOCUMENT.search(text):
        refused.append("The page is not a whole HTML document: it has no <html> element. Write the full document, from "
                       "<!doctype html> to </html>.")
    scripts = tuple(_SRC.findall(text))
    for url in scripts:
        host = _host(url)
        if url.startswith(("http://", "//")) or (url.startswith("https://") and host not in SCRIPT_HOSTS):
            refused.append(f"The script {url} is loaded from {host or url}. A custom app loads scripts only from "
                           f"{', '.join(SCRIPT_HOSTS)}, or writes them into the page.")
    for tag_url in _LINK.finditer(text):
        tag, url = tag_url.group(0), tag_url.group(1)
        if not re.search(r"\brel\s*=\s*[\"']?stylesheet", tag, re.I):
            continue
        host = _host(url)
        if url.startswith(("http://", "//")) or (url.startswith("https://") and host not in STYLE_HOSTS):
            refused.append(f"The stylesheet {url} is loaded from {host or url}. A custom app loads styles only from "
                           f"{', '.join(STYLE_HOSTS)}, or writes them into the page.")
    for m in _IMPORT.finditer(text):
        url = m.group(1) or m.group(2)
        if _host(url) not in SCRIPT_HOSTS:
            refused.append(f"The module {url} is imported from {_host(url) or url}. A custom app imports only from "
                           f"{', '.join(SCRIPT_HOSTS)}.")
    opened = [name for name, rx in _NETWORK.items() if rx.search(text)]
    if opened:
        refused.append(f"The page opens a connection of its own ({', '.join(opened)}). A custom app gets its data only "
                       "through Pramanyx (Pramanyx.query, Pramanyx.metric, Pramanyx.rows), as the reader may see it; "
                       "its frame has no network.")
    stored = sorted(set(_STORAGE.findall(text)))
    if stored:
        refused.append(f"The page uses {', '.join(stored)}, which a custom app's frame does not have (it has no "
                       "origin of its own). Keep the page's state in its own variables.")
    others = sorted({m.group(1).lower() for m in _OTHER_CHARTS.finditer(text)})
    if others:
        refused.append(f"The page uses another chart library ({', '.join(others)}). Draw every chart with "
                       "Pramanyx.chart(el, query, vegaLiteSpec, {select}) — the platform's Vega-Lite, in its own theme.")
    colors = sorted(set(m.group(1) for m in _RAW_COLOR.finditer(text)))
    if colors:
        refused.append(f"The page writes its own colours ({', '.join(colors[:5])}{'…' if len(colors) > 5 else ''}). Use the "
                       "platform's tokens — var(--bg-0..4), var(--t1..t4), var(--card-edge), var(--accent), var(--good), "
                       "var(--bad), var(--warn) — or Pramanyx.color(i) for a series a chart does not colour itself.")
    families = sorted({f.strip() for f in _FONT_FAMILY.findall(text)
                       if not re.fullmatch(r"(var\(--font-(sans|mono)\)|inherit)", f.strip())})
    if families:
        refused.append(f"The page sets its own fonts ({', '.join(families[:3])}). Use var(--font-sans) for words and "
                       "var(--font-mono) for figures, or leave the house's.")
    sizes = sorted({f"{n}{u}" for n, u in _FONT_SIZE.findall(text)
                    if u.lower() != "px" or float(n) not in TYPE_SCALE})
    if sizes:
        refused.append(f"The page sets font sizes off the type scale ({', '.join(sizes[:5])}). Sizes are "
                       f"{', '.join(str(n) for n in TYPE_SCALE)} px.")
    blocks = len(_BLOCK.findall(text))
    if not blocks:
        refused.append("No part of the page is marked. Put data-pramanyx-block=\"<id>\" and data-pramanyx-label=\"<what "
                       "it shows>\" on each part (a figure, a chart, a table, a control group): that is the app's "
                       "Structure, and how its test finds a part that drew nothing.")
    if "Pramanyx." not in text and "Pramanyx[" not in text:
        noted.append("The page never calls Pramanyx, so nothing on it comes from the platform.")
    return Read(refused=tuple(dict.fromkeys(refused)), noted=tuple(noted), blocks=blocks, scripts=scripts)


def content_policy() -> str:
    """The frame's content policy: no connection of its own, scripts and styles from the page or the allowed CDNs."""
    scripts = " ".join(f"https://{h}" for h in SCRIPT_HOSTS)
    styles = " ".join(f"https://{h}" for h in STYLE_HOSTS)
    fonts = " ".join(f"https://{h}" for h in FONT_HOSTS)
    return ("default-src 'none'; "
            f"script-src 'unsafe-inline' 'unsafe-eval' {scripts}; "
            f"style-src 'unsafe-inline' {styles}; "
            f"font-src data: {fonts}; "
            "img-src data: blob:; media-src data: blob:; worker-src blob:; "
            "connect-src 'none'; form-action 'none'; base-uri 'none'")

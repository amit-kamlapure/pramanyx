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
    text = html or ""
    refused: list[str] = []
    noted: list[str] = []
    size = len(text.encode("utf-8"))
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

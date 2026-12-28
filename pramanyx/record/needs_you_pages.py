"""What waits on a person on the platform's own pages — read into the one "Needs you" list (audit R9, 2026-12-09).

The audit found about thirty pages each with a "Needs you" box of its own and a count of its own (1, 4, 39, 80, 582,
910…), and four places competing as "start here". The owner's decision (2026-12-08): ONE list with ONE count. The boxes
are gone from the pages; what each of them listed is read here, by the same rule the page used, so it appears in the one
list (`record/needs_you.py`) with a door to the page that settles it. A page keeps its own rows and their buttons where a
person acts on them — the list says what waits and where; it does not copy the page's controls.

Two kinds of reader live here:

* **Queues that wait on a person to decide** — decisions whose review date came, inquiries whose check is due, sends a
  person still owes a mark or an answer (what Now listed as "Waiting on you"). One row each, in the list's "To decide"
  lane, less what the person set aside until a later day (`record/set_aside.py`), as Now always left it off.
* **Pages that hold something to look after** — `PAGE_SOURCES`: each a page's box, its rule, and the page it opens. Read
  into the "To look after" lane. A source that is many of one thing (80 claims nobody reviewed) is one row that says
  its count; a source that is a few named things (a suite that failed, a metric to review) is a row each.

Every reader is tolerated alone: one that fails is NAMED in the lane's ``not_read`` — withheld is said, never implied —
and the rest are read. A row never carries a page's own figures beyond its count: the page is the authority for those.

A READ WRITES NOTHING. The page sources are kept for a minute per person and view (`kernel.kept_reading`), never across a
write the API served, because the rail's count reads them every minute from every tab.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

from pramanyx.kernel.kept_reading import KeptReading
from pramanyx.kernel.concurrency import ContextThreadPoolExecutor

logger = logging.getLogger(__name__)

#: The lane the page sources are read into, and its title.
LANE = "look_after"
LANE_TITLE = "To look after"


class NotReadYet(RuntimeError):
    """The first reading is pending. Name the source without logging a failure."""


def _parse(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            return datetime.fromisoformat(str(value)[:10]).replace(tzinfo=timezone.utc)
        except ValueError:
            return None


def waited_ms(since: Any, now: Optional[datetime] = None) -> Optional[int]:
    ts = _parse(since)
    return int(((now or datetime.now(timezone.utc)) - ts).total_seconds() * 1000) if ts else None


def set_key(parts: Iterable[Any]) -> str:
    """A short stable name for a set of things: a row that stands for many keeps its read mark while they are the same,
    and comes back unread when one is added or settled."""
    return hashlib.sha1("|".join(sorted(str(p) for p in parts)).encode()).hexdigest()[:12]


def href(tab: str, **params: str) -> str:
    """The page's own address (`?tab=…`, as the rail and a shared link carry it)."""
    from urllib.parse import urlencode
    return "?" + urlencode({"tab": tab, **{k: v for k, v in params.items() if v}})


def row(source: str, rid: str, title: str, *, tab: str, connection_id: str = "", since: Any = None,
        detail: str = "", count: Optional[int] = None, severity: str = "", **params: str) -> dict:
    """One thing that waits, in the list's wire shape: ``rid`` its id among its source's rows. ``tab`` and ``params`` name
    the page that settles it — ``id=`` among them is the item that page opens (`app/page.tsx` reads `?id=`)."""
    return {
        "source": source, "id": rid, "title": title, "connection_id": connection_id or "",
        "since": since, "waiting_ms": waited_ms(since), "line": detail, "count": count,
        **({"severity": severity} if severity else {}),
        "resolve": {"surface": "page", "tab": tab, "href": href(tab, **params), **params},
    }


@dataclass(frozen=True)
class PageSource:
    """One page's box, read here. ``read(scope, allowed)`` returns its rows; ``allowed`` is the connections in view."""
    source: str       # the wire name of its rows
    page: str         # the rail section its page is (a `NavTab` id), said on the list
    words: str        # what one of its rows is, in a reader's words — the list's kind column
    read: Callable[[Any, set], list[dict]]
    # Independent reads with network waits. Leave dependent sources in registration order.
    concurrent: bool = False


# ── queues that wait on a person to decide (what Now listed as "Waiting on you") ─────────────────────────────────────


def _set_aside() -> set[str]:
    """``kind:ref`` of every item set aside today — off the list as it is off Now's."""
    from pramanyx.record.set_aside import listing
    return {f"{s['item_kind']}:{s['ref']}" for s in listing()["active"]}


def owes(d: dict) -> str:
    """What a person owes a held send: "mark" an unmarked probation departure, "answer" an owner's question with
    readings and no answer — `web/lib/departures.ts::owes`, the one rule, read here for the list."""
    if d.get("state") == "held_probation" and not d.get("verdict"):
        return "mark"
    if ((d.get("question") or {}).get("readings") or []) and not d.get("answer"):
        return "answer"
    return ""


def decide_queues(allowed: set) -> tuple[list[dict], list[str]]:
    """Decisions due for review, inquiries due for a check, and sends a person owes — less what was set aside."""
    rows: list[dict] = []
    failed: list[str] = []

    def seen(cid: str) -> bool:
        return not cid or cid in allowed

    try:
        aside = _set_aside()
    except Exception:
        logger.warning("needs-you: what was set aside could not be read", exc_info=True)
        aside = set()
    try:
        from pramanyx.record.decisions import due_for_review
        for d in due_for_review():
            if not seen(d.connection_id) or f"decision:{d.key}" in aside:
                continue
            rows.append({**row("decision_due", d.key or d.id, d.question, tab="record", connection_id=d.connection_id,
                                since=d.review_on, detail=f"Its review date, {d.review_on}, has come; no outcome is booked",
                                layer="decisions", id=d.id), "set_aside": {"kind": "decision", "ref": d.key}})
    except Exception:
        logger.warning("needs-you: decisions due could not be read", exc_info=True)
        failed.append("decisions_due")
    try:
        from pramanyx.record.inquiry import due
        for q in due():
            if not seen(q.connection_id) or f"inquiry:{q.key}" in aside:
                continue
            rows.append({**row("inquiry_due", q.key or q.id, q.question, tab="record", connection_id=q.connection_id,
                                since=q.next_check, detail=f"Its check, {q.next_check}, has come"
                                + (f"; it waits for {q.waiting_for}" if q.waiting_for else ""),
                                layer="inquiries", id=q.id), "set_aside": {"kind": "inquiry", "ref": q.key}})
    except Exception:
        logger.warning("needs-you: inquiries due could not be read", exc_info=True)
        failed.append("inquiries_due")
    try:
        from pramanyx.govern.departure_store import list_departures
        for d in list_departures(awaiting=True, limit=200):
            what = owes(d)
            did = str(d.get("id") or "")
            if not what or not did or f"departure:{did}" in aside:
                continue
            if d.get("conn_id") and not seen(str(d["conn_id"])):
                continue
            title = " → ".join(x for x in (str(d.get("automation_name") or d.get("kind") or "A send"),
                                            str(d.get("target") or "")) if x)
            rows.append({**row("departure_owed", did, title, tab="agentic-ops", connection_id=str(d.get("conn_id") or ""),
                                since=d.get("ts"),
                                detail=("Held until you mark it — its automation is on probation" if what == "mark"
                                        else "Held until its owner answers the question it asks"),
                                layer="departures", departure=did), "set_aside": {"kind": "departure", "ref": did}})
    except Exception:
        logger.warning("needs-you: the sends a person owes could not be read", exc_info=True)
        failed.append("departures_owed")
    return rows, failed


# ── pages that hold something to look after ─────────────────────────────────────────────────────────────────────────

#: Filled by the modules that read each page's box (`needs_you_pages_*.py`), in the order the list shows them.
PAGE_SOURCES: list[PageSource] = []


def register(*sources: PageSource) -> None:
    for s in sources:
        if any(x.source == s.source for x in PAGE_SOURCES):
            raise ValueError(f"page source {s.source!r} registered twice")
        PAGE_SOURCES.append(s)


def _load_sources() -> None:
    """The readers live beside this module; importing them registers them (once)."""
    import importlib
    for name in ("pramanyx.waiting_pages.work", "pramanyx.waiting_pages.install"):
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                raise


_KEPT = KeptReading("needs-you.pages", 60, include_visits=False)
_PAGE_READERS = ContextThreadPoolExecutor(max_workers=3, thread_name_prefix="inbox-pages")


def invalidate_page_rows() -> None:
    """A page has fresh results that the next Inbox read should reflect."""
    _KEPT.forget()


def page_rows(scope) -> tuple[list[dict], list[str]]:
    """Every page source's rows for the connections in view, and the sources that could not be read."""
    from pramanyx.discover.items import reading_key
    _load_sources()
    allowed = set(scope.connections)

    def make() -> tuple[list[dict], list[str]]:
        rows: list[dict] = []
        failed: list[str] = []
        # Start only on a cache miss. Propagate the caller's identity and collect
        # in the original sequence, including the normal failure and scope checks.
        pending = {s.source: _PAGE_READERS.submit(s.read, scope, allowed.copy())
                   for s in PAGE_SOURCES if s.concurrent}
        for s in PAGE_SOURCES:
            try:
                task = pending.get(s.source)
                got = (task.result() if task is not None else s.read(scope, allowed)) or []
            except NotReadYet:
                failed.append(s.source)
                continue
            except Exception:
                logger.warning("needs-you: %s could not be read", s.source, exc_info=True)
                failed.append(s.source)
                continue
            for r in got:
                cid = str(r.get("connection_id") or "")
                if cid and cid not in allowed:
                    continue
                rows.append({**r, "source": s.source, "page": s.page, "kind_words": s.words})
        return rows, failed

    (rows, failed), _said = _KEPT.read(reading_key(scope), make)
    return rows, failed


__all__ = ["LANE", "LANE_TITLE", "PAGE_SOURCES", "PageSource", "decide_queues", "set_key", "href", "owes",
           "page_rows", "register", "row", "waited_ms"]

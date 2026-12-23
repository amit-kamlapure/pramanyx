"""Discover's three reads (the plan's D1): the page itself, a kind or an Area's things in full, and one Area's page.

Every reader runs side by side (`gather`), each in a copy of the request's context, and one that cannot be read is said
and leaves the rest standing. The Areas are every connection's in view — its industry's map and the organisation's
declarations (`semantic/areas.areas_for`), the same Area on two connections being one — and what no Area holds stands
in "Everything else". An Area that holds nothing in view is listed apart, never dropped.
"""
from __future__ import annotations

import contextvars
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from pramanyx.discover.items import KINDS, OTHER, READERS, TITLES, Found, Item, Scope, reading_key, who_of
from pramanyx.kernel.kept_reading import KeptReading

#: How many of each kind the page shows before "View all".
SHOWN = 6

#: How an item's standing orders it within its kind: the vouched-for first, the warned-off last.
_STATE_RANK = {"approved": 0, "published": 0, "on": 0, "": 1, "draft": 2, "proposed": 2, "off": 3, "deprecated": 4}


#: How long each kind's reader took on the last read, in ms — the page's slowest part named, never guessed at.
LAST_TOOK: dict[str, int] = {}


#: One person's reading of every kind, kept for the next page that needs it (R8, 2026-12-09). Discover, the Atlas and
#: search each read every kind afresh — 0.7 s, 1.4 s and 3 s warm on theLook, most of it the readers queueing on the one
#: ledger connection — and a person moving between them read it three times in a minute. Never across a write this
#: API served that can affect the reading. Only navigation visit counts are independent.
GATHER_KEPT_S = 30.0
_KEPT = KeptReading("discover", GATHER_KEPT_S, include_visits=False)


def _gather_key(scope: Scope, kinds: tuple) -> Optional[tuple]:
    """Everything a reading depends on of who asks and over what; None when it cannot be told (then it is not kept)."""
    try:
        homes = None if scope.homes is None else tuple(sorted((k, tuple(v)) for k, v in scope.homes.items()))
        return (reading_key(scope), homes, tuple(kinds))
    except Exception:  # noqa: BLE001
        return None


def forget_kept() -> None:
    """Drop every kept reading — for a test, or a change made outside a request."""
    _KEPT.forget()


def gather(scope: Scope, kinds: tuple = KINDS) -> dict[str, Found]:
    """Each kind's reader, side by side — or the same person's reading of a moment ago, when no content has changed
    since (`GATHER_KEPT_S`); a kept reading says when it was read. The caller gets its own copy."""
    kinds = scope.visible_kinds(kinds)
    found, said = _KEPT.read(_gather_key(scope, kinds), lambda: gather_live(scope, kinds))
    if said and kinds:
        found[kinds[0]].said.append(said)
    return found


def gather_live(scope: Scope, kinds: tuple = KINDS) -> dict[str, Found]:
    """Each kind's reader, side by side. One that raises is said, and its kind is empty. How long each took is kept
    (`LAST_TOOK`) and a slow one logged."""
    import logging
    import time

    kinds = scope.visible_kinds(kinds)
    if not kinds:
        return {}

    def run(kind: str) -> Found:
        started = time.monotonic()
        try:
            return READERS[kind](scope)
        except Exception as exc:  # noqa: BLE001 — a kind unread is said; the page still stands
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, f"discover: the {kind} reader failed", counter=f"discover.{kind}")
            return Found(said=[f"{TITLES[kind]} could not be read ({type(exc).__name__})"])
        finally:
            took = int((time.monotonic() - started) * 1000)
            LAST_TOOK[kind] = took
            if took > 1500:
                logging.getLogger(__name__).info("discover: the %s reader took %d ms", kind, took)
    if len(kinds) == 1:
        # The endpoint already runs in a worker. Preserve reader context
        # isolation without creating another pool for each Home tile.
        found = {kinds[0]: contextvars.copy_context().run(run, kinds[0])}
    else:
        with ThreadPoolExecutor(max_workers=len(kinds), thread_name_prefix="discover") as pool:
            futures = {k: pool.submit(contextvars.copy_context().run, run, k) for k in kinds}
            found = {k: f.result() for k, f in futures.items()}
    from pramanyx.discover.knowledge import apply_clearances
    apply_clearances(scope, found)
    return found


def order_key(i: Item) -> tuple:
    """Where an item stands among its kind: the vouched-for first, the warned-off last, then its own standing, the newest,
    its name. Search breaks a tie in relevance by it."""
    mark = (i.certification or {}).get("status")
    return (0 if mark == "certified" else 2 if mark == "deprecated" else 1,
            _STATE_RANK.get(i.state, 1), newest_first(i.updated_at), i.name.lower())


def _order(items: list[Item]) -> list[Item]:
    return sorted(items, key=order_key)


def newest_first(at: str) -> tuple:
    """A timestamp sorted newest first, as a key; the undated last."""
    return (0, tuple(-ord(ch) for ch in at)) if at else (1, ())


def areas_in_view(scope: Scope) -> dict[str, dict]:
    """``id → area`` over every connection in view, the same id on two connections being one Area."""
    from pramanyx.semantic.areas import areas_for
    from pramanyx.semantic.metric_map import OTHER_QUESTION
    from pramanyx.packs.knowledge import packages
    try:
        labels = {p.pack_id: p.name for p in packages() if p.name}
    except Exception as exc:  # noqa: BLE001 — organisation areas still work without package metadata
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "discover: package names unavailable", counter="discover.package_names")
        labels = {}
    out: dict[str, dict] = {}
    for conn in scope.connections:
        try:
            listed = areas_for(conn, workspace_id=scope.workspace_id, mmap=scope.area_map(conn))
        except Exception as exc:  # noqa: BLE001 — a connection's areas unread: its things stand in Everything else
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "discover: a connection's areas could not be read", counter="discover.areas")
            continue
        for a in listed:
            have = out.setdefault(a["id"], {**a, "connections": []})
            have["connections"].append(conn)
            # A shared domain can be supplied by different packages on different connections.
            label = labels.get(a.get("pack_id"))
            if label:
                have.setdefault("packages", {})[conn] = label
    out[OTHER] = {"id": OTHER, "name": "Everything else", "question": OTHER_QUESTION, "parent": "",
                  "business_owners": [], "technical_owners": [], "source": "platform", "pack_id": "",
                  "connections": list(scope.connections)}
    return out


def all_items(found: dict[str, Found]) -> list[Item]:
    """Every item read, each in an Area — what none holds stands in Everything else."""
    items = [i for f in found.values() for i in f.items]
    for i in items:
        if not i.area:
            i.area = OTHER
    return items


def area_view(a: dict, held: list[Item]) -> dict:
    counts = Counter(i.kind for i in held)
    return {"id": a["id"], "name": a["name"], "question": a.get("question", ""), "description": a.get("description", ""),
            "parent": a.get("parent", ""), "icon": a.get("icon", ""),
            "business_owners": a.get("business_owners", []), "technical_owners": a.get("technical_owners", []),
            "source": a.get("source", ""), "connections": a.get("connections", []),
            "packages": a.get("packages", {}),
            "counts": {k: counts[k] for k in KINDS if counts[k]}, "total": len(held),
            "deprecated": sum(1 for i in held if i.state == "deprecated"
                              or (i.certification or {}).get("status") == "deprecated")}


def _kind_view(scope: Scope, kind: str, items: list[Item], withheld: int, shown: int = SHOWN, *, keep_order: bool = False) -> dict:
    """A kind's section; ``keep_order`` keeps the order it was handed (the most used first), else the page's own."""
    ordered = list(items) if keep_order else _order(items)
    return {"kind": kind, "title": TITLES[kind], "count": len(items), "withheld": withheld,
            "states": dict(Counter(i.state for i in items if i.state)),
            "items": [i.view(scope) for i in ordered[:shown]]}


def put_use(items: list[Item]) -> list[str]:
    """Each item's use this month put on it (D5); what could not be said, said."""
    if not items:
        return []
    from pramanyx.discover import usage
    try:
        use, said = usage.use_of(items)
    except Exception as exc:  # noqa: BLE001 — use unread is said; the page stands without it
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "discover: use this month could not be read", counter="discover.use")
        return ["How often things were used this month could not be read."]
    for i in items:
        i.use = use.get(i.id)
    return said


def by_use(items: list[Item], measured: "str | tuple[str, ...]" = "") -> list[Item]:
    """The used this month, most first — of one measure when ``measured`` names it. A table's reads (statements, most of
    them the platform's own) and a thing's opens (a person's) are not one scale: the page ranks each apart."""
    from pramanyx.discover.usage import score
    wanted = (measured,) if isinstance(measured, str) and measured else tuple(measured or ())
    return sorted((i for i in items if score(i.use) > 0 and (not wanted or (i.use or {}).get("measured") in wanted)),
                  key=lambda i: (-score(i.use), order_key(i)))


def _browse_areas(scope: Scope) -> tuple[dict, list[dict]]:
    """Read area names and suggestions with the same visibility as the item list."""
    areas = areas_in_view(scope)
    suggested: list[dict] = []
    if scope.curator and scope.allows("semantic", "catalog"):
        from pramanyx.semantic.areas import suggested_areas
        for conn, name in scope.connections.items():
            try:
                suggested += [{**s, "connection_id": conn, "connection_name": name} for s in suggested_areas(conn)]
            except Exception as exc:  # noqa: BLE001 — suggestions unread are only fewer suggestions
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "discover: a connection's suggested areas could not be read", counter="discover.suggested")
    return areas, suggested


def home(scope: Scope) -> dict:
    """The page: the Areas that hold something (and apart, those that hold nothing yet), what is certified, each kind
    with its first few, what the person may not open counted, and what could not be read said."""
    scope.require_any("discover")
    found = gather(scope)
    items = all_items(found)
    # Reading the ontology again for every return to Browse serialized
    # concurrent navigation even when the item list was already current.
    # Keep these inputs separately so reuse cannot extend the item lifetime.
    key = _gather_key(scope, KINDS)
    (areas, suggested), area_notice = _KEPT.read(
        ("browse_areas", key) if key is not None else None, lambda: _browse_areas(scope))
    by_area: dict[str, list[Item]] = {}
    for i in items:
        by_area.setdefault(i.area if i.area in areas else OTHER, []).append(i)
    holding = [area_view(a, by_area[a_id]) for a_id, a in areas.items() if by_area.get(a_id) and a_id != OTHER]
    holding.sort(key=lambda a: -a["total"])
    if by_area.get(OTHER):
        holding.append(area_view(areas[OTHER], by_area[OTHER]))
    quiet = [{"id": a_id, "name": a["name"], "question": a.get("question", "")}
             for a_id, a in areas.items() if a_id != OTHER and not by_area.get(a_id)]
    certified = _order([i for i in items if (i.certification or {}).get("status") == "certified"])
    from pramanyx.discover.usage import recently_opened
    use_said = put_use(items)
    try:
        recent = recently_opened(items, scope.person, limit=SHOWN)
    except Exception as exc:  # noqa: BLE001 — unread, it is said
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "discover: what the person opened could not be read", counter="discover.recent")
        recent, use_said = [], [*use_said, "What you opened lately could not be read."]
    by_kind: dict[str, list[Item]] = {k: [] for k in found}
    for i in items:
        by_kind[i.kind].append(i)
    notices = [s for k in found for s in found[k].all_said()]
    if area_notice and area_notice not in notices:
        notices.append(area_notice)
    return {
        "connections": [{"id": c, "name": n} for c, n in scope.connections.items()],
        "areas": holding, "quiet_areas": quiet, "suggested": suggested,
        "certified": [i.view(scope) for i in certified[:SHOWN]], "certified_count": len(certified),
        # D5: read from what happened — a table's reads, the opens of what a person opens — never a model's guess
        # a person's own acts — what they opened, and the trusted queries that answered them — apart from table reads
        "most_used": [i.view(scope) for i in by_use(items, ("opens", "uses"))[:SHOWN]],
        "most_read": [i.view(scope) for i in by_use(items, "reads")[:SHOWN]],
        "recent": [i.view(scope) for i in recent],
        "use_said": use_said,
        "kinds": [_kind_view(scope, k, by_kind[k], found[k].withheld) for k in found],
        "withheld": {k: found[k].withheld for k in found if found[k].withheld},
        "said": notices,
        "took_ms": {k: LAST_TOOK.get(k, 0) for k in found},
    }


def _matches(i: Item, q: str) -> bool:
    words = q.lower().split()
    text = f"{i.name} {i.line}".lower()
    return all(w in text for w in words)


def list_items(scope: Scope, *, kind: str = "", area: str = "", certified: bool = False, mine: bool = False,
               q: str = "", cursor: int = 0, limit: int = 50, sort: str = "") -> dict:
    """Every thing of a kind, an Area or both, in order, a page at a time — what "View all" opens. ``mine`` keeps what
    the person owns; ``q`` matches the words of a thing's name and line (the meaning search is D3's). ``sort="use"``
    puts the most used this month first (D5), the rest after in their usual order; ``"name"`` orders by name, and
    ``"recent"`` the newest changed first (the Areas' lists, 2026-11-25: "Most used", by name, recently changed)."""
    # Home reads these four lists on every visit, often from several tabs
    # at once. Use the same permission and write boundaries as Discover.
    # Filtering, ordering and usage still run on the caller's private copy.
    if sort == "recent" and kind in ("dashboard", "canvas", "saved_query", "sheet"):
        found = gather(scope, (kind,))
    else:
        found = gather_live(scope, (kind,) if kind else KINDS)
    items = all_items(found)
    if area:
        items = [i for i in items if i.area == area]
    if certified:
        items = [i for i in items if (i.certification or {}).get("status") == "certified"]
    if mine:
        me = who_of(scope.person).lower()
        items = [i for i in items if me and who_of(i.owner).lower() == me]
    if q.strip():
        items = [i for i in items if _matches(i, q)]
    use_said = put_use(items)
    ordered = _order(items)
    if sort == "use":
        used = by_use(items)
        ids = {i.id for i in used}
        ordered = used + [i for i in ordered if i.id not in ids]
    elif sort == "name":
        ordered = sorted(items, key=lambda i: (i.name.lower(), i.id))
    elif sort == "recent":
        ordered = sorted(items, key=lambda i: (newest_first(i.updated_at), i.name.lower(), i.id))
    page = ordered[cursor:cursor + limit]
    nxt = cursor + limit if cursor + limit < len(ordered) else None
    return {"items": [i.view(scope) for i in page], "total": len(ordered), "next_cursor": nxt,
            "withheld": {k: found[k].withheld for k in found if found[k].withheld},
            "said": [s for k in found for s in found[k].all_said()], "use_said": use_said}


def area_page(scope: Scope, area_id: str, *, by_use_first: bool = False) -> Optional[dict]:
    """One Area's page: the Area, its sub-areas, what it holds by kind. None when no connection in view has it.
    ``by_use_first`` (the Atlas's opened Area, A4b): each thing carries its use this month, and each kind lists the most
    used first, the rest in the page's own order after them."""
    areas = areas_in_view(scope)
    a = areas.get(area_id)
    if a is None:
        return None
    found = gather(scope)
    items = all_items(found)
    held = [i for i in items if i.area == area_id]
    use_said = put_use(held) if by_use_first else []
    by_kind: dict[str, list[Item]] = {k: [] for k in found}
    for i in held:
        by_kind[i.kind].append(i)
    if by_use_first:
        for k, kind_items in by_kind.items():
            used = by_use(kind_items)
            first = {id(i) for i in used}
            by_kind[k] = used + [i for i in _order(kind_items) if id(i) not in first]
    children = []
    for c_id, c in areas.items():
        if c.get("parent") == area_id:
            children.append(area_view(c, [i for i in items if i.area == c_id]))
    # what its curators put first, in their order — one the person may not open, or one gone, is counted and said
    by_ref = {(i.kind, i.id): i for i in items}
    wanted = [f for f in a.get("featured") or [] if f["kind"] in found]
    featured = [by_ref[(f["kind"], f["ref"])] for f in wanted if (f["kind"], f["ref"]) in by_ref]
    # only what is said of the connections that hold this Area
    said = [s for k in found for s in found[k].all_said(set(a.get("connections") or []))]
    if len(featured) < len(wanted):
        gone = len(wanted) - len(featured)
        said.append(f"{gone} of the things put first here {'is' if gone == 1 else 'are'} not yours to open, or no longer there")
    from pramanyx.semantic.areas import curates
    return {"area": area_view(a, held), "children": children,
            "featured": [i.view(scope) for i in featured], "featured_refs": wanted,
            "kinds": [_kind_view(scope, k, by_kind[k], 0, shown=len(by_kind[k]), keep_order=by_use_first)
                      for k in found if by_kind[k]],
            "empty_kinds": [k for k in found if not by_kind[k]],
            "can_curate": area_id != OTHER and curates(a, scope.person, admin=scope.curator),
            "you": who_of(scope.person), "said": [*said, *use_said]}

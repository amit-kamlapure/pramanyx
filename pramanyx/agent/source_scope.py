"""A source a question names that this answer cannot read is said, not left out (2026-12-08).

"Compare revenue in November for theLook vs LuxExperience", asked on theLook, came back as a chart of theLook's brands
under the title "Revenue in November 2026 for theLook vs LuxExperience". LuxExperience lives in another workspace; an
answer reads one connection; and nothing said so. Withheld is said, never implied: a question that names another
source of this install by its own name is told which one cannot be reached from here and why, before any model is
asked — and no answer is titled as a comparison it did not make.

Words only. A source's names are its connection's name, the dataset it reads, and the workspaces that hold it and not
the connection being asked — never a kind of database, which names nothing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

#: Names that say what kind of thing a connection is, not which one. The kinds of database themselves are read from
#: the connections (`_kinds`), never listed here.
_GENERIC = frozenset("""sheets google workspace default data dataset database warehouse connection samples sample demo
test local upload uploads file files csv excel sql main public analytics production prod staging dev""".split())


def _kinds(conns: list[dict]) -> set[str]:
    """The kinds of database this install's connections are — a connection left with its kind as its name ("BigQuery",
    "PostgreSQL") is named by nothing."""
    out: set[str] = set()
    for c in conns:
        for k in (c.get("conn_type"), c.get("dialect")):
            k = "".join(_tokens(str(k or "")))
            if k:
                out.add(k)
    return out


@dataclass
class Unreachable:
    said: str            # the name as the question wrote it
    connection: str      # the connection's own name
    connection_id: str
    workspaces: list[str]

    def why(self, here: str) -> str:
        where = (f"the connection “{self.connection}” in the workspace “{self.workspaces[0]}”" if self.workspaces
                 else f"the connection “{self.connection}”")
        return f"{self.said} is another source ({where}), and a question asked here reads {here} only"


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _named(question: str, name: str, kinds: frozenset[str] | set[str] = frozenset(),
           current: frozenset[str] = frozenset()) -> Optional[str]:
    """``name`` as the question wrote it, when it says it as whole words — joined or spaced ("LuxExperience",
    "Lux Experience") — else None."""
    want = _tokens(name)
    joined = "".join(want)
    if len(joined) < 4 or joined in _GENERIC or all(w in _GENERIC for w in want):
        return None
    if any(joined.startswith(k) or k.startswith(joined) for k in kinds):
        return None
    words = list(re.finditer(r"[A-Za-z0-9]+", question or ""))
    low = [w.group(0).lower() for w in words]
    for i in range(len(low)):
        acc = ""
        for j in range(i, min(i + 4, len(low))):
            acc += low[j]
            if acc == joined:
                # A shorter schema alias can occur inside the active connection's full name.
                # Ignore only that occurrence. In "Northwind Retail vs Northwind", the second
                # mention still names a separate source. Never strip a longer foreign name.
                if any("".join(low[start:stop]) in current
                       for start in range(max(0, j - 3), i + 1)
                       for stop in range(j + 1, min(len(low), start + 4) + 1)
                       if start < i or stop > j + 1):
                    break
                return (question or "")[words[i].start():words[j].end()]
            if not joined.startswith(acc):
                break
    return None


def active_shorthand(question: str, here: dict) -> str:
    """A single 'in Northwind' can refer to the selected 'Northwind Retail'.

    Only a secondary alias may be shadowed. A full connection name, another
    explicit source, or comparison language still requires disambiguation.
    """
    words = _tokens(here.get("name") or "")
    if len(words) < 2 or len(words[0]) < 4 or words[0] in _GENERIC:
        return ""
    alias = words[0]
    if re.search(r"\b(?:vs|versus|compar\w*|across|between|both|against|reconcile|other|sources?|"
                 r"canvases|databases?|warehouses?|datasets?|connections?)\b", question, re.I):
        return ""
    if _tokens(question).count(alias) == 1 and re.search(
        r"\b(?:in|from|for|on)\s+" + re.escape(alias) + r"(?=\s*([,?.!]|$))", question, re.I
    ):
        return alias
    return ""


def unreachable_sources(question: str, connection_id: str, *, strict: bool = False,
                        allow_shorthand: bool = True) -> list[Unreachable]:
    """The other sources of this install that ``question`` names and an answer on ``connection_id`` cannot read."""
    try:
        from pramanyx.db.registry import list_connections
        conns = list(list_connections())
    except Exception as exc:  # noqa: BLE001 — unknown is not refused
        if strict:
            raise
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "source scope: the connections could not be listed", counter="ask.source_scope")
        return []
    spaces: list[dict] = []
    try:
        from pramanyx.workspace.store import list_workspaces
        spaces = [w if isinstance(w, dict) else w.model_dump() for w in list_workspaces()]
    except Exception as exc:  # noqa: BLE001 — a source is still named by its connection and dataset
        if strict:
            raise
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "source scope: the workspaces could not be listed", counter="ask.source_scope")

    def names_of(c: dict) -> list[str]:
        meta = c.get("meta") or {}
        return [str(x) for x in (c.get("name"), c.get("schema_name"), meta.get("schema_name")) if x]

    here = next((c for c in conns if c.get("id") == connection_id), None)
    if here is None:
        if strict:
            raise ValueError("Unavailable source")
        return []
    current = frozenset("".join(_tokens(n)) for n in names_of(here))
    mine = set(current)
    my_spaces = [w for w in spaces if connection_id in (w.get("connection_ids") or [])]
    mine |= {"".join(_tokens(str(w.get("name") or ""))) for w in my_spaces}
    out: list[Unreachable] = []
    seen: set[str] = set()
    kinds = _kinds(conns)
    shorthand = active_shorthand(question, here) if allow_shorthand else ""
    # A shorter source alias inside an approved local metric is not a
    # second connection. Keep checking all other occurrences independently.
    metric_names = None
    for c in conns:
        cid = str(c.get("id") or "")
        if cid == connection_id or c.get("builtin"):
            continue
        theirs = [w for w in spaces if cid in (w.get("connection_ids") or []) and w not in my_spaces]
        for name in names_of(c) + [str(w.get("name") or "") for w in theirs]:
            if "".join(_tokens(name)) in mine:
                continue
            said = _named(question, name, kinds, current)
            if (said and shorthand and _tokens(name) == [shorthand]
                    and _tokens(name) != _tokens(c.get("name") or "")):
                continue
            if said and any("".join(_tokens(name)) in local for local in current):
                if metric_names is None:
                    metric_names = set()
                    try:
                        from pramanyx.semantic.metrics import list_metrics
                        metric_names = {"".join(_tokens(s)) for m in list_metrics(connection_id=connection_id)
                                        if m.status == "approved" for s in (m.name, m.label) if s}
                    except Exception as exc:
                        from pramanyx.kernel.errors import tolerate
                        tolerate(exc, "Keeping source restriction", counter="ask.source_metric_alias")
                said = _named(question, name, kinds, current | metric_names)
            if said and cid not in seen:
                seen.add(cid)
                out.append(Unreachable(said=said, connection=str(c.get("name") or cid), connection_id=cid,
                                       workspaces=[str(w.get("name") or "") for w in theirs if w.get("name")]))
                break
    return out


def said(question: str, connection_id: str) -> str:
    """The sentence a reader gets in place of an answer — or "" when every source the question names can be read."""
    found = unreachable_sources(question, connection_id)
    if not found:
        return ""
    try:
        from pramanyx.db.registry import list_connections
        here = next((str(c.get("name") or connection_id) for c in list_connections() if c.get("id") == connection_id),
                    connection_id)
    except Exception:  # noqa: BLE001
        here = connection_id
    # Prefer the full name in the refusal when a shared alias only occurred
    # inside it. This is display-only. Every detected conflict still blocks.
    mentions = list(dict.fromkeys(u.said for u in found))
    distinct = [name for name in mentions if _named(question, name, current=frozenset(
        "".join(_tokens(other)) for other in [here, *mentions] if len(_tokens(other)) > len(_tokens(name))
    ))]
    names = " and ".join(distinct or mentions)
    spaces = list(dict.fromkeys(w for u in found if u.said in distinct for w in u.workspaces))
    where = f" in {', '.join(spaces)}" if spaces else ""
    return (f"{names} can't be reached from here. This was not answered as a comparison. "
            f"Ask separately in {here} and the other source{where}.")

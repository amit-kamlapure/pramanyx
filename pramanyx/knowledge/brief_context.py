"""The briefing, as grounding context for a question asked *about* it.

"Ask this briefing" is a follow-up on an artifact the user is looking at — the verdict, the
findings behind it, the synthesis prose. Without that context the model answers as if the
question arrived cold, so "why is that?" or "break that down" has no referent.

The block is built SERVER-SIDE from the cached brief rather than posted up by the client. Three
reasons, all of which matter more than the small amount of plumbing it saves:

* **One artifact.** The answer is grounded in exactly the brief on screen — the same
  `conn:schema` cache entry the Briefing rendered — instead of whatever subset a component
  happened to serialize. The old ask box sent five lines: theme, headline, three findings.
* **No drift.** A client-assembled blob is a second, silently-diverging copy of the brief.
* **No prose on the wire** every turn, and nothing a caller can spoof into the prompt.

Bounded on purpose: a brief can carry dozens of findings, and this rides in front of a QUICK
answer. Caps below keep it to roughly a screenful.

A question can also be about ONE part of an edition — its lead, a figure, a chart, a table, a
finding, a decision (ROADMAP §6 item 46). The page names the part by its block's id and the
edition's period; :func:`edition_part` reads that block from the same kept edition, with every
source it reads — each one's own SQL, the governed metric a check measures, the rows it drew —
so the answer starts from the part's own definition and period. A part the edition does not hold
is refused in a sentence, never answered as a question about something else.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

# A brief's verdict + a handful of its cited findings is the useful part; the long tail is
# already reachable by asking. These bound the prompt cost of every single ask.
MAX_CITATIONS = 8
MAX_FINDING_CHARS = 260
MAX_NARRATIVE_CHARS = 1200
MAX_MEASURED = 12
MAX_KEY_METRICS = 8
MAX_METRIC_SQL_CHARS = 400

#: The ``surface`` the Briefing's own ask panel sends (`web/components/brief/BriefAskPanel.tsx`).
BRIEFING_SURFACE = "briefing"

#: A range Briefing's own cache key under its scope (`briefing/ranges.RangeSpec.key`), e.g.
#: ``range:last_month:2026-08-01..2026-08-31``. Anything else is refused rather than read: the
#: key is joined into a cache key, and a caller must not be able to walk the store with it.
# A range key, and — for an edition (Arc BC) — the reader it was written for: `@<group id>` or `@_organisation`.
PERIOD_KEY = re.compile(r"^range:[a-z_]+:\d{4}-\d{2}-\d{2}\.\.\d{4}-\d{2}-\d{2}(@[a-z0-9_-]{1,64})?$")


def _period_lines(period: dict[str, Any]) -> list[str]:
    """What the Briefing in view covers, said once, so "this month" and "the drop" in a question
    resolve to the window on screen rather than to whatever window the SQL writer guesses."""
    covers = str(period.get("covers") or "").strip()
    if not covers:
        return []
    label = str(period.get("label") or "").strip()
    line = f"PERIOD: the {label.lower() + ' ' if label else ''}Briefing for {covers}"
    compared = str(period.get("compared_with") or "").strip()
    withheld = str(period.get("compare_withheld") or "").strip()
    if withheld:
        line += f", not compared with any earlier period because {withheld}"
    elif compared:
        line += f", compared with {compared}"
    if period.get("start") and period.get("end"):
        line += f" (dates from {period['start']} up to but not including {period['end']})"
    as_of = str(period.get("as_of") or "").strip()
    from pramanyx.settling.answer import answer_of_block

    lag = period.get("lag_days")
    if as_of:
        line += f"; read as of {as_of}"
    if answer_of_block(period).live:
        line += f"; {answer_of_block(period).clause()}"
    elif period.get("no_data"):
        # 2026-11-17 — the period is the one asked (`kernel/clock.py`): data that ended before it holds nothing for it.
        line += f"; the data ended on {period.get('data_through')}, before it, so there is no data for this period"
    elif period.get("data_ended") and period.get("still_moving"):
        line += f"; no data has arrived since {period.get('data_through')}, and its tables had not settled when it stopped"
    elif period.get("data_ended"):
        line += f"; the data ended on {period.get('data_through')}, so every figure is final"
    elif answer_of_block(period).never_settled:
        line += f"; {answer_of_block(period).clause()}"
    elif isinstance(lag, int) and lag > 0:
        line += f", and the newest {lag} day{'s' if lag != 1 else ''} of data may still change"
    out = [line + "."]
    moving = [str(t) for t in (period.get("still_moving") or []) if str(t).strip()]
    if moving:
        out.append(f"STILL MOVING (figures from these may change): {', '.join(moving[:8])}")
    return out


def _figure(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:,.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else f"{value:,}"
    return str(value)


def _measured_lines(period: dict[str, Any]) -> list[str]:
    """The headline metrics the Briefing measured for its window, as it showed them — and the
    ones it could not measure, with why, so a question about one is not answered as if it
    had a figure."""
    out: list[str] = []
    measured = [m for m in (period.get("measured") or []) if isinstance(m, dict)]
    if measured:
        out.append("MEASURED FOR THIS PERIOD (as the Briefing shows them):")
        for m in measured[:MAX_MEASURED]:
            text = f"  - {m.get('name') or m.get('metric')}: {_figure(m.get('current'))}"
            if m.get("previous") is not None:
                text += f" (previous period {_figure(m.get('previous'))}"
                rel = m.get("rel")
                text += f", {rel * 100:+.1f}%)" if isinstance(rel, (int, float)) else ")"
            if m.get("status"):
                text += f" [{m['status']}]"
            out.append(text)
    unmeasured = [u for u in (period.get("unmeasured") or []) if isinstance(u, dict)]
    if unmeasured:
        out.append("NOT MEASURED FOR THIS PERIOD (no figure on screen, and why):")
        for u in unmeasured[:MAX_MEASURED]:
            out.append(f"  - {u.get('name')}: {u.get('reason')}")
    return out


def _key_metric_lines(key_metrics: list[dict[str, Any]] | None) -> list[str]:
    """The Briefing's Key Metrics tiles, by definition. The tiles are computed in the browser
    from the business profile's own SQL, so the figures are not on the server — but how each is
    computed is, and a question about a tile should measure it the way the tile does."""
    rows = [k for k in (key_metrics or []) if isinstance(k, dict) and k.get("name")]
    if not rows:
        return []
    out = ["KEY METRICS ON THE PAGE (each tile's own definition — measure a tile this way):"]
    for k in rows[:MAX_KEY_METRICS]:
        sql = " ".join(str(k.get("value_sql") or "").split())
        if len(sql) > MAX_METRIC_SQL_CHARS:
            sql = sql[:MAX_METRIC_SQL_CHARS] + "…"
        out.append(f"  - {k['name']}" + (f": {sql}" if sql else ""))
    return out


#: The head of the block when the person is NOT looking at the Briefing — every other answer in the scope is handed the
#: latest one as context. It was headed "THE BRIEFING THE USER IS LOOKING AT — the question is most likely ABOUT this" on
#: every surface, and an answer about October asked from Discover repeated the November Briefing's own note, "Figures
#: for days after 2026-11-01 are provisional" (theLook, 2026-11-30).
_NOT_ON_SCREEN = [
    "THE LATEST BRIEFING FOR THIS DATA — the person is not looking at it; it is context for what they may refer to.",
    "It speaks of its own period only: say nothing it says about that period (what is provisional, settled or final",
    "there) in an answer about any other period. It is CONTEXT, not a source of numbers: every figure in your answer",
    "must still come from the query you run.", ""]


def _head(on_screen: bool) -> list[str]:
    if not on_screen:
        return list(_NOT_ON_SCREEN)
    return ["THE BRIEFING THE USER IS LOOKING AT — the question is most likely ABOUT this.",
            "Use it to resolve references ('that', 'the drop', 'those brands') and to stay on the",
            "same entities and time window. It is CONTEXT, not a source of numbers: every figure",
            "in your answer must still come from the query you run.", ""]


def build_brief_block(brief: dict[str, Any] | None, *,
                      key_metrics: list[dict[str, Any]] | None = None, on_screen: bool = True) -> str:
    """A prompt block describing the brief in view, or "" when there is nothing to say.

    Empty is the honest default: no brief cached for this scope means the user is not looking
    at one, and inventing context would be worse than having none. A RANGE Briefing whose
    period was built but quiet still says its period and what it measured — the reader is
    looking at that window."""
    if not isinstance(brief, dict):
        return ""
    if brief.get("composed"):
        return _edition_block(brief, on_screen=on_screen)
    theme = (brief.get("headline_theme") or "").strip()
    narrative = (brief.get("narrative") or "").strip()
    citations = brief.get("citations") or []
    period = brief.get("period") if isinstance(brief.get("period"), dict) else {}
    period_lines = _period_lines(period) if period else []
    measured_lines = _measured_lines(period) if period else []
    if not (theme or narrative or citations or period_lines):
        return ""

    lines: list[str] = _head(on_screen)
    lines += period_lines
    if period_lines and not (theme or narrative):
        lines.append("No narrative was written for this period; only its figures below are on screen.")
    if theme:
        lines.append(f"VERDICT: {theme}")
    if narrative:
        text = narrative[:MAX_NARRATIVE_CHARS]
        if len(narrative) > MAX_NARRATIVE_CHARS:
            text += "…"
        lines.append(f"SYNTHESIS: {text}")
    if citations:
        lines.append("FINDINGS IT CITES:")
        for c in citations[:MAX_CITATIONS]:
            if not isinstance(c, dict):
                continue
            finding = (c.get("finding") or "").strip()
            if not finding:
                continue
            if len(finding) > MAX_FINDING_CHARS:
                finding = finding[:MAX_FINDING_CHARS] + "…"
            domain = (c.get("domain") or "").strip()
            lines.append(f"  - {f'[{domain}] ' if domain else ''}{finding}")
    lines += measured_lines
    lines += _key_metric_lines(key_metrics)
    lines.append("")
    return "\n".join(lines)


def _edition_block(edition: dict[str, Any], *, on_screen: bool = True) -> str:
    """An edition the model composed (Arc BC), as the question's context: its period, every block's words as the
    reader sees them, and what each source it cites is — never its rows: numbers come from the query the answer
    runs."""
    import re as _re

    from pramanyx.briefing.compose.spec import written_blocks
    plain = lambda t: _re.sub(r"\{([^{}|]+)\|[A-Za-z0-9_\-]+\}", r"\1", t or "")   # noqa: E731
    period = edition.get("period") if isinstance(edition.get("period"), dict) else {}
    reader = edition.get("reader") or {}
    lines = _head(on_screen)
    lines += _period_lines(period) if period else []
    if reader.get("name"):
        lines.append(f"WRITTEN FOR: {reader['name']}")
    lines.append("ON SCREEN, IN ORDER:")
    for b in written_blocks(edition)[:MAX_CITATIONS * 2]:
        words = " ".join(plain(b.get(k)) for k in ("title", "text", "sub") if b.get(k)).strip()
        if words:
            lines.append(f"  - [{b.get('type')}] {words[:MAX_FINDING_CHARS]}")
    sources = edition.get("sources") or {}
    if sources:
        lines.append("WHAT IT READS:")
        for sid, src in list(sources.items())[:MAX_CITATIONS * 2]:
            lines.append(f"  - {sid}: {src.get('label')} ({src.get('kind')}; columns {', '.join(src.get('columns') or [])})")
    lines.append("")
    return "\n".join(lines)


def _key_metrics(connection_id: str, schema: str | None) -> list[dict[str, Any]]:
    """The Key Metrics tiles' definitions: the business profile's north-star metrics with SQL,
    the same list `IndustryKpiStrip` measures. Read-only; [] when there is no profile."""
    try:
        from pramanyx.business_profile import store as _pstore
        profile = _pstore.load(connection_id, schema)
    except Exception:  # noqa: BLE001 — the tiles are context; their absence is not an error
        return []
    metrics = getattr(profile, "north_star_metrics", None) if profile is not None else None
    if metrics is None and isinstance(profile, dict):
        metrics = profile.get("north_star_metrics")
    out = []
    for m in metrics or []:
        name = getattr(m, "name", None) if not isinstance(m, dict) else m.get("name")
        sql = getattr(m, "value_sql", None) if not isinstance(m, dict) else m.get("value_sql")
        if name and str(sql or "").strip():
            out.append({"name": str(name), "value_sql": str(sql)})
    return out


def brief_block_for_scope(connection_id: str, schema: str | None, canvas_id: str | None = None,
                          *, period_key: str = "", from_briefing: bool = False, scope_key: str = "") -> str:
    """The brief block for a (connection, schema) or canvas — "" when none is cached.

    Mirrors the scope key the briefing route stamps, so the ask is grounded in the SAME entry
    the user is reading and can never pick up a different schema's brief. ``period_key`` is
    the range Briefing the user has open: a range Briefing is cached under
    ``<scope>#<period key>``, and without it the ask read the standing entry — a different
    Briefing from the one on screen, or none at all (`workspace:uber_ncr` had only range
    entries, 2026-10-07). ``from_briefing`` is set when the question was asked FROM the Briefing:
    only then are the Key Metrics tiles on the page, so only then are they described — every
    other quick answer in the scope gets the block exactly as before.

    ``scope_key`` is the scope the edition is KEPT under, resolved by the caller with the edition routes' own resolver
    (`routers.exploration.edition_scope`). Without it this read its own guess — ``canvas:<id>`` for every canvas, the
    schema as passed — and a canvas on every table (whose edition is the dataset's) or a dataset named another way
    was told "has not been built" beside the very edition the page drew (2026-11-09, found building §6 item 46)."""
    from pramanyx.knowledge.briefing import peek_briefing, peek_entry

    scope_key = scope_key or (f"canvas:{canvas_id}" if canvas_id else (
        f"{connection_id}:{schema}" if schema else connection_id
    ))
    key_metrics = _key_metrics(connection_id, schema) if (from_briefing and not canvas_id) else []
    period_key = (period_key or "").strip()
    if period_key and PERIOD_KEY.match(period_key):
        if not canvas_id:
            from pramanyx.briefing.workspace import saved_scope
            from pramanyx.workspace.context import current_workspace_id
            scope_key = saved_scope(current_workspace_id(), connection_id, None if scope_key == connection_id else schema,
                                    period_key, scope_key)
        entry = peek_entry(f"{scope_key}#{period_key}")
        if entry is None:
            # Said, never implied: the user has a period open that has no Briefing built.
            return ("THE BRIEFING THE USER IS LOOKING AT has not been built for the period they "
                    f"have open ({period_key}); there is no verdict or finding on screen to refer to.\n")
        return build_brief_block(entry, key_metrics=key_metrics, on_screen=True)   # a period the person has open
    return build_brief_block(peek_briefing(scope_key), key_metrics=key_metrics, on_screen=from_briefing)


# ── one part of an edition, as what a question is about (ROADMAP §6 item 46) ─────────────────

#: The most rows of one source a part hands the conversation: what a block draws, never every row the evidence
#: panel holds. Its SQL is handed whole up to a bound, so anything past the rows is one query away.
MAX_PART_ROWS = 20
MAX_PART_SQL_CHARS = 2000
#: What the conversation is handed at most, as the SP-15 focus and an FA-2 subject are.
_MAX_PART_PROSE = 8000
#: The block types whose words ARE the part (they draw no chart): said by their words when they carry no title.
_SPOKEN = ("lead", "quiet", "decision")


@dataclass
class EditionPart:
    """One part of an edition a question is about, read from the edition the page drew: the block, every source it
    reads — each with its own SQL, the governed metric a check measures, its status and the rows it drew — and the
    edition's period. ``refused`` is why the part could not be read, in a sentence; the turn is refused with it."""
    refused: str = ""
    period_key: str = ""
    what: str = ""
    block: dict = field(default_factory=dict)
    sources: list[dict] = field(default_factory=list)
    period: dict = field(default_factory=dict)
    reader: str = ""

    kind = "briefing"

    def words(self) -> str:
        """The part in one line, as the reader is told it: "About “Top clients by storefront” · the week …"."""
        covers = str(self.period.get("covers") or "").strip()
        return f"About “{self.what}”" + (f" · {covers}" if covers else "")

    def receipt(self, carried: bool) -> dict:
        """The route receipt's key: which part, read on which period, from which sources and metrics — and whether
        the body answering read it."""
        return {"kind": self.kind, "said": self.words(), "block": self.block.get("id", ""),
                "type": self.block.get("type", ""), "period": self.period_key,
                "start": self.period.get("start"), "end": self.period.get("end"),
                "sources": [{"id": s["id"], "kind": s["kind"], **({"metric": s["metric"]} if s.get("metric") else {})}
                            for s in self.sources],
                "carried": bool(carried)}

    def prose(self) -> str:
        """The part for the conversation, as a tool result its claims are bound to (the SP-15 law)."""
        body = {"part": self.words(), "block": self.block, "reader": self.reader,
                "period": {k: self.period.get(k) for k in ("key", "covers", "start", "end", "compared_with", "as_of")
                           if self.period.get(k)},
                "sources": self.sources}
        start, end = self.period.get("start"), self.period.get("end")
        window = f" ({start} up to but not including {end})" if start and end else ""
        return ("## On screen\n"
                f"The reader asks about one part of the Briefing they are reading: {self.words()}. Start from this "
                "part's own definition — the SQL of each source it reads and the governed metric a check measures — "
                f"over the edition's period{window}, and widen only when the question asks for more. The figures "
                "below are this part as the page drew them: cite them, or run its SQL again for anything they do not "
                "hold:\n```json\n"
                + json.dumps(body, ensure_ascii=False, default=str)[:_MAX_PART_PROSE] + "\n```")


def _checks_read(reads: list[str], held: dict) -> set[str]:
    """The checks a block's sources measure: a check itself, or the check a breakdown or a drill breaks down."""
    out: set[str] = set()
    for sid in reads:
        raw = held.get(sid) if isinstance(held.get(sid), dict) else {}
        if raw.get("kind") == "check":
            out.add(sid)
        elif raw.get("kind") in ("breakdown", "drill"):
            out.add(str((raw.get("facts") or {}).get("check") or ""))
    return out - {""}


def _part_source(raw: dict, figures: dict) -> dict:
    """One source as the conversation is handed it: what it is, how it was measured, its own SQL and metric, and
    the rows the page drew from it, at most :data:`MAX_PART_ROWS`."""
    kind = str(raw.get("kind") or "")
    facts = raw.get("facts") if isinstance(raw.get("facts"), dict) else {}
    sid = str(raw.get("id") or "")
    check = sid if kind == "check" else str(facts.get("check") or "") if kind in ("breakdown", "drill") else ""
    metric = (figures.get(check) or {}).get("metric") if check else None
    sql = " ".join(str(raw.get("sql") or "").split())
    rows = list(raw.get("rows") or [])
    out: dict[str, Any] = {"id": sid, "label": raw.get("label") or sid, "kind": kind,
                           "status": raw.get("status") or "final"}
    if metric:
        out["metric"] = metric
    if check and check != sid:
        out["check"] = check
    if sql:
        out["sql"] = sql if len(sql) <= MAX_PART_SQL_CHARS else sql[:MAX_PART_SQL_CHARS] + "…"
    for k in ("note", "unit"):
        if raw.get(k):
            out[k] = raw[k]
    if raw.get("caveats"):
        out["caveats"] = list(raw["caveats"])
    if facts:
        out["facts"] = facts
    if raw.get("columns"):
        out["columns"] = list(raw["columns"])
        out["rows"] = rows[:MAX_PART_ROWS]
        if len(rows) > MAX_PART_ROWS:
            out["rows_held"] = len(rows)
    return out


def edition_part(scope_key: str, period_key: str, block_id: str, *, source: str = "") -> EditionPart:
    """The part of the edition kept under ``scope_key`` for ``period_key`` (``range:…@<reader>``) whose block is
    ``block_id`` — with ``source``, the one it draws now when a reader drilled it — read from the kept edition, never
    from the page. A READ: nothing is measured, written or spent. Refused, in a sentence, when the edition is not
    written, does not hold the block, or the block does not read ``source``."""
    from pramanyx.briefing.compose.spec import Block, plain, sources_of, written_blocks
    from pramanyx.knowledge.briefing import peek_entry

    period_key = (period_key or "").strip()
    if not PERIOD_KEY.match(period_key) or "@" not in period_key:
        return EditionPart(refused="A part of a Briefing is named with the period and reader of the edition it is "
                                   "on, and this question named neither.")
    entry = peek_entry(f"{scope_key}#{period_key}")
    if not (isinstance(entry, dict) and entry.get("composed")):
        return EditionPart(period_key=period_key,
                           refused="No Briefing is written for that range and reader, so it holds no part to ask "
                                   "about. Write it, then ask.")
    raw = next((b for b in written_blocks(entry) if isinstance(b, dict) and b.get("id") == block_id), None)
    if raw is None:
        return EditionPart(period_key=period_key,
                           refused=f"This Briefing does not hold the part you asked about ({block_id[:60]}): it was "
                                   "written again after the page was read, or never held it. Read the page again, "
                                   "then ask.")
    try:
        reads = sources_of(Block.model_validate(raw))
    except ValueError:
        return EditionPart(period_key=period_key, refused="The part you asked about could not be read from the "
                                                          "Briefing it is on.")
    held = entry.get("sources") if isinstance(entry.get("sources"), dict) else {}
    named = (source or "").strip()
    drilled = isinstance(held.get(named), dict) and held[named].get("kind") == "drill" and \
        str((held[named].get("facts") or {}).get("check") or "") in _checks_read(reads, held)
    first = held.get(named) if drilled else held.get(reads[0]) if reads else None
    title = plain(str(raw.get("title") or "")).strip()
    words = plain(str(raw.get("text") or "")).strip()
    if drilled:
        what = str(first.get("label") or named)
    elif title:
        what = title
    elif raw.get("type") not in _SPOKEN and isinstance(first, dict) and first.get("label"):
        what = str(first["label"])
    else:
        what = words if len(words) <= 80 else words[:79].rstrip() + "…"
    if named and named not in reads and not drilled:
        return EditionPart(period_key=period_key,
                           refused=f"“{what}” does not read the source {named[:60]}, so the question cannot start "
                                   "from it. Read the page again, then ask.")
    period = entry.get("period") if isinstance(entry.get("period"), dict) else {}
    figures = {f.get("id"): f for f in period.get("measured") or [] if isinstance(f, dict)}
    ids = list(dict.fromkeys(([named] if named else []) + reads))
    reader = entry.get("reader") if isinstance(entry.get("reader"), dict) else {}
    block = {"id": raw.get("id"), "type": raw.get("type"),
             **{k: plain(str(raw[k])).strip() for k in ("kicker", "title", "text", "sub") if raw.get(k)}}
    return EditionPart(period_key=period_key, what=what or str(block_id), block=block, period=period,
                       reader=str(reader.get("name") or "the organisation"),
                       sources=[_part_source(held[sid], figures) for sid in ids if isinstance(held.get(sid), dict)])

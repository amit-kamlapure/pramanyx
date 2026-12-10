"""SQLite-backed store for human verdicts on investigation findings (Bet 0, 0-V).

Every verdict is org-scoped (`org_id` from the request context) so multi-tenant falls out
for free, matching the rest of the platform. Mirrors the PRAGMA-free additive-schema idiom
of `pramanyx/org/store.py`. Best-effort, never raises into the request path beyond validation.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from pramanyx.org.context import current_org_id
from pramanyx.util.time import now_iso as _now
from pramanyx.db.migrations import Migration, add_column_if_missing, run_migrations
from pramanyx.db.sqlite_util import resolve_db_path
from pramanyx.db.backend import connect_store
from pramanyx.db.store_pool import ensure_once

_DB_PATH = resolve_db_path("PRAMANYX_VERDICTS_DB", Path(__file__).parent.parent.parent / "data" / "verdicts.db")


def _add_closeloop_cols(c: "sqlite3.Connection") -> None:
    # The SQL that produced a judged finding + any human correction — what lets a
    # verdict feed back into the planner instead of dying as a bare label.
    add_column_if_missing(c, "finding_verdicts", "sql_source", "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, "finding_verdicts", "corrected_sql", "TEXT NOT NULL DEFAULT ''")


def _add_agent_col(c: "sqlite3.Connection") -> None:
    # AO-7a — WHOSE answer was judged. The platform learned per connection; an agent
    # learned nothing as itself, because no verdict knew which agent had answered.
    add_column_if_missing(c, "finding_verdicts", "agent_id", "TEXT NOT NULL DEFAULT ''")


def _add_by_col(c: "sqlite3.Connection") -> None:
    # People (2026-11-15) — WHO judged it. Eleven verdicts stood on the live install and not one named a person, so
    # the Record's approvals read "a person" and no one's word could ever be weighed. Rows before this stay unnamed:
    # they are history, and guessing a name for them would be inventing one.
    add_column_if_missing(c, "finding_verdicts", "judged_by", "TEXT NOT NULL DEFAULT ''")


def _add_withdrawn_cols(c: "sqlite3.Connection") -> None:
    # A person may take their word back (2026-12-09, the audit: a correction could be recorded and never seen or
    # removed again). Superseded, not deleted: the row keeps what was said, and says when, by whom and why it stopped
    # counting. Every reader below leaves a withdrawn verdict out (`_LIVE`).
    add_column_if_missing(c, "finding_verdicts", "withdrawn_at", "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, "finding_verdicts", "withdrawn_by", "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, "finding_verdicts", "withdrawn_why", "TEXT NOT NULL DEFAULT ''")


# Schema evolution (DATA-05). The `finding_verdicts` base table is v1; changes are Migration(v>=2).
_MIGRATIONS = [Migration(2, "close-the-loop columns (sql_source, corrected_sql)", _add_closeloop_cols),
               Migration(3, "agent_id (the custom agent whose answer was judged)", _add_agent_col),
               Migration(4, "judged_by (the person whose verdict it is)", _add_by_col),
               Migration(5, "a verdict may be withdrawn: kept, and read by nothing", _add_withdrawn_cols)]

#: The predicate every reader of the store shares: a withdrawn verdict is history, and counts for nothing.
_LIVE = "withdrawn_at = ''"


def _person(by: str) -> str:
    """The one spelling a verdict's person is stored under: ``user:<id>``. Unsaid is the person this request acts
    for (`authz.acting_person`) — a door never takes a name from its body. An agent or the system is not a person,
    and a verdict is a person's word: refused, not recorded under a name that would read as someone's."""
    from pramanyx.security.authz import acting_person
    who = (by or "").strip() or acting_person(None)
    if who.startswith(("agent:", "service:", "system")):
        raise ValueError(f"a verdict is a person's word; {who!r} is not a person")
    return who if who.startswith("user:") else f"user:{who}"

# accept = the finding is correct/useful · correct = right direction but a detail is wrong
# · reject = wrong or misleading. These are the labels the trust economy calibrates against.
VERDICTS = ("accept", "correct", "reject")


def _conn() -> sqlite3.Connection:
    c = connect_store(_DB_PATH)
    c.row_factory = sqlite3.Row
    ensure_once(c, _ensure_schema)
    return c


def _ensure_schema(c: sqlite3.Connection) -> None:
    c.execute("""
        CREATE TABLE IF NOT EXISTS finding_verdicts (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            org_id          TEXT NOT NULL,
            connection_id   TEXT NOT NULL DEFAULT '',
            investigation_id TEXT NOT NULL DEFAULT '',
            verdict         TEXT NOT NULL,
            note            TEXT NOT NULL DEFAULT '',
            headline        TEXT NOT NULL DEFAULT '',
            sql_source      TEXT NOT NULL DEFAULT '',
            corrected_sql   TEXT NOT NULL DEFAULT '',
            created_at      TEXT NOT NULL
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS ix_verdicts_org_conn "
              "ON finding_verdicts (org_id, connection_id)")
    run_migrations(c, _MIGRATIONS, store="verdicts")
    c.commit()


def record_verdict(
    connection_id: str,
    investigation_id: str,
    verdict: str,
    note: str = "",
    headline: str = "",
    sql_source: str = "",
    corrected_sql: str = "",
    agent_id: str = "",
    by: str = "",
) -> dict:
    """Persist a human verdict on a finding. Raises ValueError on an invalid verdict label
    (the only failure the caller must handle); everything else is a normal insert.

    ``sql_source`` is the SQL that produced the judged finding and ``corrected_sql`` an
    optional human fix — the structural payload the planner reads back (P1 close-the-loop).
    Both are optional so every existing caller keeps working unchanged.

    AO-7a/7b: what the caller did not say is read from the turn's own record — the agent
    that answered, the connection, the headline and the SQL. A Slack ✅ arrives with an
    investigation id and little else; before this it was stored as a verdict on nothing in
    particular, and no agent could learn from it.

    ``by`` is the person whose verdict it is (`_person`): a door passes the person its request acts for."""
    v = (verdict or "").strip().lower()
    if v not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}, got {verdict!r}")
    by = _person(by)
    _OVERRULED.clear()          # the few-shot memory's tombstone reads the verdict store fresh from here on
    _ACCEPTED.clear()
    turn = _turn_record(investigation_id) if investigation_id else {}
    if turn:
        agent_id = agent_id or str(turn.get("agent_id") or "")
        connection_id = connection_id or str(turn.get("connection_id") or "")
        headline = headline or str(turn.get("headline") or "")
        sql_source = sql_source or str(turn.get("sql") or "")
    org = current_org_id()
    now = _now()
    c = _conn()
    try:
        from pramanyx.db.backend import insert_returning_id
        new_id = insert_returning_id(
            c,
            "INSERT INTO finding_verdicts "
            "(org_id, connection_id, investigation_id, verdict, note, headline, "
            "sql_source, corrected_sql, created_at, agent_id, judged_by) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (org, connection_id or "", investigation_id or "", v, note or "", headline or "",
             sql_source or "", corrected_sql or "", now, agent_id or "", by),
        )
        c.commit()
        # MI-2 — the verdict just made this run's evidence permanent. Best-effort and
        # AFTER the commit: the verdict is the durable thing, pinning is bookkeeping.
        from pramanyx.obs.session_log import pin_run
        pin_run(investigation_id=investigation_id or "")
        # A1 — the decision corpus's return path, and the ONLY caller `mark_outcome` has
        # ever had. This run's route, definition and tool picks led to the finding a person
        # just judged, so the judgement is theirs too. `accept` is deliberately not
        # propagated: it means the finding was right, which does not establish that any
        # individual pick was — but `reject` does rule the chain out, and a label that can
        # come out negative is the whole point (before this, every row read 'ok').
        # Best-effort and after the commit, like the pin above.
        if v in ("reject", "correct"):
            from pramanyx.learning.decisions import mark_outcomes_for_run
            mark_outcomes_for_run(inv_id=investigation_id or "",
                                  outcome="rejected" if v == "reject" else "corrected")
            # PENDING item 24 — the few-shot memory forgets what a person overruled. After the commit: the verdict is
            # the tombstone every later write and read of the memory checks, so a failed eviction here only leaves a
            # point that the next search already refuses.
            from pramanyx.tools.prior_analyses import forget_answer
            forget_answer(investigation_id or "")
        result = {
            "id": new_id, "org_id": org, "connection_id": connection_id or "",
            "investigation_id": investigation_id or "", "verdict": v,
            "note": note or "", "headline": headline or "",
            "sql_source": sql_source or "", "corrected_sql": corrected_sql or "",
            "created_at": now, "agent_id": agent_id or "", "judged_by": by,
        }
    finally:
        c.close()
    # AO-7c/7d — the agent's own loop, behind its flag: an accepted answer becomes an
    # UNCERTIFIED golden candidate on the agent's Quality tab, and every Nth verdict on
    # the agent re-runs its evaluation. Best-effort, after the commit.
    if agent_id:
        try:
            from pramanyx.custom_agents.learning import on_verdict
            on_verdict(agent_id, verdict=v, investigation_id=investigation_id or "",
                       question=str(turn.get("question") or ""), sql=sql_source or "",
                       headline=headline or "")
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the agent's learning loop is best-effort; the verdict stands",
                     counter="verdicts.agent_loop")
    # THE CONFIRMATION LOOP — a person's word reaches the claim the answer booked. A Right raises it to the tier a
    # person's word carries, which is what the graph shows the planner as ground for the next answer; a Wrong
    # withdraws it. Until 2026-11-14 a verdict reached the statistics, the exports and the corrections prompt, and
    # never the Record: on that day 1,036 findings stood in the graph and not one was a person's. Best-effort and
    # after the commit, like everything above: the verdict is the durable thing.
    if connection_id and investigation_id:
        try:
            from pramanyx.record import writers as _record
            who = by                    # the verdict's person, not the sign-in contextvar (empty with sign-in off)
            moved = (_record.approve_answer_claims(connection_id=connection_id, inv_id=investigation_id,
                                                   verdict_id=new_id, by=who) if v == "accept"
                     else _record.withdraw_answer_claims(connection_id=connection_id, inv_id=investigation_id,
                                                         reason=note or "", verdict_id=new_id, by=who))
            result["claims"] = moved
            if moved:
                refresh_graphs_behind(connection_id, org)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "a verdict's reach to the Record is best-effort; the verdict stands",
                     counter="verdicts.record_loop")
    # Verdict → Ambiguity Ledger bridge: a reviewer's reject/correct on a headlined finding
    # crystallizes as the HIGHEST-authority resolution (overrides any probe/user reading on that
    # question). Best-effort; never fails the verdict write.
    if v in ("reject", "correct") and (headline or "").strip():
        try:
            from pramanyx.semantic.ambiguity_ledger import crystallize_verdict
            crystallize_verdict(connection_id or "", headline, org_id=org,
                                corrected_sql=corrected_sql or "", note=note or "")
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "verdict→ledger crystallization is best-effort",
                     counter="verdicts.ledger_bridge")
    return result


def refresh_graphs_behind(connection_id: str, org: str) -> None:
    """The connection's graphs are rebuilt from the Record, off the request: a claim's tier changed, and the graph
    is a projection of it. A node is named by its claim's VERSION, so an approval is a new node and only a rebuild
    replaces the old one. One thread, every schema the connection has a graph for; a failure is counted, not raised."""
    import threading

    def _go() -> None:
        from pramanyx.kernel.errors import tolerate
        try:
            from pramanyx.ontology.context_graph_store import load_graphs_for_connection
            from pramanyx.ontology.graph_freshness import refresh_context_graph
            schemas = {g.schema_name or None for g in load_graphs_for_connection(org, connection_id)} or {None}
            for schema in schemas:
                refresh_context_graph(connection_id, schema, org_id=org, force=True)
        except Exception as exc:  # noqa: BLE001
            tolerate(exc, "the graph rebuild after a verdict is best-effort; the next rebuild picks the claim up",
                     counter="verdicts.graph_refresh")

    threading.Thread(target=_go, name="verdict-graph-refresh", daemon=True).start()


def sql_key(sql: str) -> str:
    """One query as the verdict store compares it: case, spacing and a trailing semicolon are not a different query.
    The ONE normalisation the tombstone below and the training exporters share."""
    return " ".join(str(sql or "").strip().rstrip(";").lower().split())


#: `overruled` is read on every search of the few-shot memory; a verdict clears it at once in this process, and a
#: sibling worker's copy is at most this old — its vector points were evicted when the verdict was recorded anyway.
_OVERRULED_TTL_S = 30.0
_OVERRULED: dict[tuple[str, str], tuple[float, tuple[set[str], set[str]]]] = {}


def overruled(connection_id: str = "") -> tuple[set[str], set[str]]:
    """The answers a person has overruled — each one's LATEST verdict is ``reject`` or ``correct`` — and the SQL they
    ran, normalised (`sql_key`), in this organisation (and on ``connection_id`` when one is given).

    The authority over what the few-shot memory may hold (PENDING item 24). It is a tombstone in AGENTS.md's sense: a
    point evicted from the vector store comes back on the next reindex, backfill, or the same query answered again —
    the verdict does not, so memory is checked against it when a point is written AND when one is read. A later
    ``accept`` on the same answer lifts it: a person may change their mind.

    The SQL is the verdict's own when it carries one, else the answer's — but only when the answer ran ONE distinct
    statement: a run that issued several has no single query its verdict rests on (the rule `lib/verdictSql` holds
    every grading surface to)."""
    import time
    key = (current_org_id() or "", connection_id or "")
    hit = _OVERRULED.get(key)
    if hit and time.monotonic() - hit[0] < _OVERRULED_TTL_S:
        return set(hit[1][0]), set(hit[1][1])
    answers, queries = _overruled_now(connection_id)
    _OVERRULED[key] = (time.monotonic(), (answers, queries))
    return set(answers), set(queries)


def _overruled_now(connection_id: str) -> tuple[set[str], set[str]]:
    where, params = "org_id=?", [current_org_id()]
    if connection_id:
        where += " AND connection_id=?"
        params.append(connection_id)
    c = _conn()
    try:
        rows = c.execute(
            f"SELECT investigation_id, verdict, sql_source FROM finding_verdicts WHERE id IN ("
            f"SELECT MAX(id) FROM finding_verdicts WHERE {where} AND {_LIVE} AND investigation_id != '' "
            f"GROUP BY investigation_id)", params).fetchall()
    finally:
        c.close()
    answers, queries, unnamed = set(), set(), []
    for r in rows:
        if r["verdict"] in ("reject", "correct"):
            answers.add(r["investigation_id"])
            if (r["sql_source"] or "").strip():
                queries.add(sql_key(r["sql_source"]))
            else:
                unnamed.append(r["investigation_id"])
    if unnamed:
        from pramanyx.db.history import sql_ran_by_ids
        for ran in sql_ran_by_ids(unnamed).values():
            sole = {sql_key(s) for s in ran}
            if len(sole) == 1:
                queries |= sole
    return answers, queries


def latest_verdict(investigation_id: str) -> Optional[dict]:
    """The newest verdict this organisation recorded on one answer, or None."""
    if not investigation_id:
        return None
    c = _conn()
    try:
        row = c.execute(f"SELECT * FROM finding_verdicts WHERE org_id=? AND investigation_id=? AND {_LIVE} "
                        "ORDER BY id DESC LIMIT 1", (current_org_id(), investigation_id)).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def verdict_stats(connection_id: Optional[str] = None) -> dict:
    """Counts by verdict for the current org (optionally filtered to one connection) plus the
    acceptance rate — the headline calibration signal the trust economy reads."""
    org = current_org_id()
    c = _conn()
    try:
        if connection_id:
            rows = c.execute(
                f"SELECT verdict, COUNT(*) n FROM finding_verdicts "
                f"WHERE org_id=? AND connection_id=? AND {_LIVE} GROUP BY verdict",
                (org, connection_id),
            ).fetchall()
        else:
            rows = c.execute(
                f"SELECT verdict, COUNT(*) n FROM finding_verdicts WHERE org_id=? AND {_LIVE} GROUP BY verdict",
                (org,),
            ).fetchall()
    finally:
        c.close()
    counts = {v: 0 for v in VERDICTS}
    for r in rows:
        if r["verdict"] in counts:
            counts[r["verdict"]] = r["n"]
    total = sum(counts.values())
    # acceptance credits a full accept and a half-credit "correct" (right direction).
    acceptance = round((counts["accept"] + 0.5 * counts["correct"]) / total, 3) if total else None
    return {"counts": counts, "total": total, "acceptance_rate": acceptance,
            "trend": _acceptance_trend(org, connection_id)}


def _acceptance_trend(org: str, connection_id: Optional[str], weeks: int = 8) -> list[dict]:
    """Weekly acceptance for the last ``weeks`` ISO weeks (oldest first) — the
    product's per-connection accuracy TREND (S3). Same half-credit convention as
    the headline rate. Weeks with no verdicts are simply absent: an empty week is
    "no measurements", which must not render as 0% accuracy."""
    c = _conn()
    try:
        where = f"WHERE org_id=? AND {_LIVE}"
        params: list = [org]
        if connection_id:
            where += " AND connection_id=?"
            params.append(connection_id)
        rows = c.execute(
            f"SELECT substr(created_at, 1, 10) d, verdict FROM finding_verdicts {where}",
            tuple(params),
        ).fetchall()
    finally:
        c.close()
    from collections import defaultdict
    from datetime import date, timedelta
    by_week: dict[str, dict] = defaultdict(lambda: {"accept": 0, "correct": 0, "reject": 0})
    cutoff = (date.today() - timedelta(weeks=weeks)).isoformat()
    for r in rows:
        d = r["d"] or ""
        if len(d) == 10 and d >= cutoff:
            try:
                y, w, _ = date.fromisoformat(d).isocalendar()
            except ValueError:
                continue
            wk = f"{y}-W{w:02d}"
            if r["verdict"] in by_week[wk]:
                by_week[wk][r["verdict"]] += 1
    out = []
    for wk in sorted(by_week):
        n = sum(by_week[wk].values())
        rate = round((by_week[wk]["accept"] + 0.5 * by_week[wk]["correct"]) / n, 3)
        out.append({"week": wk, "total": n, "acceptance_rate": rate})
    return out


def list_verdicts(connection_id: Optional[str] = None, limit: int = 50, *,
                  include_withdrawn: bool = False) -> list[dict]:
    """Most-recent verdicts for the current org (optionally one connection). A withdrawn verdict is left out — it
    weighs on nothing — unless ``include_withdrawn`` (its history)."""
    org = current_org_id()
    limit = max(1, min(int(limit), 500))
    where, args = ["org_id=?"], [org]
    if connection_id:
        where.append("connection_id=?")
        args.append(connection_id)
    if not include_withdrawn:
        where.append(_LIVE)
    c = _conn()
    try:
        rows = c.execute(f"SELECT * FROM finding_verdicts WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
                         (*args, limit)).fetchall()
    finally:
        c.close()
    return [dict(r) for r in rows]


def verdicts_of(person: str, *, include_withdrawn: bool = True, limit: int = 200) -> list[dict]:
    """Every verdict ``person`` gave in this organisation, newest first — what Memory ▸ Yours lists. Withdrawn ones
    too by default: the page shows a person their own history. An unnamed verdict (from before verdicts named a
    person) is nobody's."""
    who = (person or "").strip()
    if not who:
        return []
    who = who if who.startswith("user:") else f"user:{who}"
    c = _conn()
    try:
        rows = c.execute(
            "SELECT * FROM finding_verdicts WHERE org_id=? AND lower(judged_by)=lower(?)"
            + ("" if include_withdrawn else f" AND {_LIVE}") + " ORDER BY id DESC LIMIT ?",
            (current_org_id(), who, max(1, min(int(limit), 1000)))).fetchall()
    finally:
        c.close()
    return [dict(r) for r in rows]


class VerdictNotTheirs(LookupError):
    """The verdict named is not one ``person`` gave (someone else's, unnamed, or none), or is already withdrawn."""


def withdraw_verdict(verdict_id: int, *, by: str, why: str = "") -> dict:
    """A person takes back a verdict they gave (2026-12-09). SUPERSEDED, not deleted: the row keeps what was said and
    says when and why it stopped counting; from here on no reader of this store sees it (`_LIVE`) — it is no longer a
    correction a prompt is given, no longer a tombstone over the answer's SQL, no longer a 👍 that makes its SQL an
    example. The reading the ledger crystallised from it is superseded with it, when it is still this verdict's.

    Only its own person may: anyone else's verdict does not exist to them (:class:`VerdictNotTheirs`).

    What it does not undo, said here because the page says it too: a Wrong withdrew the answer's claims from the
    Record, and a Right approved them — those are the Record's own decisions and stay as they are."""
    who = _person(by)
    c = _conn()
    try:
        row = c.execute("SELECT * FROM finding_verdicts WHERE id=? AND org_id=?",
                        (int(verdict_id), current_org_id())).fetchone()
        if row is None or (row["judged_by"] or "").lower() != who.lower() or row["withdrawn_at"]:
            raise VerdictNotTheirs(str(verdict_id))
        now = _now()
        c.execute("UPDATE finding_verdicts SET withdrawn_at=?, withdrawn_by=?, withdrawn_why=? WHERE id=?",
                  (now, who, (why or "").strip()[:500], int(verdict_id)))
        c.commit()
        out = {**dict(row), "withdrawn_at": now, "withdrawn_by": who, "withdrawn_why": (why or "").strip()[:500]}
    finally:
        c.close()
    _OVERRULED.clear()
    _ACCEPTED.clear()
    if out["verdict"] in ("reject", "correct") and (out.get("headline") or "").strip():
        try:
            from pramanyx.semantic.ambiguity_ledger import supersede_verdict_reading
            out["reading_superseded"] = supersede_verdict_reading(
                out.get("connection_id") or "", out["headline"], note=out.get("note") or "", org_id=out["org_id"],
                why=f"its correction (verdict {verdict_id}) was withdrawn by its person")
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the reading a withdrawn correction left in the ledger could not be superseded; "
                          "the correction itself is withdrawn", counter="verdicts.withdraw_ledger")
    return out


#: The same short-lived read `overruled` keeps, for the answers a person said were right.
_ACCEPTED: dict[tuple[str, str], tuple[float, dict[str, dict]]] = {}


def accepted(connection_id: str = "") -> dict[str, dict]:
    """The answers whose LATEST standing verdict is ``accept`` — ``{investigation_id: verdict row}`` — in this
    organisation (and on ``connection_id`` when given). What makes a remembered query an example a writer is shown
    (`tools/prior_analyses`): a person said that answer was right, and has not taken it back or been overruled."""
    import time
    key = (current_org_id() or "", connection_id or "")
    hit = _ACCEPTED.get(key)
    if hit and time.monotonic() - hit[0] < _OVERRULED_TTL_S:
        return dict(hit[1])
    where, params = "org_id=?", [current_org_id()]
    if connection_id:
        where += " AND connection_id=?"
        params.append(connection_id)
    c = _conn()
    try:
        rows = c.execute(
            f"SELECT * FROM finding_verdicts WHERE id IN ("
            f"SELECT MAX(id) FROM finding_verdicts WHERE {where} AND {_LIVE} AND investigation_id != '' "
            f"GROUP BY investigation_id) AND verdict='accept'", params).fetchall()
    finally:
        c.close()
    out = {r["investigation_id"]: dict(r) for r in rows}
    _ACCEPTED[key] = (time.monotonic(), out)
    return dict(out)


def accepted_by(person: str, connection_id: str, limit: int = 200) -> list[dict]:
    """The answers ``person`` said were right on ``connection_id``, newest first (punch list 86: a person's standing is
    read from their own verdicts). ``person`` as a verdict names its person, ``user:<id>``; an unnamed verdict (from
    before verdicts named a person) is nobody's."""
    who = (person or "").strip()
    if not who:
        return []
    who = who if who.startswith("user:") else f"user:{who}"
    c = _conn()
    try:
        rows = c.execute(
            f"SELECT investigation_id, created_at FROM finding_verdicts WHERE org_id=? AND connection_id=? "
            f"AND verdict='accept' AND {_LIVE} AND lower(judged_by)=lower(?) ORDER BY id DESC LIMIT ?",
            (current_org_id(), connection_id, who, max(1, min(int(limit), 1000))),
        ).fetchall()
    finally:
        c.close()
    return [dict(r) for r in rows]


def list_for_export(kinds: tuple[str, ...] = ("accept",), *, require_sql: bool = True,
                    limit: int = 100000) -> list[dict]:
    """Verdicts as TRAINING material, oldest first — MI-3's read path.

    Oldest-first, unlike every other reader here, and the direction is load-bearing: a
    corpus must be stable as it grows, so a new verdict APPENDS rather than shifting every
    example's position. A newest-first export would produce a different content hash on
    every run and make the determinism receipt meaningless.

    ``require_sql`` keeps rows that carry the structural payload. Measured on the live
    store 2026-09-03: of 5 verdicts, 0 carried `sql_source` and 0 carried `corrected_sql`,
    so this filter is currently the difference between an empty corpus and a corpus of
    prose with nothing to learn from. That is a grading-funnel fact, not a schema one.
    """
    org = current_org_id()
    placeholders = ",".join("?" for _ in kinds)
    q = (f"SELECT * FROM finding_verdicts WHERE org_id=? AND {_LIVE} AND verdict IN ({placeholders})")
    if require_sql:
        q += " AND sql_source != ''"
    q += " ORDER BY id ASC LIMIT ?"
    c = _conn()
    try:
        return [dict(r) for r in c.execute(q, (org, *kinds, max(1, int(limit)))).fetchall()]
    finally:
        c.close()


def judged_turn(investigation_id: str) -> dict:
    """What the history store knows about the turn a verdict judged — its question first of all; ``{}`` when it has
    nothing. The public reading of `_turn_record`, for a reader outside this store (`feedback.priors`)."""
    return _turn_record(investigation_id)


def _turn_record(investigation_id: str) -> dict:
    """What the history store knows about the judged turn — agent, connection, headline,
    SQL, question. ``{}`` when it has nothing; never raises (a verdict must land even when
    the turn is gone)."""
    try:
        from pramanyx.db.history import get_investigation
        inv = get_investigation(investigation_id) or {}
    except Exception:
        return {}
    if not inv:
        return {}
    report = inv.get("report") if isinstance(inv.get("report"), dict) else {}
    return {
        "agent_id": inv.get("agent_id") or "",
        "connection_id": inv.get("connection_id") or "",
        "headline": inv.get("headline") or (report or {}).get("headline") or "",
        "sql": (report or {}).get("sql") or "",
        "question": inv.get("question") or "",
    }


def list_corrections(connection_id: Optional[str] = None, limit: int = 20,
                     agent_id: Optional[str] = None) -> list[dict]:
    """Recent verdicts that carry a *lesson* — ``reject`` (the finding was wrong) or
    ``correct`` (right direction, a detail was off). These are what the planner reads
    back as priors (P1 close-the-loop): an accepted finding teaches nothing new, but a
    rejected/corrected one names a mistake not to repeat. Org-scoped, most-recent-first.
    ``agent_id`` (AO-7a) narrows to the lessons ONE agent earned."""
    org = current_org_id()
    limit = max(1, min(int(limit), 200))
    where = ["org_id=?", "verdict IN ('reject','correct')", _LIVE]
    args: list = [org]
    if connection_id:
        where.append("connection_id=?")
        args.append(connection_id)
    if agent_id:
        where.append("agent_id=?")
        args.append(agent_id)
    args.append(limit)
    c = _conn()
    try:
        rows = c.execute(
            f"SELECT * FROM finding_verdicts WHERE {' AND '.join(where)} "
            "ORDER BY id DESC LIMIT ?", args).fetchall()
    finally:
        c.close()
    return [dict(r) for r in rows]


def count_verdicts_for_agent(agent_id: str) -> int:
    """How many verdicts name this agent — the counter AO-7d re-evaluates on."""
    org = current_org_id()
    c = _conn()
    try:
        row = c.execute(f"SELECT COUNT(*) FROM finding_verdicts WHERE org_id=? AND agent_id=? AND {_LIVE}",
                        (org, agent_id)).fetchone()
    finally:
        c.close()
    return int(row[0]) if row else 0

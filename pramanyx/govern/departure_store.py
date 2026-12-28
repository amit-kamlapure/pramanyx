"""HB-2 — the departures ledger: every gate decision, departed or held, with its reasons.

A held departure is not an error to grep for — it is a governed record a person reviews:
the probation queue reads it, the declarer's verdict lands on it, an owner answers the
question it asks, and `platform_audit`'s family of sinks gains a sibling. Registered
hermetically in the SAME commit as this file (`PRAMANYX_DEPARTURES_DB` in `tests/conftest.py`
and `scripts/dump_openapi.py`) — a store is not hermetic until its env name is in the
allowlist.

The remainder of the wave grew the row (the receipt, the guard outcomes, the question, the
repeat fingerprint) additively: a ledger written before it opens with the new columns
added in place, and every row it already held keeps meaning what it meant.
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Optional

from pramanyx.db.backend import connect_store
from pramanyx.db.migrations import add_column_if_missing
from pramanyx.db.sqlite_util import resolve_db_path
from pramanyx.util.time import now_iso_z

_DEFAULT_PATH = Path(__file__).parent.parent.parent / "data" / "departures.db"


def _db_path() -> Path:
    return resolve_db_path("PRAMANYX_DEPARTURES_DB", _DEFAULT_PATH)


_LOCK = threading.RLock()

#: Columns the wave's remainder added, each with its default — created with the table on a
#: fresh ledger, added in place on one written before them.
_ADDED_COLUMNS: tuple[tuple[str, str], ...] = (
    ("source_kind", "TEXT NOT NULL DEFAULT ''"),   # automation | monitor | briefing | alert_rule | finding | analysis
    ("source_id", "TEXT NOT NULL DEFAULT ''"),
    ("origin", "TEXT NOT NULL DEFAULT ''"),        # unattended | person
    ("about", "TEXT NOT NULL DEFAULT ''"),         # the securable the message is about
    ("guards", "TEXT NOT NULL DEFAULT '{}'"),      # guard -> outcome word
    ("receipt", "TEXT NOT NULL DEFAULT '{}'"),     # law 8 — what travelled with the message
    ("fingerprint", "TEXT NOT NULL DEFAULT ''"),   # law 7 — the message without its numbers
    ("numerals", "TEXT NOT NULL DEFAULT '[]'"),    # law 7 — the numbers it stated, in order
    ("as_of", "TEXT NOT NULL DEFAULT ''"),
    ("question", "TEXT NOT NULL DEFAULT '{}'"),    # law 6 — what the owner is asked
    ("answer", "TEXT NOT NULL DEFAULT ''"),
    ("answered_by", "TEXT NOT NULL DEFAULT ''"),
    ("answered_at", "TEXT NOT NULL DEFAULT ''"),
    # 2026-11-06 — what became of a departed message once it was sent: '' (not reported — a row
    # from before, a send that never reported back, a replay) · delivered · uncertain ·
    # not_delivered. `state` is the gate's verdict, taken BEFORE the send; this is the send's.
    ("delivery", "TEXT NOT NULL DEFAULT ''"),
)

#: The departures a person may have heard: departed, and not known to have failed to arrive. Law 7,
#: the attention budget and a mission's charge each count only these — a message nobody received
#: cannot have been heard before, interrupted nobody, and charged nothing. Before 2026-11-06 they
#: counted every departed row, so a send the receiver refused held its own retry as "the same
#: message already departed", and the same words to that place for seven days after.
HEARD = "state = 'departed' AND delivery != 'not_delivered'"

# Apply before ordering, counting or mutating. No organization supplied by a
# request body, target, receipt ID or automation ID can change the caller's scope.
_ORG = "(org_id = ? OR (org_id = '' AND ?))"


def _scope(org_id: Optional[str] = None) -> tuple[Optional[str], bool]:
    """Bindings for _ORG. Only the local operator inherits unassigned history."""
    from pramanyx.org.context import DEFAULT_ORG_ID, current_org_id
    from pramanyx.security.authz import require_identity_enabled

    org = current_org_id() if org_id is None else org_id
    local = not require_identity_enabled() and org in ("", DEFAULT_ORG_ID)
    # NULL matches no row for a signed caller explicitly supplying a blank org.
    return (DEFAULT_ORG_ID if local else org or None), local


_DDL = """
CREATE TABLE IF NOT EXISTS departures (
    id               TEXT PRIMARY KEY,
    ts               TEXT NOT NULL DEFAULT '',
    org_id           TEXT NOT NULL DEFAULT '',
    kind             TEXT NOT NULL DEFAULT '',
    state            TEXT NOT NULL DEFAULT '',   -- departed | held | held_probation | held_owner
    conn_id          TEXT NOT NULL DEFAULT '',
    automation_id    TEXT NOT NULL DEFAULT '',
    automation_name  TEXT NOT NULL DEFAULT '',
    actor            TEXT NOT NULL DEFAULT '',
    target           TEXT NOT NULL DEFAULT '',
    addressed_to     TEXT NOT NULL DEFAULT '',   -- the declarer (probation) or the owner (a question)
    reasons          TEXT NOT NULL DEFAULT '[]',
    checks           TEXT NOT NULL DEFAULT '{}',
    text_preview     TEXT NOT NULL DEFAULT '',
    investigation_id TEXT NOT NULL DEFAULT '',
    verdict          TEXT NOT NULL DEFAULT '',   -- '' | accept | correct | reject
    verdict_note     TEXT NOT NULL DEFAULT '',
    verdict_at       TEXT NOT NULL DEFAULT '',
""" + ",\n".join(f"    {name} {coldef}" for name, coldef in _ADDED_COLUMNS) + """
);
CREATE INDEX IF NOT EXISTS idx_dep_state ON departures (state);
CREATE INDEX IF NOT EXISTS idx_dep_auto  ON departures (automation_id);
CREATE INDEX IF NOT EXISTS idx_dep_ts    ON departures (ts DESC);
"""

# The shared receipt readers select every departure column. Keep private identities
# off that row, even for older readers. conn_id lets the connection purge sweep both.
_DDL_AFTER_COLUMNS = """
CREATE INDEX IF NOT EXISTS idx_dep_repeat    ON departures (target, fingerprint);
CREATE INDEX IF NOT EXISTS idx_dep_addressed ON departures (addressed_to);
CREATE TABLE IF NOT EXISTS dashboard_authorizations (
    departure_id      TEXT PRIMARY KEY REFERENCES departures(id) ON DELETE CASCADE,
    conn_id           TEXT NOT NULL,
    workspace         TEXT NOT NULL,
    publication_owner TEXT NOT NULL,
    published_version INTEGER NOT NULL,
    submitter         TEXT,
    runner            TEXT,
    calculated_at     TEXT NOT NULL,
    checked_at        TEXT,
    authorized_at     TEXT
);
CREATE TABLE IF NOT EXISTS alert_summary_deliveries (
    departure_id  TEXT PRIMARY KEY REFERENCES departures(id) ON DELETE CASCADE,
    conn_id       TEXT NOT NULL,
    action_log_id TEXT NOT NULL UNIQUE,
    workspace     TEXT NOT NULL,
    scheduled_by  TEXT NOT NULL
);
"""

#: Ledger files already brought up to the current columns in this process.
_READY: set[str] = set()


def _connect() -> sqlite3.Connection:
    path = _db_path()
    key = str(path)
    # A file that is not there yet (or was removed since) always gets its schema, whatever
    # this process remembers about the path.
    if not Path(path).exists():
        _READY.discard(key)
    conn = connect_store(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if key not in _READY:
        conn.executescript(_DDL)
        for name, coldef in _ADDED_COLUMNS:
            add_column_if_missing(conn, "departures", name, coldef)
        conn.executescript(_DDL_AFTER_COLUMNS)
        conn.commit()
        _READY.add(key)
    return conn


def retain_dashboard_authorization(*, subscription_id: str, conn_id: str, dashboard_id: str,
                                   access: dict) -> None:
    """Keep the original access check once, only while its matching departure exists.

    A held calculation establishes attribution, never permission to send. The parent
    departure already records the transport outcome. No content or decision text here.
    """
    from pramanyx.org.context import current_org_id

    try:
        calc = access.get("calculation") or {}
        org = current_org_id()
        if (not subscription_id or not access.get("departure_id") or not access.get("calculated_at")
                or calc.get("org") != org or calc.get("source") != conn_id
                or not calc.get("publication_owner") or not calc.get("published_version")):
            return
        checked = access.get("checked_at") or None
        authorized = checked if access.get("send") == calc else None
        with _LOCK:
            conn = _connect()
            try:
                conn.execute(
                    """INSERT OR IGNORE INTO dashboard_authorizations
                       (departure_id, conn_id, workspace, publication_owner, published_version,
                        submitter, runner, calculated_at, checked_at, authorized_at)
                       SELECT id, conn_id, ?, ?, ?, ?, ?, ?, ?, CASE WHEN state = 'departed' THEN ? END
                       FROM departures WHERE id = ? AND org_id = ? AND conn_id = ?
                       AND kind = 'briefing' AND source_kind = 'dashboard' AND source_id = ? AND actor = ?""",
                    (calc.get("workspace", ""), calc["publication_owner"], calc["published_version"],
                     calc.get("submitter"), calc.get("runner"), access["calculated_at"], checked, authorized,
                     access["departure_id"], org, conn_id, dashboard_id, f"briefing:{subscription_id}"))
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "The dashboard authorization could not be retained",
                 counter="departures.dashboard_authorization_unrecorded")


def retain_alert_summary_creator(*, departure_id: str, action_log_id: str, subscription_id: str,
                                 conn_id: str, trigger_id: str, workspace: str, scheduled_by: str) -> None:
    """Link a confirmed alert send to its creator without adding identities to shared receipts."""
    from pramanyx.org.context import current_org_id

    if not (departure_id and action_log_id and subscription_id and scheduled_by.strip()):
        return
    try:
        with _LOCK:
            conn = _connect()
            try:
                conn.execute(
                    """INSERT OR IGNORE INTO alert_summary_deliveries
                       (departure_id, conn_id, action_log_id, workspace, scheduled_by)
                       SELECT id, conn_id, ?, ?, ? FROM departures
                       WHERE id = ? AND org_id = ? AND conn_id = ? AND target = ?
                       AND kind = 'briefing' AND source_kind = 'briefing' AND source_id = ? AND actor = ?
                       AND state = 'departed' AND delivery = 'delivered'""",
                    (action_log_id, workspace, scheduled_by, departure_id, current_org_id(), conn_id,
                     trigger_id, subscription_id, f"briefing:{subscription_id}"))
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "The alert summary creator could not be retained",
                 counter="departures.alert_summary_creator_unrecorded")


def record_delivery(departure_id: str, outcome: str) -> None:
    """What became of a departed message once it was sent (`notifications/sent_once`'s words:
    delivered · uncertain · not_delivered). Best-effort: a row the send could not mark stays
    unreported, which every count reads as heard — the reading before this column existed."""
    if not departure_id or not outcome:
        return
    try:
        with _LOCK:
            conn = _connect()
            try:
                conn.execute(f"UPDATE departures SET delivery = ? WHERE id = ? AND {_ORG} AND state = 'departed'",
                             (outcome, departure_id, *_scope()))
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:  # noqa: BLE001 — the send already happened; its record is the loser
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "departures: a send's outcome could not be written — the row reads as heard",
                 counter="departures.delivery_unrecorded")


def record_departure(**fields) -> str:
    """Insert one gate decision; returns its id."""
    row = {"ts": now_iso_z(), "verdict": "", "verdict_note": "", "verdict_at": "", **fields}
    cols = ", ".join(row)
    binds = ", ".join(f":{c}" for c in row)
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(f"INSERT INTO departures ({cols}) VALUES ({binds})", row)
            conn.commit()
        finally:
            conn.close()
    return str(row["id"])


def list_departures(state: Optional[str] = None, automation_id: Optional[str] = None,
                    limit: int = 50, *, states: Optional[list[str]] = None,
                    addressed_to: Optional[str] = None, kind: Optional[str] = None,
                    awaiting: bool = False) -> list[dict]:
    """The ledger, newest first. ``awaiting`` narrows to rows a person still owes something:
    an unmarked probation departure or an unanswered owner question."""
    clauses, params = [_ORG], list(_scope())
    wanted = [s for s in ([state] if state else []) + list(states or []) if s]
    if wanted:
        clauses.append(f"state IN ({', '.join('?' for _ in wanted)})")
        params.extend(wanted)
    if automation_id:
        clauses.append("automation_id = ?"); params.append(automation_id)
    if addressed_to:
        clauses.append("addressed_to = ?"); params.append(addressed_to)
    if kind:
        clauses.append("kind = ?"); params.append(kind)
    if awaiting:
        clauses.append("((state = 'held_probation' AND verdict = '') "
                       "OR (question != '{}' AND answer = ''))")
    where = "WHERE " + " AND ".join(clauses)
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM departures {where} ORDER BY ts DESC LIMIT ?",
                [*params, max(1, min(int(limit), 500))]).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def count_departed_to(addressee: str, *, since: str) -> int:
    """Phase 2 of the 2027 study — the attention budget's count: unattended departures that
    DEPARTED to this addressee (its target, or the person it was addressed to) since ``since``."""
    if not addressee:
        return 0
    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM departures WHERE {_ORG} AND {HEARD} AND origin = 'unattended' "
                "AND ts >= ? AND (target = ? OR addressed_to = ?)", (*_scope(), since, addressee, addressee)).fetchone()
            return int(row["n"] if row else 0)
        finally:
            conn.close()


def unassigned_use_exhausts_limit(addressee: str, *, since: str, slots: int) -> bool:
    """Upgrade fence only. Unattributed charges can block a newly available
    default but never contribute to a signed reader's reported usage."""
    from pramanyx.org.context import current_org_id

    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                f"""SELECT CASE WHEN COUNT(*) >= ? AND MAX(CASE WHEN org_id = '' THEN 1 ELSE 0 END) = 1
                           THEN 1 ELSE 0 END AS blocked
                    FROM departures WHERE org_id IN (?, '') AND {HEARD} AND origin = 'unattended'
                    AND ts >= ? AND (target = ? OR addressed_to = ?)""",
                (slots, current_org_id(), since, addressee, addressee)).fetchone()
            return bool(row["blocked"])
        finally:
            conn.close()


def _bearing_rows(mission_id: str, *, state: str, since: str, limit: int) -> list[dict]:
    """Rows whose checks name this mission (``checks["mission"]``, the ids joined by " · ").
    ``departed`` means `HEARD`: a send that did not arrive bore on nothing."""
    if not mission_id:
        return []
    import json
    which, args = (HEARD, ()) if state == "departed" else ("state = ?", (state,))
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM departures WHERE {_ORG} AND {which} AND origin = 'unattended' "
                "AND ts >= ? AND checks LIKE ? ORDER BY ts DESC LIMIT ?",
                (*_scope(), *args, since or "", f"%{mission_id}%", max(1, min(int(limit), 2000)))).fetchall()
        finally:
            conn.close()
    out = []
    for r in rows:
        try:
            checks = json.loads(r["checks"] or "{}") or {}
        except ValueError:
            checks = {}
        if mission_id in [x.strip() for x in str(checks.get("mission") or "").split(" · ")]:
            out.append(dict(r))
    return out


def count_departed_bearing(mission_id: str, *, since: str) -> int:
    """Phase 5 of the 2027 study — a mission's charge: unattended departures that DEPARTED since
    ``since`` bearing on it (the gate wrote the mission on the row)."""
    return len(_bearing_rows(mission_id, state="departed", since=since, limit=2000))


def held_bearing(mission_id: str, *, since: str = "", limit: int = 100) -> list[dict]:
    """The departures the budget held that bore on this mission, newest first."""
    return _bearing_rows(mission_id, state="held_budget", since=since, limit=limit)


def held_by_budget(*, addressee: Optional[str] = None, since: str = "", limit: int = 100) -> list[dict]:
    """The departures the attention budget held since ``since``, newest first."""
    clauses, params = [_ORG, "state = 'held_budget'"], list(_scope())
    if since:
        clauses.append("ts >= ?"); params.append(since)
    if addressee:
        clauses.append("(target = ? OR addressed_to = ?)"); params.extend([addressee, addressee])
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM departures WHERE {' AND '.join(clauses)} ORDER BY ts DESC LIMIT ?",
                [*params, max(1, min(int(limit), 500))]).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def departures_for(*, investigation_id: str = "", limit: int = 50) -> list[dict]:
    """Phase 1 of the 2027 study — "who else was told": every gate decision on a message that
    cited this analysis, newest first (departed and held alike; the state says which)."""
    if not investigation_id:
        return []
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM departures WHERE {_ORG} AND investigation_id = ? ORDER BY ts DESC LIMIT ?",
                (*_scope(), investigation_id, max(1, min(int(limit), 500)))).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def get_departure(departure_id: str) -> Optional[dict]:
    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute(f"SELECT * FROM departures WHERE id = ? AND {_ORG}",
                               (departure_id, *_scope())).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


#: Ledger columns stored as JSON text, and what each decodes to when it cannot.
JSON_COLUMNS: dict[str, type] = {"reasons": list, "checks": dict, "guards": dict,
                                 "receipt": dict, "question": dict, "numerals": list}


def decode_row(row: dict) -> dict:
    """One ledger row with its JSON columns decoded — the shape every reader (the doors,
    Spotlight's `explain`) works on, so none re-decodes what the gate recorded. A column
    that will not parse decodes to its empty shape, never to the raw text."""
    import json
    out = dict(row)
    for column, empty in JSON_COLUMNS.items():
        raw = out.get(column)
        if isinstance(raw, str):
            try:
                decoded = json.loads(raw) if raw else empty()
            except ValueError:
                decoded = empty()
            out[column] = decoded if isinstance(decoded, empty) else empty()
    return out


def summary_counts(since: str = "", *, org_id: Optional[str] = None) -> dict:
    """One organization's state totals since an ISO time and all its outstanding work."""
    scope = _scope(org_id)
    with _LOCK:
        conn = _connect()
        try:
            period = " AND ts >= ?" if since else ""
            by_state = {r["state"]: r["n"] for r in conn.execute(
                f"SELECT state, COUNT(*) AS n FROM departures WHERE {_ORG}{period} GROUP BY state",
                (*scope, since) if since else scope).fetchall()}
            owed = ("(state = 'held_probation' AND verdict = '') OR (question != '{}' AND answer = '')")
            awaiting = conn.execute(
                f"SELECT COUNT(*) AS n FROM departures WHERE {_ORG} AND ({owed})", scope).fetchone()["n"]
        finally:
            conn.close()
    return {"by_state": by_state, "total": sum(by_state.values()), "awaiting": awaiting}


def last_departed(*, source: str, target: str, fingerprint: str, since: str,
                  org_id: Optional[str] = None) -> Optional[dict]:
    """Law 7's lookup: the organization's latest row that actually DEPARTED from this source to this
    target saying the same thing (same fingerprint) since ``since``. A held row never
    counts, nor one whose send did not arrive (`HEARD`) — a message nobody received cannot
    have been heard before."""
    with _LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                f"SELECT * FROM departures WHERE {HEARD} AND {_ORG} "
                "AND target = ? AND fingerprint = ? AND ts >= ? AND (automation_id = ? OR source_id = ?) "
                "ORDER BY ts DESC LIMIT 1",
                (*_scope(org_id), target, fingerprint, since, source, source)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def mark_departure(departure_id: str, verdict: str, note: str = "") -> Optional[dict]:
    """The declarer's mark on one departure — accept / correct / reject. Returns the
    updated row, or None when the id is unknown. Re-marking overwrites (the latest
    reading of a departure is the one that counts, same as the feedback plane)."""
    with _LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "UPDATE departures SET verdict = ?, verdict_note = ?, verdict_at = ? "
                f"WHERE id = ? AND {_ORG}", (verdict, note, now_iso_z(), departure_id, *_scope()))
            conn.commit()
            if cur.rowcount == 0:
                return None
        finally:
            conn.close()
    return get_departure(departure_id)


def record_answer(departure_id: str, answer: str, answered_by: str = "") -> Optional[dict]:
    """The owner's answer to the question a held departure asked (law 6)."""
    with _LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "UPDATE departures SET answer = ?, answered_by = ?, answered_at = ? "
                f"WHERE id = ? AND {_ORG}", (answer, answered_by, now_iso_z(), departure_id, *_scope()))
            conn.commit()
            if cur.rowcount == 0:
                return None
        finally:
            conn.close()
    return get_departure(departure_id)


def precision_for(automation_id: str) -> dict:
    """Measured departure precision for one automation: marked verdicts over its rows.
    `correct` counts toward precision (a finding worth correcting reached a person
    worth reaching); `reject` is the wasted push.

    HB-3's falsifier rides the denominator: a probation push left unmarked past
    ``PROBATION_WINDOW_DAYS`` is an **unlanded** push and counts against precision —
    an automation whose queue nobody reads cannot graduate by silence. A fresh
    unmarked push (still inside the window) counts nothing yet."""
    from datetime import datetime, timedelta, timezone

    from pramanyx.govern.departure import PROBATION_WINDOW_DAYS
    cutoff = (datetime.now(timezone.utc) - timedelta(days=PROBATION_WINDOW_DAYS)
              ).strftime("%Y-%m-%dT%H:%M:%SZ")
    scope = _scope()
    with _LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT verdict, COUNT(*) AS n FROM departures "
                f"WHERE {_ORG} AND automation_id = ? AND verdict != '' GROUP BY verdict",
                (*scope, automation_id)).fetchall()
            unlanded = conn.execute(
                f"SELECT COUNT(*) AS n FROM departures WHERE {_ORG} AND automation_id = ? "
                "AND state = 'held_probation' AND verdict = '' AND ts < ?",
                (*scope, automation_id, cutoff)).fetchone()["n"]
        finally:
            conn.close()
    counts = {r["verdict"]: r["n"] for r in rows}
    marked = sum(counts.values())
    useful = counts.get("accept", 0) + counts.get("correct", 0)
    denominator = marked + unlanded
    return {"automation_id": automation_id, "marked": marked, "counts": counts,
            "unlanded": unlanded,
            "precision": (useful / denominator) if denominator else None}


def hold_before_transport(departure_id: str, reason: str) -> None:
    """Amend the original receipt if authorization is withdrawn after judging the content."""
    import json

    with _LOCK:
        conn = _connect()
        try:
            scope = _scope()
            row = conn.execute(f"SELECT * FROM departures WHERE {_ORG} AND id = ? AND state = 'departed' AND delivery = ''",
                               (*scope, departure_id)).fetchone()
            if not row:
                return
            data = decode_row(dict(row))
            data["guards"]["authority"] = "held"
            data["checks"]["authority"] = reason
            data["receipt"]["guards"] = data["guards"]
            data["receipt"]["line"] = reason
            conn.execute(f"""UPDATE departures SET state='held', delivery='not_delivered',
                          reasons=?, checks=?, guards=?, receipt=?, text_preview='', numerals='[]'
                          WHERE id=? AND {_ORG} AND state='departed' AND delivery=''""",
                         (json.dumps([reason]), json.dumps(data["checks"]), json.dumps(data["guards"]),
                          json.dumps(data["receipt"]), departure_id, *scope))
            conn.commit()
        finally:
            conn.close()

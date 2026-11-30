"""The one-off fold of `evidence_ledger.db` into the Record (2026-11-30).

Until 2026-11-30 a deep analysis's findings were staged in `evidence_ledger.db` (table ``evidence_claims``) and booked
into the Record when the report's receipt was written; a person's review UPDATEd the staging row. The store is retired:
findings are booked straight into the Record (`record/writers.book_deep_findings`) and reviewed there as new versions
(`record/deep_findings`). This carries over what only the staging rows held, ONCE, at the first start of the API after
the change (`api._fold_evidence_into_record`), gated by a marker in the ledger's ``meta`` (:data:`MARKER`).

For each row — an analysis's own notes (its spec, a skipped phase) skipped, as the store's reads always skipped them:

- the connection is the investigation's, from history; a row whose investigation is gone has no connection to be
  booked under and is counted, not guessed;
- a finding the receipt already booked (`writers.finding_key` over the row's id) gains only the row's review, as a
  quiet new version (``extra.legacy_feedback`` / ``legacy_feedback_note``), and only once;
- a row never booked (its receipt failed, or it was partial) is booked now: ``measured`` ONLY when the investigation's
  deep report receipt exists, which is then its run warrant; otherwise a ``hypothesis`` at tier ``said``. A legacy
  ``validated`` is never turned into a confirmation — no person was recorded on it — and the old confidence is dropped.

The file is opened read-only and left on disk as it was (`db/state_classes.py` names it left behind). Idempotent: run
twice, the second run books and restates nothing. The marker is written only when every row was read without a
failure, so a fold interrupted or failing on a row runs again at the next start.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

#: The ledger ``meta`` key that says the fold ran to the end; its value is what it did, as JSON.
MARKER = "folded:evidence_ledger"
#: The retired store's file, where it always was (honouring its ``PRAMANYX_EVIDENCE_DB`` override).
_DEFAULT = Path(__file__).parent.parent.parent / "data" / "evidence_ledger.db"
_COLUMNS = ("id", "investigation_id", "hypothesis_id", "claim_text", "sql_source", "metric_used", "data_freshness",
            "created_at", "owner_feedback", "feedback_note")
_REVIEWS = ("validated", "disputed", "needs_context")


def source_path() -> Path:
    from pramanyx.db.sqlite_util import resolve_db_path
    return resolve_db_path("PRAMANYX_EVIDENCE_DB", _DEFAULT)


def _ledger():
    from pramanyx.kernel.ledger import Ledger
    return Ledger.default()


def _a_run_note(row: dict) -> bool:
    text = str(row.get("claim_text") or "")
    return not (row.get("sql_source") or "") and (
        text.startswith("Investigation Specification:") or text.startswith("Skipped:"))


def read_rows(path: Path) -> Optional[list[dict]]:
    """Every row of the retired store, oldest first; ``[]`` when there is no store, ``None`` when it could not be
    read (the fold then runs again at the next start). Read-only: a SQLite file is opened with ``mode=ro``."""
    from pramanyx.db.backend import connect_store, is_postgres
    sql = f"SELECT {', '.join(_COLUMNS)} FROM evidence_claims ORDER BY created_at, id"
    if is_postgres():
        try:
            conn = connect_store(path, row_factory=True)
            return [dict(r) for r in conn.execute(sql).fetchall()]
        except Exception as exc:  # noqa: BLE001
            if "does not exist" in str(exc):
                return []
            logger.warning("the evidence store could not be read for its fold into the Record: %s", exc)
            return None
    if not path.exists():
        return []
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.row_factory = sqlite3.Row
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence_claims'").fetchone():
                return []
            return [dict(r) for r in conn.execute(sql).fetchall()]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        logger.warning("the evidence store could not be read for its fold into the Record: %s", exc)
        return None


def _deep_receipt(connection_id: str, investigation_id: str) -> Optional[dict]:
    """The investigation's deep report receipt, the run warrant a measured finding names — or None."""
    from pramanyx.kernel.ledger import DEEP_REPORT_KIND
    art = _ledger().artifact_latest(f"ada:{connection_id}:{investigation_id}")
    return art if art and art.get("kind") == DEEP_REPORT_KIND else None


def _review_extra(row: dict) -> dict:
    review = str(row.get("owner_feedback") or "")
    if review not in _REVIEWS:
        return {}
    return {"legacy_feedback": review, "legacy_feedback_note": str(row.get("feedback_note") or ""),
            "legacy_feedback_from": "evidence_ledger.db"}


def fold(*, source: Optional[Path] = None) -> dict:
    """Fold the retired store's rows into the Record. Returns what it did, counted; ``read_failed`` when the store
    could not be read."""
    from pramanyx.db.history import get_investigation
    from pramanyx.evidence.models import EvidenceClaim
    from pramanyx.kernel.errors import tolerate
    from pramanyx.record import claims as _claims
    from pramanyx.record.writers import deep_finding_claim, finding_key

    counts = {"rows": 0, "run_notes": 0, "no_connection": 0, "review_added": 0, "already": 0,
              "booked_measured": 0, "booked_hypothesis": 0, "failed": 0}
    rows = read_rows(source or source_path())
    if rows is None:
        return {**counts, "read_failed": 1}
    connections: dict[str, str] = {}
    receipts: dict[tuple[str, str], Optional[dict]] = {}
    for row in rows:
        counts["rows"] += 1
        if _a_run_note(row):
            counts["run_notes"] += 1
            continue
        inv = str(row.get("investigation_id") or "")
        try:
            if inv not in connections:
                connections[inv] = str((get_investigation(inv) or {}).get("connection_id") or "") if inv else ""
            conn = connections[inv]
            if not conn:
                counts["no_connection"] += 1
                continue
            key = finding_key(conn, inv, str(row["id"]))
            held = _claims.latest(key)
            review = _review_extra(row)
            if held is not None:
                if not review or held.extra.get("legacy_feedback"):
                    counts["already"] += 1
                    continue
                new = held.model_copy(deep=True)
                new.confidence = None
                new.extra = {**held.extra, **review,
                             **({"sql": row["sql_source"]} if row.get("sql_source") and not held.extra.get("sql") else {}),
                             **({"found_at": row["created_at"]} if row.get("created_at") and not held.extra.get("found_at") else {})}
                _claims.book(new, key=key, conn_id=conn, quiet=True)
                counts["review_added"] += 1
                continue
            if (conn, inv) not in receipts:
                receipts[(conn, inv)] = _deep_receipt(conn, inv)
            receipt = receipts[(conn, inv)]
            payload = (receipt or {}).get("payload") if isinstance((receipt or {}).get("payload"), dict) else {}
            ev = EvidenceClaim.model_validate({k: row[k] for k in _COLUMNS
                                               if k not in ("owner_feedback", "feedback_note") and row.get(k) is not None})
            claim = deep_finding_claim(ev, investigation_id=inv, connection_id=conn,
                                       receipt_id=str((receipt or {}).get("id") or ""),
                                       agent=payload.get("agent") if isinstance(payload.get("agent"), dict) else None,
                                       about=payload.get("about") if isinstance(payload.get("about"), dict) else None)
            claim.extra.update({**review, "folded_from": "evidence_ledger.db"})
            _claims.book(claim, key=key, conn_id=conn, quiet=True)
            counts["booked_measured" if claim.tier == "measured" else "booked_hypothesis"] += 1
        except Exception as exc:  # noqa: BLE001 — one row is counted and the rest still fold
            counts["failed"] += 1
            tolerate(exc, "an evidence row could not be folded into the Record; the fold runs again at the next start",
                     counter="record.evidence_fold")
    return counts


def fold_once(*, source: Optional[Path] = None) -> Optional[dict]:
    """Run :func:`fold` unless its marker says it already ran to the end; returns its counts, or None when it had
    already run. The marker is written only when nothing failed."""
    led = _ledger()
    if led.meta_get(MARKER):
        return None
    counts = fold(source=source)
    if not counts.get("failed") and not counts.get("read_failed"):
        led.meta_set(MARKER, json.dumps(counts, sort_keys=True))
    return counts

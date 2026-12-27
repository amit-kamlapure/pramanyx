"""SQL Server native CDC. Consume retained transactions without advancing a source cursor."""

from __future__ import annotations

import re
from collections import Counter

from pramanyx.db.errors import CONNECTION, TIMEOUT
from pramanyx.pipeline import cdc
from pramanyx.pipeline.cdc import Held

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")
_HEX = re.compile(r"[0-9A-F]{20}")
_INTS = {"tinyint", "smallint", "int", "bigint"}
_AMOUNTS = _INTS | {"numeric", "decimal", "float", "real", "money", "smallmoney"}

# Require a captured, single-column integral primary key. A filtered or masked
# base table cannot authorize reading its historical change images.
CATALOG = """
SELECT TOP (20001) s.name, t.name, ct.capture_instance, ct.object_id,
       CONVERT(varchar(30),ct.create_date,126), c.name, ty.name,
       c.precision, c.scale, CASE WHEN c.column_id = pk.column_id THEN 1 ELSE 0 END
FROM cdc.change_tables AS ct
JOIN sys.tables AS t ON t.object_id = ct.source_object_id
JOIN sys.schemas AS s ON s.schema_id = t.schema_id
JOIN sys.columns AS c ON c.object_id = t.object_id
JOIN sys.types AS ty ON ty.user_type_id = c.user_type_id
JOIN sys.columns AS captured_col ON captured_col.object_id = ct.object_id AND captured_col.name = c.name
JOIN (
    SELECT i.object_id, MIN(k.column_id) AS column_id
    FROM sys.indexes AS i
    JOIN sys.index_columns AS k ON k.object_id = i.object_id AND k.index_id = i.index_id
    WHERE i.is_primary_key = 1 AND k.key_ordinal > 0
    GROUP BY i.object_id HAVING COUNT(*) = 1
) AS pk ON pk.object_id = t.object_id
WHERE COALESCE(ct.has_drop_pending, 0) = 0 AND t.is_tracked_by_cdc = 1
  AND HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'VIEW DEFINITION') = 1
  AND HAS_PERMS_BY_NAME(QUOTENAME(s.name) + '.' + QUOTENAME(t.name), 'OBJECT', 'SELECT') = 1
  AND NOT EXISTS (SELECT 1 FROM sys.security_predicates AS p WHERE p.target_object_id = t.object_id)
  AND NOT EXISTS (SELECT 1 FROM sys.masked_columns AS m WHERE m.object_id = t.object_id AND m.is_masked = 1)
ORDER BY s.name, t.name, ct.capture_instance, c.column_id
"""


def sources(rows, schema):
    captures = {}
    for (
        owner,
        name,
        capture,
        oid,
        created,
        col,
        kind,
        precision,
        scale,
        primary,
    ) in rows:
        if owner != schema or not all(
            _NAME.fullmatch(x) for x in (owner, name, capture, col)
        ):
            continue
        item = captures.setdefault(
            capture,
            dict(
                table=f"{owner}.{name}",
                keys=[],
                measures=[],
                operations=[],
                types={},
                capture=capture,
                capture_id=[oid, created],
            ),
        )
        kind = kind.lower()
        if kind in _INTS and str(primary) == "1":
            item["keys"].append(col)
        if kind in _AMOUNTS:
            item["measures"].append(col)
            item["types"][col] = [kind, precision, scale]
    counts = Counter(item["table"] for item in captures.values())
    return [
        item
        for item in captures.values()
        if counts[item["table"]] == 1
        and len(item["keys"]) == 1
        and len(item["measures"]) > 1
    ]


class MissingHistory(Held):
    """A retry cannot prove that every commit is still available."""


_CLOCK = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}[.][0-9]{3}")


def _bounds(db, capture, cursor):
    if not _NAME.fullmatch(capture) or (cursor and not _HEX.fullmatch(cursor)):
        raise Held("Invalid native capture binding or checkpoint.")
    first = f"sys.fn_cdc_get_min_lsn('{capture}')"
    resume = (
        f"sys.fn_cdc_increment_lsn(CONVERT(binary(10),'{cursor}',2))"
        if cursor
        else first
    )
    sql = (
        f"SELECT CONVERT(varchar(20),{first},2), CONVERT(varchar(20),h.lsn,2), "
        f"CONVERT(varchar(20),{resume},2), CONVERT(char(23),GETDATE(),121), "
        "CONVERT(char(23),sys.fn_cdc_map_lsn_to_time(h.lsn),121) "
        "FROM (SELECT sys.fn_cdc_get_max_lsn() AS lsn) h"
    )
    result = db.execute_bounded("__metadata__", sql, 1, internal=True)
    if result.error and getattr(result, "error_kind", None) in (CONNECTION, TIMEOUT):
        # Match the scheduler's bounded retry policy for the change read.
        from pramanyx.pipeline.incremental import TemporaryRead

        raise TemporaryRead()
    if (result.error or result.caveats or result.row_count != 1
            or len(result.rows) != 1 or len(result.rows[0]) != 5):
        raise Held(
            "Cannot verify CDC retention. Check the capture instance and permissions."
        )
    floor, high, low, now, captured = result.rows[0]
    if any(not isinstance(v, str) or not _HEX.fullmatch(v) or not int(v, 16) for v in (floor, high, low)):
        raise Held(
            "No active CDC interval is available. Check the capture job and access."
        )
    if low < floor or (cursor and (high < cursor or low <= cursor)):
        raise MissingHistory("The saved LSN is outside retention. Reconcile from a new snapshot.")
    if high < floor or not _CLOCK.fullmatch(str(now)):
        raise Held("The capture job has no verified interval yet.")
    return low, high, now, captured


def _validate_images(rows, low, high, limit):
    """Validate the lookahead too. Only a cut at the limit can leave an open update pair."""
    previous = before = None
    if len(rows) > limit:
        raise Held("Unexpected CDC page size. No changes applied.")
    for row in rows:
        if len(row) != 5:
            raise Held("Unexpected CDC image. No changes applied.")
        lsn, seq, op, entity, _ = row
        pos = (lsn, seq, op)
        if (not isinstance(lsn, str) or not _HEX.fullmatch(lsn)
                or not isinstance(seq, str) or not _HEX.fullmatch(seq)
                or op not in ("1", "2", "3", "4") or not low <= lsn <= high
                or (previous and pos <= previous)):
            raise Held("Unexpected CDC ordering or operation. No changes applied.")
        previous = pos
        cdc.integer(entity)
        if before and op != "4":
            raise Held("Incomplete update pair in the CDC interval.")
        if op == "4" and before != (lsn, seq):
            raise Held("Missing before-image in the CDC interval.")
        before = (lsn, seq) if op == "3" else None
    if before and len(rows) < limit:
        raise Held("Missing after-image in the CDC interval.")


def page(db, conn_id, state, batch, read, *, through=None):
    capture, key, measure = (state[k] for k in ("capture", "key", "measure"))
    if not all(_NAME.fullmatch(v) for v in (capture, key, measure)):
        raise Held("The capture fields are unavailable.")
    low, high, _, _ = _bounds(db, capture, state["cursor"])
    if through is not None:
        if through > high or through < state["cursor"]:
            raise MissingHistory("The capture interval changed. Reconcile from a new snapshot.")
        high = through
    elif state.get("upper") and high < state["upper"]:
        # Even the lookahead was part of a known retained interval. A restart
        # may not silently discard that tail by shrinking the upper bound.
        raise MissingHistory("The capture high LSN moved backwards. Reconcile from a new snapshot.")
    if low > high:
        state.update(target=state["processed"], upper=high, cursor=high)
        return []
    # Read one extra image, then leave the entire trailing transaction for
    # the next call. The native function also enforces capture-role access.
    limit = batch.size + 1
    sql = f"""SELECT TOP ({limit})
        CONVERT(varchar(20), [__$start_lsn], 2) AS commit_lsn,
        CONVERT(varchar(20), [__$seqval], 2) AS change_seq,
        [__$operation], [{key}], [{measure}]
        FROM [cdc].[fn_cdc_get_all_changes_{capture}](
          CONVERT(binary(10),'{low}',2), CONVERT(binary(10),'{high}',2), 'all update old')
        ORDER BY [__$start_lsn], [__$seqval], [__$operation]"""
    rows = read(db, conn_id, sql, limit)
    _validate_images(rows, low, high, limit)
    more = len(rows) == limit
    if more:
        tail = rows[-1][0]
        rows = [row for row in rows if row[0] != tail]
        if not rows:
            raise Held(
                "A transaction exceeds the batch. Increase the batch size up to 500 change images."
            )
    events = []
    before = None
    for lsn, seq, op, entity, raw in rows:
        entity = cdc.integer(entity)
        token = f"{lsn}:{seq}"
        if op == "3":
            before = entity
            continue
        if op == "4":
            if before != entity:
                events.append((token + ":3", before, None))
            before = None
        value = None if op == "1" else cdc.amount(raw, token, measure, batch.ceiling)
        events.append((token + ":" + op, entity, value))
    state.update(
        cursor=rows[-1][0] if more else high,
        upper=high,
        target=None if more else state["processed"] + len(events),
    )
    return events


def begin_snapshot(db, conn_id, state, batch, read, actor):
    """Bracket a consistent observation with a log position and the source's clock.

    The capture job is asynchronous. A transaction already visible in the table
    may appear in CDC later. Keep the snapshot private until the overlap has
    been replayed through a commit strictly after the end of the observation.
    """
    parts = state["table"].split(".")
    key, measure = state["key"], state["measure"]
    if len(parts) != 2 or not all(_NAME.fullmatch(v) for v in (*parts, key, measure)):
        raise Held("The snapshot fields are unavailable.")
    capture = state["capture"]
    _, anchor, _, _ = _bounds(db, capture, None)
    table = ".".join(f"[{part}]" for part in parts)
    limit = cdc.SNAPSHOT_LIMIT + 1
    sql = (f"SELECT [{key}], [{measure}], COUNT(*) OVER () FROM "
           f"(SELECT TOP ({limit}) [{key}], [{measure}] FROM {table} WITH (HOLDLOCK)) observed")
    observed = cdc.observation(state, batch, read(db, conn_id, sql, limit))
    _, _, observed_at, _ = _bounds(db, capture, anchor)
    state["_snapshot"] = dict(
        anchor=anchor, observed_at=observed_at, cursor=anchor, through=None,
        values={k: str(v) for k, v in observed.items()}, replayed=0,
    )
    state.update(target=None, handover="waiting", reconciliation_required=False, snapshot_owner=actor,
                 snapshot_anchor=anchor, snapshot_lsn=None, replayed=0)
    return []


def continue_snapshot(db, conn_id, state, batch, read, store, owner):
    # Copy before updating. On any failure the prior page remains restartable.
    pending = state["_snapshot"].copy()
    if pending["through"] is None:
        _, high, _, captured = _bounds(db, state["capture"], pending["anchor"])
        if not _CLOCK.fullmatch(str(captured)) or captured <= pending["observed_at"] or high == pending["anchor"]:
            state["handover"] = "waiting"
            return []
        pending["through"] = high
    work = dict(state, cursor=pending["cursor"], processed=0)
    events = page(db, conn_id, work, batch, read, through=pending["through"])
    values = pending["values"].copy()
    for _, entity, value in events:
        if value is None:
            values.pop(entity, None)
        else:
            values[entity] = str(value)
    if len(values) > cdc.SNAPSHOT_LIMIT:
        # Later deletes can be beyond the pinned fence. Retrying the same
        # stage could never see them. Discard only the private observation.
        raise MissingHistory("Replay exceeded 10,000 keys. Reconcile from a new snapshot within the limit.")
    pending.update(values=values, cursor=work["cursor"], replayed=pending["replayed"] + len(events))
    if work["target"] is None:
        state.update(_snapshot=pending, handover="replaying", replayed=pending["replayed"])
        return []

    # Revalidate all staged values under the current ceiling. A manual retry
    # may have tightened the limit since the snapshot was taken.
    observed = {k: cdc.amount(v, k, state["measure"], batch.ceiling) for k, v in values.items()}
    with store() as journal:
        saved = cdc._values(journal, owner, state["id"])
    changes = [(k, k, None) for k in sorted(saved.keys() - observed.keys(), key=int)]
    changes.extend((k, k, v) for k, v in sorted(observed.items(), key=lambda item: int(item[0]))
                   if saved.get(k) != v)
    state.pop("_snapshot")
    state.update(handover="complete", snapshot_lsn=pending["through"], snapshot_anchor=pending["anchor"],
                 replayed=pending["replayed"], cursor=pending["through"], upper=pending["through"],
                 target=state["processed"] + len(changes))
    return changes

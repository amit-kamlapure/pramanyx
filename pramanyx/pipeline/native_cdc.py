"""SQL Server native CDC. Consume retained transactions without advancing a source cursor."""

from __future__ import annotations

import re
from collections import Counter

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
        f"SELECT CONVERT(varchar(20),{first},2), "
        f"CONVERT(varchar(20),sys.fn_cdc_get_max_lsn(),2), CONVERT(varchar(20),{resume},2)"
    )
    result = db.execute_bounded("__metadata__", sql, 1, internal=True)
    if result.error or len(result.rows) != 1:
        raise Held(
            "Cannot verify CDC retention. Check the capture instance and permissions."
        )
    floor, high, low = result.rows[0]
    if any(not _HEX.fullmatch(v) or not int(v, 16) for v in (floor, high, low)):
        raise Held(
            "No active CDC interval is available. Check the capture job and access."
        )
    if low < floor or (cursor and (high < cursor or low <= cursor)):
        raise Held(
            "The saved LSN is outside retention. Reconcile the source and create a new pipeline."
        )
    return low, high


def page(db, conn_id, state, batch, read):
    capture, key, measure = (state[k] for k in ("capture", "key", "measure"))
    if not all(_NAME.fullmatch(v) for v in (capture, key, measure)):
        raise Held("The capture fields are unavailable.")
    low, high = _bounds(db, capture, state["cursor"])
    if low > high:
        state.update(target=state["processed"], upper=high)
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
    more = len(rows) == limit
    if more:
        tail = rows[-1][0]
        rows = [row for row in rows if row[0] != tail]
        if not rows:
            raise Held(
                "A transaction exceeds the batch. Increase the batch size up to 500 change images."
            )
    events = []
    before = previous = None
    for lsn, seq, op, entity, raw in rows:
        pos = (lsn, seq, op)
        if (
            not _HEX.fullmatch(lsn)
            or not _HEX.fullmatch(seq)
            or not low <= lsn <= high
            or (previous and pos <= previous)
            or op not in {"1", "2", "3", "4"}
        ):
            raise Held("Unexpected CDC ordering or operation. No changes applied.")
        previous = pos
        entity = cdc.integer(entity)
        token = f"{lsn}:{seq}"
        if before and op != "4":
            raise Held("Incomplete update pair in the CDC interval.")
        if op == "3":
            before = (token, entity)
            continue
        if op == "4":
            if not before or before[0] != token:
                raise Held("Missing before-image in the CDC interval.")
            if before[1] != entity:
                events.append((token + ":3", before[1], None))
            before = None
        value = None if op == "1" else cdc.amount(raw, token, measure, batch.ceiling)
        events.append((token + ":" + op, entity, value))
    if before:
        raise Held("Missing after-image in the CDC interval.")
    state.update(
        cursor=rows[-1][0] if more else high,
        upper=high,
        target=None if more else state["processed"] + len(events),
    )
    return events

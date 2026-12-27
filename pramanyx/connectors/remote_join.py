"""Batched foreach remote joins across heterogeneous connections.

The :class:`~pramanyx.connectors.federated.FederatedConnection` materializes whole member tables
into one DuckDB namespace. That's great when data co-locates, but it copies everything and can't
reach a *live* Snowflake/BigQuery without pulling the full table. The batched-foreach join is the
complement and the correct-by-construction path for true cross-engine joins:

  1. execute the LEFT sub-query on its own connection (already done by the caller),
  2. collect the join-key values and **dedup** them,
  3. issue ONE keyed batch query per key-chunk to the RIGHT connection — ``WHERE right_key IN (...)`` —
     never one query per left row, so **N+1 is avoided structurally** (one parameterised query
     over a set of key rows, expressed in SQL), and
  4. hash-join the two result sets in memory.

**Cross-type keys.** Keys are compared as canonicalized strings, so an ``INT 101`` on one source
joins a ``DOUBLE 101.0`` on another (``_canon_key`` drops trailing fractional zeros).

**Self-healing keys (Stage 2b).** Cross-source keys are often the *same* entity in a different
format (``bid_123`` here, ``bref_123`` there). When the raw match rate is low and ``reconcile=True``,
the join retries under a small set of deterministic normalizations, each a **paired** Python function
(applied to the materialized left keys) and SQL expression (applied to the right key in the batch
query), so the two sides normalize identically. The first transform that lifts the match rate over a
bar is adopted; otherwise the raw result stands.

Bounds & failure: bounded by the key-chunk size, right-rows fetched, output rows, and transforms
tried. A read that stops before its rows end — the left read cut by its connection, a right side past
its cap, a join past its output cap — is an error result that says so, never a partial join handed back
as the whole. Fail-safe: a bad/empty left key returns the LEFT result unchanged; a **right-query error
returns an error result** (an inner join that couldn't read the right side is a failure, not a
left-only success) — the primitive never raises into the query path.
"""
from __future__ import annotations

import logging
import re
from contextlib import closing
from typing import TYPE_CHECKING, Callable, Iterable

from pramanyx.connectors.join_economics import (
    JoinBudget, JoinMeter, JoinResult, SourceTime, TransferRefused, preview_join as preview_join,
    projection_stamp,
)
from pramanyx.control_plane.contracts.execution import QueryResult

if TYPE_CHECKING:
    from pramanyx.db.connection import DatabaseConnection

logger = logging.getLogger(__name__)

_KEY_CHUNK      = 1000     # distinct keys per IN-list batch — one right query per chunk
_MAX_RIGHT_ROWS = 100_000  # cap total right rows fetched across all chunks
_MAX_OUT_ROWS   = 50_000   # cap merged output rows (a fan-out backstop)
# NOTE: a connection without its own `execute_bounded` caps each read at its MAX_ROWS, below these ceilings; such a
# cut read counts more rows than it keeps, and the join refuses it rather than joining part of it.

# Paired normalizations for self-healing cross-source keys: (name, python fn over the left key,
# SQL expr over the right key {col}). The Python fn and SQL expr MUST compute the same string so the
# two sides align (verified). Ordered cheapest/most-common first; the search stops at the first hit.
_RECON_TRANSFORMS: list[tuple[str, Callable[[str], str], str]] = [
    ("digits",       lambda s: re.sub(r"[^0-9]", "", s),
                     "regexp_replace(CAST({col} AS VARCHAR), '[^0-9]', '', 'g')"),
    ("strip_prefix", lambda s: re.sub(r"^[A-Za-z_]+", "", s),
                     "regexp_replace(CAST({col} AS VARCHAR), '^[A-Za-z_]+', '')"),
    ("trim_lower",   lambda s: s.strip().lower(),
                     "lower(trim(CAST({col} AS VARCHAR)))"),
    ("strip_zeros",  lambda s: re.sub(r"^0+", "", s.strip()),
                     "regexp_replace(trim(CAST({col} AS VARCHAR)), '^0+', '')"),
    ("alnum_lower",  lambda s: re.sub(r"[^A-Za-z0-9]", "", s).lower(),
                     "lower(regexp_replace(CAST({col} AS VARCHAR), '[^A-Za-z0-9]', '', 'g'))"),
]
_RECON_LOW       = 0.15   # attempt reconciliation only when the raw match rate is this low
_RECON_MIN_MATCH = 0.60   # a normalization must reach this match rate to be adopted
_RECON_MIN_GAIN  = 0.30   # ... and beat the raw rate by at least this much

_NUMERIC_DECIMAL = re.compile(r"^-?\d+\.\d+$")


def _canon_key(s: str) -> str:
    """Canonicalize a join-key string so cross-type numerics match: a decimal like '101.0' / '101.50'
    loses trailing fractional zeros ('101' / '101.5'); everything else is unchanged. Lets an INT on
    one source join a DOUBLE on another (they stringify as '101' vs '101.0')."""
    if _NUMERIC_DECIMAL.match(s):
        return s.rstrip("0").rstrip(".")
    return s


def _sql_literal(v: object) -> str:
    """A single-quoted SQL string literal with embedded quotes escaped (values are data, not text)."""
    s = "" if v is None else str(v)
    return "'" + s.replace("'", "''") + "'"


#: Public spelling of the canonical key, for ON-8's cross-source measurement and object query: both key on exactly the
#: form this engine joins on, so a measured overlap and an executed join cannot disagree about which keys meet.
canon_key = _canon_key


def _qident(name: str) -> str:
    """Quote a table/column identifier, escaping embedded quotes, and supporting ``schema.table``."""
    return ".".join('"' + p.replace('"', '""') + '"' for p in name.split("."))


#: Where a caller's right-side sub-query sits while the platform's part of the keyed read is rendered (GM-1).
_SUBQUERY_SLOT = "__pramanyx_right_source__"


def _right_statement(right_conn: "DatabaseConnection", sql: str, subquery: str | None) -> str:
    """The keyed read as ``right_conn`` runs it. The platform writes its part in DuckDB's spelling — quoted names,
    the reconcile expressions — and the door's step renders it for the engine (GM-1). A caller's sub-query is
    written for that engine and is spliced in after, untouched: rendered with the rest, a BigQuery
    `DATE_TRUNC(d, MONTH)` would be read as DuckDB's and its arguments swapped."""
    from pramanyx.db.dialects import sql_for_engine
    statement = sql_for_engine(right_conn, sql, "duckdb")
    return statement.replace(_SUBQUERY_SLOT, f"({subquery})", 1) if subquery else statement


def _idx(cols: list[str], name: str) -> int:
    return cols.index(name) if name in cols else -1


def _uniquify(existing: list[str], new: list[str]) -> list[str]:
    """Disambiguate ``new`` column names against ``existing`` and each other (id → id_2)."""
    seen = set(existing)
    out: list[str] = []
    for name in new:
        candidate, n = name, 2
        while candidate in seen:
            candidate, n = f"{name}_{n}", n + 1
        seen.add(candidate)
        out.append(candidate)
    return out


def _chunks(items: list, size: int):
    for start in range(0, len(items), max(1, size)):
        yield items[start:start + size]


def _dedup(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(x for x in items if x))


def _distinct_keys(rows: list, li: int) -> list[str]:
    """Distinct, order-preserving, non-empty RAW key strings from a result's key column."""
    return _dedup(str(row[li]) for row in rows if row[li] is not None)


def _checks_content(conn) -> bool:
    return getattr(conn, "dialect", None) in ("duckdb", "postgres")


def _count_source(conn, source: str, meter: JoinMeter, key: str | None = None, *, side="right") -> list[int]:
    """Scalar metadata only. Never send keys or fetch data rows to decide whether a join fits."""
    extra = f", COUNT(DISTINCT {_qident(key)})" if key else ""
    checked = _checks_content(conn)
    if checked:
        extra += f", {projection_stamp('__estimate', conn.dialect)} AS __px_stamp"
    meter.probes += 1
    try:
        statement = _right_statement(conn, f"SELECT COUNT(*){extra} FROM {_SUBQUERY_SLOT} AS __estimate",
                                     source.rstrip().rstrip(";") + "\n")
        result = conn.execute_bounded("__remote_join_count__", statement, 1, internal=True)
        if not result.error and result.row_count == len(result.rows) == 1:
            row = result.rows[0]
            if checked:
                if len(row) != (3 if key else 2) or result.columns[-1].lower() != "__px_stamp":
                    raise TransferRefused("missing source content check")
                meter.observe(side, row[-1])
                row = row[:-1]
            if len(row) == (2 if key else 1) and all(str(n).isascii() and str(n).isdigit() for n in row):
                counts = [int(n) for n in row]
                if key:
                    if counts[1] > counts[0]:
                        raise TransferRefused("distinct key count exceeds source rows")
                    meter.key_bounds[key] = counts[1]
                return counts
    except TransferRefused:
        raise
    except Exception as exc:
        raise TransferRefused("transfer budget could not be checked at source") from exc
    raise TransferRefused("transfer budget needs a valid source row count")


def _guarded_payload(conn, sql: str, limit: int, key_bounds: dict[str, int], *,
                     source=None, stamp=None) -> str:
    # A projection can gain distinct keys without growing in rows. Check
    # outgoing reservations in the same statement as the payload. Preserve
    # NULL separately because bounded readers can spell it as the text "NULL".
    count = "COUNT(*)"
    flags = ""
    if key_bounds:
        growth = " OR ".join(f"COUNT(DISTINCT {_qident(key)}) > {bound}"
                             for key, bound in key_bounds.items())
        count = f"CASE WHEN COUNT(*) <= {limit} AND ({growth}) THEN -1 ELSE COUNT(*) END"
        flags = "".join(f", CASE WHEN __px_rows.{_qident(key)} IS NULL THEN 1 ELSE 0 END AS __px_null_{i}"
                        for i, key in enumerate(key_bounds))
    full = extra = ""
    payload = _SUBQUERY_SLOT
    fragment = sql
    if source is not None:
        # All batches compare the same full projection, including keys that
        # fall outside this batch. Never hash just the filtered result.
        full = f"__px_full AS {_SUBQUERY_SLOT}, "
        fragment = source
        payload = f"({sql})"
    if source is not None or stamp is not None:
        relation = "__px_full" if source is not None else "__px_rows"
        observed = f"(SELECT {projection_stamp('__estimate', conn.dialect)} FROM {relation} AS __estimate)"
        if stamp is None:
            # A materialized driver's planner bound can skip the count probe.
            # Carry the first batch's scalar even if it matched no rows.
            extra = f", {observed} AS __px_stamp"
            flags += ", __px_size.__px_stamp"
        else:
            count = (f"CASE WHEN ({count}) BETWEEN 0 AND {limit} "
                     f"AND {observed} IS DISTINCT FROM '{stamp}' THEN -2 ELSE {count} END")
    guard = f"""WITH {full}__px_rows AS (SELECT * FROM {payload} AS __px_source),
        __px_size AS (SELECT {count} AS __px_n{extra} FROM __px_rows)
        SELECT __px_rows.*{flags}, __px_size.__px_n FROM __px_size
        LEFT JOIN __px_rows ON __px_size.__px_n BETWEEN 1 AND {limit}"""
    return _right_statement(conn, guard, fragment.rstrip().rstrip(";") + "\n")


def _unpack_payload(res: QueryResult, limit: int, meter: JoinMeter, side: str, capture: bool) -> QueryResult:
    key_bounds = meter.key_bounds
    metadata = [f"__px_null_{i}" for i in range(len(key_bounds))]
    if capture:
        metadata.append("__px_stamp")
    metadata.append("__px_n")
    width = len(res.columns) - len(metadata)
    if (width <= 0 or [c.lower() for c in res.columns[width:]] != metadata or not res.rows
            or any(len(row) != len(res.columns) for row in res.rows)):
        raise TransferRefused("missing source transfer count")
    raw = str(res.rows[0][-1])
    if raw == "-2":
        meter.changed(side)
    if raw == "-1":
        raise TransferRefused(f"{side} source exceeded its distinct key reservation")
    if not raw.isascii() or not raw.isdigit():
        raise TransferRefused("missing source transfer count")
    n = int(raw)
    if n > limit:
        raise TransferRefused(f"{side} source exceeded remaining transfer or read limit ({n:,} > {limit:,})")
    if len(res.rows) != max(1, n) or res.row_count != len(res.rows):
        raise TransferRefused(f"incomplete {side} source read")
    if capture:
        meter.observe(side, res.rows[0][-2])
    columns = res.columns[:width]
    positions = [_idx(columns, key) for key in key_bounds]
    if -1 in positions:
        raise TransferRefused(f"missing {side} link column")
    rows = []
    for row in (res.rows if n else ()):
        values = row[:width]
        for i, pos in enumerate(positions, width):
            flag = str(row[i])
            if flag == "1":
                values[pos] = None
            elif flag != "0":
                raise TransferRefused(f"missing {side} key presence")
        rows.append(values)
    return res.model_copy(update={"columns": columns, "row_count": n, "rows": rows})


def _read(conn, label: str, sql: str, limit: int, meter: JoinMeter, side: str, *, source=None) -> QueryResult:
    """A connector's execute_bounded can fetchall before slicing. With a budget,
    guard the payload IN the source statement too, even if the estimate went stale.
    A zero or excessive count yields only a count with NULLs and no source data.
    """
    statement = sql
    if meter.budget is not None:
        limit = min(limit, meter.budget.max_rows - meter.left_rows - meter.right_rows)
        stamp = meter.stamps.get(side)
        statement = _guarded_payload(conn, sql, limit, meter.key_bounds, source=source, stamp=stamp)
    res = conn.execute_bounded(label, statement, max(1, limit), internal=True)
    if meter.budget is not None:
        # Empty drivers can be returned directly. Keep internal checks out of
        # the public SQL and don't expose diagnostic excerpts of the guard.
        res = res.model_copy(update={"sql": sql})
        if res.error and (source is not None or stamp is not None):
            raise TransferRefused(f"could not verify the {side} source read")
    if res.error:
        return res
    if meter.budget is not None:
        res = _unpack_payload(res, limit, meter, side, source is not None and stamp is None)
    meter.received(side, len(res.rows))
    return res


def _lookup_source(conn, from_clause, subquery, right_cols, right_key):
    # Bind the key too, even if the caller asks to return just the label.
    if subquery:
        return subquery
    names = list(dict.fromkeys([*right_cols, right_key])) if right_cols else []
    columns = ", ".join(_qident(c) for c in names) or "*"
    return _right_statement(conn, f"SELECT {columns} FROM {from_clause}", None)


def _fetch_right(
    right_conn: "DatabaseConnection", from_clause: str, right_cols: list[str] | None,
    jk_expr: str, in_values: list[str], key_chunk: int, max_rows: int, *, canon: bool = True,
    subquery: str | None = None, meter: JoinMeter, right_key: str, retryable: bool = False,
) -> tuple[list[str], dict[str, list[list]], int, str | None]:
    """Fetch right rows whose join-key expression ``jk_expr`` is IN ``in_values`` (batched).

    ``from_clause`` is a quoted table or a derived sub-query (``(SELECT ...) AS __rt``). The join key
    is projected as ``__jk`` and keyed on (canonicalized when ``canon``) — so raw and normalized
    fetches share one path; ``__jk`` is stripped from the returned columns/rows."""
    sel = ", ".join(_qident(c) for c in right_cols) if right_cols else "*"
    right_columns: list[str] = []
    by_key: dict[str, list[list]] = {}
    fetched = 0
    snapshot = None
    if meter.budget is not None:
        batches = (len(in_values) + key_chunk - 1) // key_chunk
        meter.preflight(0, len(in_values), batches)
        # Without a planner's matching-row bound, conservatively reserve the
        # whole right relation. A transformed key can hit a different set.
        source = _lookup_source(right_conn, from_clause, subquery, right_cols, right_key)
        if meter.right_bound is None:
            meter.right_bound, = _count_source(right_conn, source, meter)
        meter.preflight(meter.right_bound, len(in_values), batches)
        if _checks_content(right_conn) and ("right" in meter.stamps or batches > 1 or retryable):
            snapshot = source
            from_clause, subquery = "__px_full", None
    for chunk in _chunks(in_values, key_chunk):
        in_list = ", ".join(_sql_literal(v) for v in chunk)
        sql = f"SELECT {sel}, {jk_expr} AS __jk FROM {from_clause} WHERE {jk_expr} IN ({in_list})"
        try:
            statement = _right_statement(right_conn, sql, subquery)
            meter.keys_sent += len(chunk)
            meter.batches += 1
            res = _read(right_conn, "__remote_join__", statement, max_rows - fetched, meter, "right",
                        source=snapshot)
        except TransferRefused:
            raise
        except Exception as exc:  # noqa: BLE001 — fail-safe: never raise into the query path
            return [], {}, 0, str(exc)
        if res.error:
            return [], {}, 0, res.error
        if res.row_count > len(res.rows) or fetched + len(res.rows) > max_rows:
            # a join taken from part of the right rows drops or blanks left rows without saying so
            return [], {}, 0, (f"the right side holds more than {max_rows:,} rows for these keys, and a join is "
                               "never taken from part of them")
        cols = list(res.columns)
        # The join expression is appended last. A user column can itself be
        # named __jk, and DuckDB can suffix the appended name in a subquery.
        if not cols or not (cols[-1] == "__jk" or (
                re.fullmatch(r"__jk_[0-9]+", cols[-1]) and any(c.lower() == "__jk" for c in cols[:-1]))):
            return [], {}, 0, "join-key expression missing from projection"
        if not right_columns:
            right_columns = cols[:-1]
        # The source may compare more broadly than the local hash join
        # (collation, numeric coercion). Charge every physical row, but only
        # the batch requesting its local key can contribute it to the join.
        requested = set(chunk)
        fetched += len(res.rows)
        for r in res.rows:
            k = _canon_key(str(r[-1])) if canon else str(r[-1])
            if k in requested:
                by_key.setdefault(k, []).append(r[:-1])
    return right_columns, by_key, fetched, None


def _match_rate(keys: list[str], by_key: dict[str, list[list]]) -> float:
    return (sum(1 for k in keys if k in by_key) / len(keys)) if keys else 0.0


def _hash_join(
    left: QueryResult, li: int, keyfn: Callable[[str], str],
    right_columns: list[str], by_key: dict[str, list[list]], how: str, max_out: int,
) -> tuple[list[str], list[list]]:
    out_cols = list(left.columns) + _uniquify(left.columns, right_columns)
    out_rows: list[list] = []
    for row in left.rows:
        raw = row[li]
        k = keyfn(str(raw)) if raw is not None else None
        matches = by_key.get(k, []) if k else []
        if matches:
            for m in matches:
                out_rows.append(list(row) + list(m))
                if len(out_rows) > max_out:
                    break
        elif how == "left":
            out_rows.append(list(row) + [None] * len(right_columns))
        if len(out_rows) > max_out:   # one row past the cap, so the caller knows the join did not fit
            break
    return out_cols, out_rows


def batched_foreach_join(
    left: QueryResult,
    left_key: str,
    right_conn: "DatabaseConnection",
    right_key: str,
    *,
    right_table: str | None = None,
    right_sql: str | None = None,
    right_cols: list[str] | None = None,
    how: str = "inner",                      # "inner" | "left"
    reconcile: bool = False,
    key_chunk: int = _KEY_CHUNK,
    max_right_rows: int = _MAX_RIGHT_ROWS,
    max_out_rows: int = _MAX_OUT_ROWS,
    budget: JoinBudget | None = None,
    right_rows: int | None = None,
    left_time: SourceTime = SourceTime(),
    right_time: SourceTime = SourceTime(),
    max_age_seconds: int | None = None,
) -> JoinResult:
    """Join an already-executed LEFT result to a RIGHT source on a DIFFERENT connection, N+1-free.

    The right side is either ``right_table`` (a whole table) or ``right_sql`` (a grounded sub-query);
    exactly one is required. Returns a merged :class:`QueryResult` (left columns + right columns, right
    names disambiguated). Fail-safe: a bad/empty left key returns the LEFT result unchanged; a
    right-query error returns an error result (see the module note).

    A budget includes the driver rows already read. Use cross_source_join to check
    both legs before loading the driver. right_rows is an optional planner bound
    for the matching rows, including fan-out, never a client assertion of safety.
    """
    meter = JoinMeter(budget, left_time, right_time, max_age_seconds, left_rows=len(left.rows), left_read=True,
                      right_bound=right_rows, right_id=getattr(right_conn, "connection_id", None)
                      or getattr(right_conn, "_connection_id", None))
    try:
        result = _join(left, left_key, right_conn, right_key, right_table, right_sql, right_cols,
                       how, reconcile, key_chunk, max_right_rows, max_out_rows, meter)
    except TransferRefused as exc:
        result = _join_refused(str(exc))
    return meter.finish(result)


def _join(left, left_key, right_conn, right_key, right_table, right_sql, right_cols,
          how, reconcile, key_chunk, max_right_rows, max_out_rows, meter: JoinMeter) -> QueryResult:
    if key_chunk <= 0:
        return _join_refused("key_chunk must be positive")
    if meter.budget:
        meter.preflight(0)
    li = _idx(left.columns, left_key)
    if meter.budget and not left.error and (li < 0 or not (right_table or right_sql)):
        return _join_refused("a budgeted join requires a driver key and a lookup source")
    if left.error or li < 0 or not left.rows or not (right_table or right_sql):
        return left
    if left.row_count > len(left.rows):
        # the left read's connection kept fewer rows than the statement produced
        return _join_refused(f"the left read stopped at {len(left.rows):,} rows while more remained, and a join is "
                             "never taken from part of them")

    subquery = right_sql.rstrip().rstrip(";") if right_sql else None
    from_clause = f"{_SUBQUERY_SLOT} AS __rt" if subquery else _qident(right_table)

    raw_keys = _distinct_keys(left.rows, li)   # raw strings, so reconcile can normalize them
    if not raw_keys:
        return left if how == "left" else _empty_like(left)

    keys = _dedup(_canon_key(k) for k in raw_keys)   # canonicalized: for the IN-list + match rate
    meter.distinct_keys = len(keys)
    rk = _qident(right_key)
    right_columns, by_key, _, err = _fetch_right(
        right_conn, from_clause, right_cols, rk, keys, key_chunk, max_right_rows, canon=True,
        subquery=subquery, meter=meter, right_key=right_key, retryable=reconcile)
    if err:
        logger.warning("remote_join: right query failed: %s", err)
        return _join_failed(err)

    raw_rate = _match_rate(keys, by_key)
    keyfn: Callable[[str], str] = _canon_key
    chosen_note = f"{len(keys)} keys, raw match {raw_rate:.0%}"

    if reconcile and raw_rate < _RECON_LOW:
        meter.right_bound = None  # the raw-key bound cannot price a different predicate
        healed = _try_reconcile(right_conn, from_clause, right_cols, right_key,
                                raw_keys, raw_rate, key_chunk, max_right_rows, subquery=subquery, meter=meter)
        if healed:
            name, pyfn, right_columns, by_key = healed
            keyfn = pyfn                                       # reconcile keys are not canonicalized
            rate = _match_rate(_dedup([pyfn(k) for k in raw_keys]), by_key)
            chosen_note += f" → reconciled on '{name}' ({rate:.0%})"
            from pramanyx.stats import bump
            bump("federation.remote_join.reconciled")

    out_cols, out_rows = _hash_join(left, li, keyfn, right_columns, by_key, how, max_out_rows)
    if len(out_rows) > max_out_rows:
        return _join_refused(f"the join produces more than {max_out_rows:,} rows, and it is never cut to part of them")

    from pramanyx.stats import bump
    bump("federation.remote_join.executed")
    right_label = right_table or "(subquery)"
    merged = QueryResult(
        hypothesis_id="__remote_join__",
        sql=(f"-- batched foreach join: left.{left_key} = {right_label}.{right_key} ({how}); "
             f"{chosen_note}, {meter.right_rows} right rows, {len(out_rows)} joined"),
        columns=out_cols, rows=out_rows, row_count=len(out_rows),
    )
    # Track D2 — the answer says its rows were joined to another source's: the left read's own doors first,
    # then the movement, named by the connection the right rows were read from.
    from pramanyx.db.doors import add as _add_doors
    right_id = str(getattr(right_conn, "connection_id", "") or getattr(right_conn, "_connection_id", "")
                   or "another connection")
    return _add_doors(merged, [*(getattr(left, "doors", None) or []), f"cross-source:{right_id}"])


def _try_reconcile(
    right_conn: "DatabaseConnection", from_clause: str, right_cols: list[str] | None,
    right_key: str, raw_keys: list[str], raw_rate: float, key_chunk: int, max_rows: int, *,
    subquery: str | None = None, meter: JoinMeter,
) -> tuple[str, Callable[[str], str], list[str], dict[str, list[list]]] | None:
    """Try each paired normalization; return the first that materially lifts the match rate."""
    rk = _qident(right_key)
    for name, pyfn, tmpl in _RECON_TRANSFORMS:
        norm_keys = _dedup([pyfn(k) for k in raw_keys])
        if not norm_keys:
            continue
        right_columns, by_key, _fetched, err = _fetch_right(
            right_conn, from_clause, right_cols, tmpl.format(col=rk), norm_keys,
            key_chunk, max_rows, canon=False, subquery=subquery, meter=meter, right_key=right_key)
        if err:
            continue
        rate = _match_rate(norm_keys, by_key)
        if rate >= _RECON_MIN_MATCH and rate - raw_rate >= _RECON_MIN_GAIN:
            return name, pyfn, right_columns, by_key
    return None


def _empty_like(left: QueryResult) -> QueryResult:
    """An empty result carrying the left columns — an inner join with no keys yields no rows."""
    return QueryResult(
        hypothesis_id="__remote_join__", sql="-- remote join: no join keys",
        columns=list(left.columns), rows=[], row_count=0,
    )


def _join_refused(why: str) -> QueryResult:
    """A join that would be taken from part of its rows is an error that says why, never a partial answer."""
    return QueryResult(
        hypothesis_id="__remote_join__", sql="-- cross-source join refused", columns=[], rows=[],
        row_count=0, error=f"cross-source join refused: {why}",
    )


def _join_failed(err: object) -> QueryResult:
    """A right-query failure is a JOIN failure — surface it, don't present left rows as a success."""
    return QueryResult(
        hypothesis_id="__remote_join__", sql="-- cross-source join failed", columns=[], rows=[],
        row_count=0, error=f"cross-source join failed: right query error: {str(err)[:140]}",
    )


def fetch_by_keys(
    conn: "DatabaseConnection", from_clause: str, key: str, columns: list[str], keys: list[str], *,
    label: str = "__remote_join__", key_chunk: int = _KEY_CHUNK, max_rows: int = _MAX_RIGHT_ROWS,
) -> tuple[list[str], list[str], list[list], str | None]:
    """ON-8 — this engine's keyed read with the values TYPED: one query per chunk of distinct keys (``WHERE key IN
    (...)``, never one per row), returning ``(columns, types, rows, error)`` with the key projected first as ``__key``.

    The cross-source object query stages these rows beside its home rows and aggregates over both, so it needs each
    value as the source holds it rather than as text; the join itself keys on `canon_key` of each side's value, the
    form `batched_foreach_join` keys on. ``keys`` are canonical key strings. More than ``max_rows`` rows is an error,
    never a partial read, because a partial read would be summed as though it were the whole."""
    rk = _qident(key)
    select = ", ".join([f"{rk} AS __key", *(_qident(c) for c in columns)])
    out_columns: list[str] = []
    out_types: list[str] = []
    out_rows: list[list] = []
    # No key still reads once, matching nothing, so the columns arrive with their types.
    for chunk in list(_chunks(keys, key_chunk)) or [[]]:
        in_list = ", ".join(_sql_literal(k) for k in chunk)
        sql = f"SELECT {select} FROM {from_clause} WHERE {f'{rk} IN ({in_list})' if chunk else '1 = 0'}"
        try:
            # written for DuckDB, and declared so: the door translates for a connection that runs SQL as written
            result, payload = conn.read_typed_rows(label, sql, max_rows - len(out_rows) + 1, sql_dialect="duckdb")
        except Exception as exc:  # noqa: BLE001 — a read that raised is an error result, never an exception upward
            return [], [], [], f"keyed read failed: {exc}"[:300]
        if result.error:
            return [], [], [], f"keyed read failed: {result.error}"[:300]
        if payload is None:
            return [], [], [], "this connector hands back no typed rows, so its values cannot be joined with another source's"
        if payload.get("truncated") or len(out_rows) + len(payload.get("rows") or []) > max_rows:
            return [], [], [], f"the keyed read returned more than {max_rows:,} rows"
        if not out_columns:
            out_columns, out_types = list(result.columns), [str(t or "") for t in payload.get("types") or []]
        out_rows.extend(payload.get("rows") or [])
    return out_columns, out_types, out_rows, None


def cross_source_join(
    left_conn_id: str,
    left_sql: str,
    left_key: str,
    right_conn_id: str,
    right_key: str,
    *,
    right_table: str | None = None,
    right_sql: str | None = None,
    how: str = "inner",
    right_cols: list[str] | None = None,
    reconcile: bool = False,
    label: str = "cross_source_join",
    budget: JoinBudget | None = None,
    right_rows: int | None = None,
    left_time: SourceTime = SourceTime(),
    right_time: SourceTime = SourceTime(),
    max_age_seconds: int | None = None,
) -> JoinResult:
    """Run ``left_sql`` on one connection and batched-foreach-join it to a table/sub-query on another.

    The by-connection-id entry point the planner and API surface call — the right side is either
    ``right_table`` or ``right_sql`` (a grounded sub-query). Fail-safe throughout.

    Both reads run under plumbing labels, which skip the security gates, so the gates run here: the caller gates the
    left SQL as user SQL at its door (``gate_user_sql``), the right connection passes the pre-execution gate, and the
    joined answer passes the post-execution one — PII redaction, the stricter of the two row budgets, and an audit
    record on each connection.

    When a transfer budget is supplied, only aggregate probes run until both
    legs fit. With no matching-row bound from the planner we reserve the entire
    right relation. The guard inside each read also covers changes after preflight.
    """
    import time

    from pramanyx.db.connection import open_connection_for, security_post, security_pre
    from pramanyx.metastore.sync import require_visible
    started = time.monotonic()
    meter = JoinMeter(budget, left_time, right_time, max_age_seconds, right_bound=right_rows,
                      left_id=left_conn_id, right_id=right_conn_id)
    if budget is not None and left_conn_id == right_conn_id:
        return meter.finish(_join_refused("a transfer budget requires two different connections"))
    columns = ", ".join(_qident(c) for c in right_cols) if right_cols else "*"
    right_read = right_sql or f"SELECT {columns} FROM {_qident(right_table or '')}"
    blocked = security_pre(right_conn_id, label, right_read)
    if blocked is not None:
        return meter.finish(blocked)
    try:
        with (closing(open_connection_for(left_conn_id)) as left_conn,
              closing(open_connection_for(right_conn_id)) as right_conn):
            driver_limit = _MAX_OUT_ROWS
            if budget is not None:
                rows, keys = _count_source(left_conn, left_sql, meter, left_key, side="left")
                batches = (keys + _KEY_CHUNK - 1) // _KEY_CHUNK
                meter.preflight(rows, keys, batches)
                if rows > _MAX_OUT_ROWS:
                    raise TransferRefused(f"driver exceeds the {_MAX_OUT_ROWS:,} row read limit")
                driver_limit = rows  # growth must not spend the rows reserved for the other leg
                if keys:
                    if meter.right_bound is None:
                        source = _lookup_source(right_conn, _qident(right_table or ""), right_sql, right_cols, right_key)
                        meter.right_bound, = _count_source(right_conn, source, meter)
                    meter.preflight(rows + meter.right_bound, keys, batches)
                # Scalar probes can be slow. Recheck both workspace grants
                # before moving the driver or disclosing any keys.
                require_visible(left_conn_id)
                require_visible(right_conn_id)
            left = _read(left_conn, "__remote_join_left__", left_sql, driver_limit, meter, "left")
            require_visible(left_conn_id)
            require_visible(right_conn_id)
            joined = _join(left, left_key, right_conn, right_key, right_table, right_sql, right_cols,
                           how, reconcile, _KEY_CHUNK, _MAX_RIGHT_ROWS, _MAX_OUT_ROWS, meter)
    except TransferRefused as exc:
        joined = _join_refused(str(exc))
    read = (f"{left_sql.rstrip().rstrip(';')}\n"
            f"-- joined ({how}) on {left_key} = {right_key} to {right_conn_id}: {right_read}")
    safe = security_post(left_conn_id, label, read, joined, (time.monotonic() - started) * 1000,
                         also_read=[right_conn_id])
    require_visible(left_conn_id)
    require_visible(right_conn_id)
    return meter.finish(safe)

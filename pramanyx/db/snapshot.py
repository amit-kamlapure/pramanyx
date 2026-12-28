"""Data-version tokens for snapshot-pinned receipts (the DuckLake +1, spike).

A finding is computed against the data *as it was* at one instant. Today the Finding
Dossier pins the SQL + a frozen copy of the result cells, but not the DATA VERSION it
ran against — so when re-validate re-runs the SQL later and the number differs, it can't
tell "the finding was mis-derived" from "the data simply moved underneath it".

This module stamps a ``data_version`` token at emit so that gap closes:

  • native  — when the connection's storage is version-aware (DuckLake snapshot id, or a
    warehouse's time-travel token), that id IS the version. Exact, and pairs with an
    ``AT (VERSION => n)`` reproduction. ``_native_snapshot`` is the forward-compat seam;
    it checks every input against the same catalog.
  • fingerprint — the portable fallback that works on a plain DuckDB file TODAY: a cheap
    per-table signature over just the finding's tables. It moves when rows are appended,
    deleted, or the table is reloaded — the dominant real-world "data moved" cases. (A
    strict content hash would also catch equal-size in-place edits; the native snapshot
    id catches everything. The fingerprint trades that for being free + dialect-portable.)

Either way the receipt carries a token, and re-validate compares pinned-vs-current to
report ``data_moved`` honestly. Mixed inputs carry a detect-only token. Counts can miss in-place edits.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable, Optional


def snapshot_receipts_enabled() -> bool:
    """Always True — findings pin to a data-version token at emit.

    Hardwired by flag endgame Wave 2 (2026-08-06). The exit was settled without a
    grid on 2026-07-31 (receipt `2dee7a36c03f`): the probe is one metadata
    COUNT(*) per finding table, measured median ~0.2ms against E1's 5ms bar, and
    the emit fails open (a probe that cannot run yields None, never blocking).
    The function survives as the single consult point so call sites keep one
    name; a future cost concern re-argues here, not via a flag."""
    return True


def _meta_row(conn: Any, sql: str) -> Optional[tuple]:
    """Run a tiny metadata query off the audit path; return the first row or None. Fail-open.

    The statement is DuckDB's dialect. A connection with no raw path runs it through its door,
    declared so: on a native engine it was sent as written, `"t"` read as a string literal, the
    signature came back None, and revalidation's `data_moved` never fired there (GM-1)."""
    try:
        _cols, rows, _types = conn.raw_execute(sql)     # bypasses validation/security (metadata)
        return tuple(rows[0]) if rows else None
    except Exception:
        try:
            res = conn.execute("__snapshot__", sql, sql_dialect="duckdb", internal=True)      # internal id → skips audit
            return tuple(res.rows[0]) if getattr(res, "rows", None) else None
        except Exception:
            return None


def _quote(table: str) -> str:
    """Quote a (possibly schema-qualified) table name for safe interpolation."""
    return ".".join('"' + p.strip().strip('"').replace('"', '""') + '"'
                    for p in str(table).split(".") if p.strip())


def _table_signature(conn: Any, table: str) -> Optional[str]:
    """Cheap per-table signature — row count today (moves on append/delete/reload). Returns
    ``"<table>=<count>"`` or None when the table can't be probed (fail-open, never raises)."""
    row = _meta_row(conn, f"SELECT COUNT(*) FROM {_quote(table)}")
    return f"{table}={row[0]}" if row else None


def _ducklake_catalog(conn: Any) -> Optional[str]:
    """The name of an attached DuckLake catalog on this connection, or None. DuckLake keeps its
    tables in a versioned catalog that shows up as ``type = 'ducklake'`` in duckdb_databases()."""
    row = _meta_row(conn, "SELECT database_name FROM duckdb_databases() WHERE type = 'ducklake' LIMIT 1")
    return str(row[0]) if row else None


def _native_snapshot(conn: Any) -> Optional[str]:
    """The EXACT data version when the connection's storage is version-aware: the current
    DuckLake snapshot id as ``dl:<catalog>:<id>``. None on a plain DuckDB file — callers fall
    back to the fingerprint. This is the seam a warehouse time-travel token would also fill."""
    cat = _ducklake_catalog(conn)
    if not cat:
        return None
    row = _meta_row(conn, f"SELECT max(snapshot_id) FROM ducklake_snapshots({_literal(cat)})")
    return f"dl:{cat}:{row[0]}" if row and row[0] is not None else None


def native_snapshot_token(conn: Any) -> Optional[str]:
    """Read the native token before a query, without a fingerprint fallback."""
    return _native_snapshot(conn)


def native_version_id(token: Optional[str]) -> Optional[int]:
    """Accept only complete DuckLake tokens."""
    match = re.fullmatch(r"dl:([^:]+):([0-9]{1,19})", token or "")
    return int(match[2]) if match else None


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _covers(conn: Any, catalog: str, tables: Iterable[str]) -> bool:
    """Require physical tables in the same DuckLake. Reject ambiguous names and views."""
    names = set(tables)
    if not names:
        return False
    for name in names:
        parts = [part.strip().strip('"') for part in name.split(".")]
        if len(parts) > 3 or not all(parts):
            return False
        if len(parts) == 3 and parts[0].casefold() != catalog.casefold():
            return False
        # Require a unique match when a name omits its catalog/schema. This also
        # excludes a temp table or view shadowing an otherwise replayable name.
        where = f"lower(object_name)=lower({_literal(parts[-1])})"
        if len(parts) >= 2:
            where += f" AND lower(schema_name)=lower({_literal(parts[-2])})"
        if len(parts) == 3:
            where += f" AND database_name={_literal(catalog)}"
        match = _meta_row(conn, f"""
            SELECT count(*), count(*) FILTER (WHERE physical AND database_name={_literal(catalog)})
            FROM (
                SELECT database_name, schema_name, table_name AS object_name, true AS physical FROM duckdb_tables()
                UNION ALL
                SELECT database_name, schema_name, view_name AS object_name, false AS physical FROM duckdb_views()
            ) AS objects WHERE {where}
        """)
        if not match or tuple(map(str, match)) != ("1", "1"):
            return False
    return True


def snapshot_status(conn: Any, token: str, tables: Iterable[str]) -> str:
    """Check retention separately from catalog ownership and lack of metadata."""
    vid = native_version_id(token)
    if vid is None:
        return "unavailable"
    catalog = _ducklake_catalog(conn)
    if not catalog or token.split(":")[1] != catalog:
        return "unavailable"
    row = _meta_row(conn, f"SELECT count(*) FROM ducklake_snapshots({_literal(catalog)}) WHERE snapshot_id={vid}")
    if not row:
        return "unavailable"
    if str(row[0]) == "0":
        return "expired"
    return "pinned" if _covers(conn, catalog, tables) else "mixed"


def data_version(conn: Any, tables: Iterable[str]) -> Optional[str]:
    """A token identifying the data ``tables`` held when called — the EXACT native snapshot id
    (``dl:…``) if the storage is version-aware, else a portable fingerprint (``fp:…``) over the
    finding's tables. ``None`` when any table cannot be probed (fail-open). Deterministic per dataset.

    All or nothing (GM-4): a table whose count could not be read was left out of the fingerprint, which then
    stood for the other tables alone — the same token as a finding over those tables only. When the left-out
    table's data moved, revalidation compared equal tokens and told the reader the finding was mis-derived.
    A version that cannot cover every table is no version, and the callers say so."""
    names = sorted({str(x) for x in (tables or [])})
    if not names:
        return None
    native = _native_snapshot(conn)
    if native and _covers(conn, native.split(":")[1], names):
        return native
    sigs: list[str] = []
    for t in names:
        sig = _table_signature(conn, t)
        if sig is None:
            return None
        sigs.append(sig)
    if not sigs:
        return None
    if native:
        sigs.append(native)
    return ("mixed:" if native else "fp:") + hashlib.sha256("|".join(sigs).encode()).hexdigest()[:16]


def as_of_supported(conn: Any) -> bool:
    """True when ``conn`` can reproduce a query AT a past version (DuckLake time-travel). False
    on a plain DuckDB file — re-validate then disambiguates via the fingerprint comparison
    instead of an exact AT-VERSION reproduction."""
    return _ducklake_catalog(conn) is not None


def execute_as_of(conn: Any, sql: str, version: int) -> Any:
    """Reproduce a query AS IT WOULD HAVE RUN at a past DuckLake snapshot, by pinning every
    table to ``AT (VERSION => version)`` (sqlglot rewrite). Returns the QueryResult, or None on
    failure. Requires :func:`as_of_supported`; pins ALL tables, so mixed-catalog queries (a
    DuckLake table joined to a non-versioned one) aren't supported — caller falls back."""
    try:
        import sqlglot
        from sqlglot import exp
        from sqlglot.optimizer.scope import traverse_scope
        statements = sqlglot.parse(sql, read="duckdb")
        if len(statements) != 1 or not isinstance(statements[0], exp.Query):
            return None
        tree = statements[0]
        sources = [source for scope in traverse_scope(tree)
                   for _, source in scope.selected_sources.values() if isinstance(source, exp.Table)]
        if any(not isinstance(t.this, exp.Identifier) or t.args.get("when") for t in tree.find_all(exp.Table)):
            return None
        names = [".".join(part.name for part in t.parts) for t in sources]
        catalog = _ducklake_catalog(conn)
        if not catalog or snapshot_status(conn, f"dl:{catalog}:{version}", names) != "pinned":
            return None
        # DuckDB time-travel parses into Table.args["when"] (a HistoricalData AT/VERSION node).
        when = sqlglot.parse_one(
            f"SELECT 1 FROM _t AT (VERSION => {int(version)})", read="duckdb"
        ).find(exp.Table).args["when"]
        pinned = 0
        for tbl in sources:
            tbl.set("when", when.copy())
            pinned += 1
        if not pinned:
            return None
        return conn.execute("__asof__", tree.sql(dialect="duckdb"))
    except PermissionError:
        raise
    except Exception:
        return None

"""Short-lived source consistency for a single approved metric comparison."""

from contextlib import contextmanager

from pramanyx.db.connection import DuckDBConnection, PostgresConnection, duckdb_is_local


class ComparisonInterrupted(RuntimeError):
    """Discard all figures if the source session or its transaction was lost."""


def _tables(statements, dialect):
    """Only claim coverage for ordinary relations in the selected database."""
    import sqlglot
    from sqlglot import exp

    tables = set()
    for statement in statements:
        query = sqlglot.parse_one(statement, read=dialect)
        sources = list(query.find_all(exp.Table))
        if not sources:
            return set()
        for table in sources:
            if table.catalog or not isinstance(table.this, exp.Identifier):
                return set()
            tables.add((table.db, table.name))
    return tables


def _native_tables(db, statements):
    tables = _tables(statements, db.dialect)
    if not tables:
        return False
    if db.dialect == "postgres":
        from psycopg2.sql import Identifier

        with db._conn.cursor() as cur:
            for schema, name in tables:
                ref = Identifier(*([schema, name] if schema else [name])).as_string(db._conn)
                cur.execute(
                    """
                    SELECT relkind = 'r' AND NOT relhassubclass FROM pg_catalog.pg_class
                    WHERE oid = pg_catalog.to_regclass(%s)
                """,
                    (ref,),
                )
                if cur.fetchone() != (True,):
                    return False
    else:
        for schema, name in tables:
            row = db._conn.execute(
                """
                SELECT count(*) FROM duckdb_tables()
                WHERE database_name = current_database() AND NOT temporary
                  AND schema_name = coalesce(nullif(?, ''), current_schema()) AND table_name = ?
            """,
                [schema, name],
            ).fetchone()
            if row != (1,):
                return False
    return True


def _file_version(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _postgres_snapshot(cur):
    # Capture the server's visibility boundary, never a row count or wall clock.
    cur.execute("""
        SELECT pg_catalog.txid_current_snapshot()::text,
               current_setting('transaction_isolation'), current_setting('transaction_read_only')
    """)
    snapshot, isolation, read_only = cur.fetchone()
    if not snapshot or isolation != "repeatable read" or read_only != "on":
        raise ComparisonInterrupted()
    return snapshot


class ComparisonSnapshot:
    def __init__(self):
        self.mode = "unverified"
        self.statements = []

    @contextmanager
    def transaction(self, db):
        postgres = type(db) is PostgresConnection
        local = type(db) is DuckDBConnection and duckdb_is_local(db._path)
        if not postgres and not local:
            yield
            return

        handle = db._conn
        try:
            if postgres:
                from psycopg2.extensions import TRANSACTION_STATUS_IDLE, TRANSACTION_STATUS_INTRANS

                if not handle.autocommit or handle.get_transaction_status() != TRANSACTION_STATUS_IDLE:
                    raise ComparisonInterrupted()
                with handle.cursor() as cur:
                    cur.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    snapshot = _postgres_snapshot(cur)
            else:
                version = _file_version(db._path)
                # An idle pooled reader can still address a previously replaced file.
                if getattr(db, "_comparison_file_version", version) != version:
                    raise ComparisonInterrupted()
                db._comparison_file_version = version
                handle.execute("BEGIN TRANSACTION READ ONLY")
                transaction = handle.execute("SELECT current_transaction_id()").fetchone()
        except Exception as exc:
            db._engine_lost = True
            raise ComparisonInterrupted() from exc

        try:
            yield
            if db._conn is not handle:
                raise ComparisonInterrupted()
            if _native_tables(db, self.statements):
                self.mode = "postgres_repeatable_read" if postgres else "duckdb_transaction"
        finally:
            try:
                if db._conn is not handle:
                    raise ComparisonInterrupted()
                if postgres:
                    if handle.get_transaction_status() != TRANSACTION_STATUS_INTRANS:
                        raise ComparisonInterrupted()
                    with handle.cursor() as cur:
                        same = _postgres_snapshot(cur) == snapshot
                        cur.execute("ROLLBACK")
                        if not same:
                            raise ComparisonInterrupted()
                else:
                    same = handle.execute("SELECT current_transaction_id()").fetchone() == transaction
                    handle.rollback()
                    if not same or _file_version(db._path) != version:
                        raise ComparisonInterrupted()
            except Exception as exc:
                # Never return an interrupted transaction or replaced file to the pool.
                db._engine_lost = True
                raise ComparisonInterrupted() from exc

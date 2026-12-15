"""A statement's tables are parsed once per process (2026-12-15: the Memory page parsed 2,569 statements, 1,427
distinct, on every visit — 3.9 s of its 6.4 s)."""
from __future__ import annotations

from pramanyx.sql import tables as T


def test_a_statement_is_parsed_once_and_each_caller_gets_its_own_set(monkeypatch):
    T._extract_tables_once.cache_clear()
    parsed = []
    real = T._extract_tables
    monkeypatch.setattr(T, "_extract_tables", lambda sql, dialect=None: parsed.append(sql) or real(sql, dialect))
    sql = "WITH x AS (SELECT * FROM orders) SELECT * FROM x JOIN users ON users.id = x.user_id"
    a = T.extract_tables(sql)
    a.add(T.TableRef("mutated", None, None))          # one caller changing its answer…
    b = T.extract_tables(sql)
    assert {t.table for t in b} == {"orders", "users"}  # …changes no one else's
    assert parsed == [sql]
    assert T.extract_tables(sql, "bigquery") == b and parsed == [sql, sql]   # the dialect is part of the key


def test_unparseable_sql_is_still_the_empty_set():
    assert T.extract_tables("SELECT FROM WHERE (((") == set()

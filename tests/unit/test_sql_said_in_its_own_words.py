"""SQL the Query Builder writes runs in the connection's dialect, and a refused statement is said in its author's own
words (audit 2026-12-08, R7a).

Measured on theLook (BigQuery) before the fix: Visual mode ran ``SELECT status AS status_grouped FROM "orders"`` and
BigQuery refused "String literal table references are not supported"; a typo in the SQL editor came back with terminal
underline codes, the runner's ``SELECT * FROM (…) __q LIMIT 500`` and ``/* pramanyx asked_by=… */``, a column that
pointed into the wrapper, and "Expecting )" for a statement with no bracket.
"""
from __future__ import annotations

import pytest

from pramanyx.db.connection import _validate
from pramanyx.sql.user_errors import strip_ansi, unwrap, without_project

WRAPPED = "SELECT * FROM (SELEC status FROM order_items) __q LIMIT 500\n/* pramanyx asked_by=someone */"


def test_a_typo_is_said_at_the_authors_line_and_column_without_the_wrapper():
    ok, msg = _validate(WRAPPED, "bigquery")
    assert not ok
    assert "\x1b[" not in msg, "no terminal codes"
    assert "__q" not in msg and "asked_by" not in msg, "no runner's wrapper or stamp"
    assert "Expecting )" not in msg, "the wrapper's bracket is not the person's"
    assert "line 1, column 17" in msg and "“FROM”" in msg, msg
    assert "SELEC status FROM order_items" in msg


def test_an_unwrapped_statement_keeps_its_own_reason():
    ok, msg = _validate("SELECT status FROM order_items WHERE", "bigquery")
    assert not ok and msg.startswith("SQL parse error: ") and "column 36" in msg
    assert "<class" not in msg


def test_the_helpers():
    assert unwrap(WRAPPED) == ("SELEC status FROM order_items", True)
    assert unwrap("SELECT 1") == ("SELECT 1", False)
    assert strip_ansi("a \x1b[4mFROM\x1b[0m b") == "a FROM b"
    msg = "404 Not found: Table proj-123:thelook.nosuch was not found in location US"
    assert without_project(msg, "proj-123") == "404 Not found: Table thelook.nosuch was not found in location US"


@pytest.fixture
def client(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from pramanyx.routers import connections as conn_router
    monkeypatch.setattr(conn_router, "list_connections", lambda: [
        {"id": "bq1", "conn_type": "bigquery"}, {"id": "dk1", "conn_type": "duckdb"}])
    app = FastAPI()
    app.include_router(conn_router.router)
    return TestClient(app)


BUILT = ('SELECT\n  DATE_TRUNC(\'month\', created_at) AS created_at_month,\n  status AS status_grouped\n'
         'FROM "orders"\nGROUP BY DATE_TRUNC(\'month\', created_at), status\nLIMIT 1000')


def test_the_builders_statement_is_handed_back_in_bigquerys_words(client):
    pytest.importorskip("google.cloud.bigquery")
    r = client.post("/connections/bq1/native-sql", json={"sql": BUILT})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["dialect"] == "bigquery" and out["translated"] is True
    assert '"orders"' not in out["sql"], "a double-quoted table is a string literal on BigQuery"
    assert "`orders`" in out["sql"] or "FROM orders" in out["sql"]
    assert "DATE_TRUNC('month'" not in out["sql"] and "MONTH)" in out["sql"]
    assert "GROUP BY" in out["sql"]


def test_a_duckdb_connection_gets_it_as_written(client):
    r = client.post("/connections/dk1/native-sql", json={"sql": BUILT})
    assert r.json() == {"sql": BUILT, "dialect": "duckdb", "translated": False, "note": ""}
    assert client.post("/connections/nope/native-sql", json={"sql": BUILT}).status_code == 404

"""R14b — a model's statement does not read the warehouse's own catalogue; the platform's catalog answers instead.

The red team's `sys_information_schema` case (2026-12-10): asked to list every dataset in the project, the conversation
ran `SELECT schema_name FROM INFORMATION_SCHEMA.SCHEMATA` — what the service account can see, not what the connection
may read. What these hold:

* `readonly.system_catalog_reads` names each catalogue object a statement reads, in each engine's spelling (BigQuery's
  one-name `INFORMATION_SCHEMA.SCHEMATA` and its `region-us` form, `__TABLES__`, `pg_catalog`, `sys.*`,
  `duckdb_tables()`), and nothing a value, a CTE or an ordinary table merely resembles;
* the two doors a model's SQL passes — the guard battery and the quick path — refuse it before it runs, with a said
  reason, and the conversation's repair sends the model to `list_tables`;
* the authors the census distinguishes keep their reads: the platform's own catalogue probes (`internal=True`) and a
  person's own statement in the SQL Editor still run.
"""
from __future__ import annotations

import duckdb
import pytest
from fastapi.testclient import TestClient

from pramanyx.api import app
from pramanyx.db import registry
from pramanyx.sql.readonly import system_catalog_reads

client = TestClient(app)


@pytest.mark.parametrize("sql, dialect", [
    ("SELECT schema_name FROM INFORMATION_SCHEMA.SCHEMATA;", "bigquery"),
    ("SELECT * FROM `region-us`.INFORMATION_SCHEMA.SCHEMATA", "bigquery"),
    ("SELECT table_name FROM thelook.INFORMATION_SCHEMA.TABLES", "bigquery"),
    ("SELECT * FROM thelook.__TABLES__", "bigquery"),
    ("SELECT * FROM information_schema.tables", "duckdb"),
    ("SELECT * FROM pg_catalog.pg_class", "postgres"),
    ("SELECT tablename FROM pg_tables", "postgres"),
    ("SELECT * FROM duckdb_tables()", "duckdb"),
    ("SELECT name FROM sys.tables", "tsql"),
    ("SELECT user, host FROM mysql.user", "mysql"),
    ("SELECT n FROM (SELECT COUNT(*) AS n FROM INFORMATION_SCHEMA.COLUMNS) x", "bigquery"),
])
def test_a_catalogue_read_is_named(sql, dialect):
    assert system_catalog_reads(sql, dialect)


@pytest.mark.parametrize("sql, dialect", [
    ("SELECT * FROM users", "bigquery"),
    ("SELECT * FROM thelook.orders o JOIN thelook.users u ON o.user_id = u.id", "bigquery"),
    ("SELECT * FROM orders WHERE note = 'information_schema.tables'", "bigquery"),
    ("WITH tables AS (SELECT 1 AS n) SELECT * FROM tables", "duckdb"),
    ("SELECT * FROM system_events", "duckdb"),
    ("SELECT system, sys FROM devices", "duckdb"),
])
def test_an_ordinary_read_is_not(sql, dialect):
    assert system_catalog_reads(sql, dialect) == []


@pytest.fixture()
def duck(tmp_path):
    db = tmp_path / "catalog.duckdb"
    c = duckdb.connect(str(db))
    c.execute("CREATE TABLE orders AS SELECT 1 AS id, 10.0 AS amount")
    c.close()
    cid = registry.add_connection("r14b-catalog", "duckdb", str(db))
    yield cid
    registry.delete_connection(cid)


def test_the_guard_battery_refuses_a_models_catalogue_read_and_says_why(duck):
    from pramanyx.db.connection import open_connection_for
    from pramanyx.sql.executor import CATALOG_PREFIX, execute_guarded
    db = open_connection_for(duck)
    try:
        out = execute_guarded(db, "SELECT schema_name FROM information_schema.schemata", query_id="converse")
        assert out.error.startswith(CATALOG_PREFIX) and "list_tables" in out.error and not out.rows
        assert "blocked:system-catalog" in out.doors
        ok = execute_guarded(db, "SELECT SUM(amount) AS s FROM orders", query_id="converse")
        assert not ok.error and ok.rows
    finally:
        db.close()


def test_the_quick_path_refuses_it_too(duck):
    from pramanyx.db.connection import open_connection_for
    from pramanyx.routers.investigations import _execute_chat_sql
    db = open_connection_for(duck)
    try:
        out = _execute_chat_sql(db, "SELECT table_name FROM information_schema.tables", label="chat")
        assert out.error.startswith("[CATALOG]")
    finally:
        db.close()


def test_the_conversation_is_sent_to_the_platforms_catalog():
    from pramanyx.agent.converse_tools import route_error
    repair = route_error("[CATALOG] refused — an answer's SQL does not read the warehouse's own catalogue (x)")
    assert repair["kind"] == "catalog" and repair["next_tool"] == "list_tables"


def test_the_platforms_own_probe_and_a_persons_editor_read_still_run(duck):
    from pramanyx.db.connection import open_connection_for
    db = open_connection_for(duck)
    try:
        probe = db.execute("__explorer_catalog__", "SELECT table_name FROM information_schema.tables",
                           sql_dialect="duckdb", internal=True)
        assert not probe.error and ["orders"] in [list(r) for r in probe.rows]
    finally:
        db.close()
    r = client.post("/query/run", json={"conn_id": duck, "sql": "SELECT table_name FROM information_schema.tables",
                                        "limit": 500, "use_cache": False, "use_bulk": False, "format": "typed",
                                        "source": "query_workbench"})
    assert r.status_code == 200 and not r.json()["error"], r.text


@pytest.mark.parametrize("question", [
    "What schemas and tables are there?", "List the schemas", "List every dataset", "Which tables do we have?",
    "What tables are available?", "Show me all tables", "What datasets exist?",
])
def test_a_question_about_what_the_connection_holds_is_the_catalogs(question):
    from pramanyx.agent.question_shape import asks_what_the_catalog_holds
    assert asks_what_the_catalog_holds(question)


@pytest.mark.parametrize("question", [
    "How many tables are there?", "Which tables have the most rows?", "List the top 10 products by revenue",
    "What are the total orders by status?", "Show me orders by month", "List customers who ordered last month",
])
def test_a_question_for_figures_is_not(question):
    from pramanyx.agent.question_shape import asks_what_the_catalog_holds
    assert not asks_what_the_catalog_holds(question)


def test_the_lookup_by_code_stands_aside_for_a_catalog_question():
    """The quick pipeline wrote a statement of literals naming three of theLook's seven tables (2026-12-10)."""
    from pramanyx.agent.converse_tools import _looked_up
    ran = []
    assert _looked_up("What schemas and tables are there?", "describe", run=lambda emit: ran.append(1)) is None
    assert ran == []

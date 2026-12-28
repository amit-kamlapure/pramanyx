"""A correction before the saved key must never produce a false caught-up total."""

import json
import sqlite3
from contextlib import contextmanager, closing

import duckdb
import pytest
from pramanyx.pipeline import incremental as inc


@pytest.fixture
def orders(monkeypatch, tmp_path):
    @contextmanager
    def store():
        with closing(sqlite3.connect(tmp_path / "checkpoint")) as conn, conn:
            yield conn

    with store() as conn:
        conn.executescript("""
        CREATE TABLE incremental_attempts(owner TEXT,id TEXT,revision INTEGER,receipt TEXT,output TEXT);
        CREATE TABLE incremental_values(owner TEXT,id TEXT,entity TEXT,amount TEXT,PRIMARY KEY(owner,id,entity));
        """)
    monkeypatch.setattr(inc, "_store", store)
    monkeypatch.setattr(
        inc, "read_source", lambda db, cid, sql, limit: db.execute(sql).fetchmany(limit)
    )
    with duckdb.connect(":memory:") as db:
        db.execute(
            "CREATE TABLE orders AS SELECT * FROM (VALUES(1,10),(2,20)) t(id,amount)"
        )

        def step(mode, saved=None, size=10):
            state = dict(
                saved
                or dict(
                    id=mode,
                    mode=mode,
                    table="orders",
                    key="id",
                    measure="amount",
                    revision=0,
                    processed=0,
                    batches=0,
                    cursor=None,
                    target=None,
                    total="0",
                )
            )
            batch = inc.PipelineBatch(revision=state["revision"], size=size)
            output = inc._page(db, "demo", state, batch, "viewer")
            with store() as conn:
                if mode == "snapshot" and output:
                    output = inc.cdc.apply(conn, "viewer", state, output)
                state["revision"] += 1
                conn.execute(
                    "INSERT INTO incremental_attempts VALUES (?,?,?,?,?)",
                    ("viewer", mode, state["revision"], "{}", json.dumps(output)),
                )
            return json.loads(json.dumps(state))

        yield db, step


def test_edit_and_tail(orders):
    db, step = orders
    append = step("append", step("append", size=1))
    snapshot = step("snapshot")
    assert append["total"] == snapshot["total"] == "30"
    db.execute("UPDATE orders SET amount=25 WHERE id=2")
    db.execute("INSERT INTO orders VALUES (3,5)")
    with pytest.raises(inc.Held, match="Previously read"):
        step("append", append)
    assert append["total"] == "30"
    snapshot = step("snapshot", snapshot)
    assert snapshot["total"] == "40"
    assert step("snapshot", snapshot)["total"] == "40"
    db.execute("DELETE FROM orders WHERE id=1")
    assert step("snapshot", snapshot)["total"] == "30"


def test_same_total_is_not_enough(orders):
    db, step = orders
    saved = step("append")
    saved = step("append", saved)
    db.execute("UPDATE orders SET amount=30-amount")
    with pytest.raises(inc.Held, match="Previously read"):
        step("append", saved)


def test_multi_page(orders):
    db, step = orders
    db.execute("INSERT INTO orders SELECT i,1 FROM range(3,5010) t(i)")
    saved = None
    for _ in range(51):
        saved = step("append", saved, 100)
    assert step("append", saved)["total"] == "5037"
    db.execute("UPDATE orders SET amount=2 WHERE id=5001")
    with pytest.raises(inc.Held, match="Previously read"):
        step("append", saved)


def test_partial_snapshot(orders, monkeypatch):
    _, step = orders
    saved = step("snapshot")
    monkeypatch.setattr(inc, "read_source", lambda *args: [(1, 10, 2)])
    with pytest.raises(inc.Held, match="complete"):
        step("snapshot", saved)
    assert saved["total"] == "30"

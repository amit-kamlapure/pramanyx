"""The Catalog keeps what it read and does not wait on a catalog that will not answer (2026-12-15).

Measured live: every visit to the Catalog took 8.0 s. The tree asked every warehouse for its schemas afresh on each
visit (BigQuery 5.7 s and 7.5 s), beside a five-minute kept list the datasets strip already read; and a Google Sheets
connection whose grant had expired never answered, so each visit started a new read of it and waited the whole
`TREE_WAIT_SECONDS`. Kept, and with the dead catalog said rather than waited for, a repeat visit took 0.01 s.
"""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from pramanyx.routers import catalog as catalog_router
from pramanyx.routers import datasets as datasets_router

NEVER = threading.Event()


@pytest.fixture
def catalogs(monkeypatch):
    """A warehouse that answers, one that fails, one that never answers; how often each is asked."""
    import pramanyx.metastore as ms

    monkeypatch.setattr(ms, "set_catalog_schemas", lambda *a, **k: 0)
    monkeypatch.setattr(ms, "accessible_catalog_ids", lambda ws: None)
    monkeypatch.setattr("pramanyx.db.registry.list_connections", lambda *a, **k: [
        {"id": "wh", "name": "Warehouse", "conn_type": "bigquery", "builtin": False},
        {"id": "broken", "name": "Broken", "conn_type": "postgres", "builtin": False},
        {"id": "dead", "name": "Dead sheet", "conn_type": "gsheets", "builtin": False},
    ])
    monkeypatch.setattr("pramanyx.routers._shared.schemas_key", lambda conn_id: (conn_id, "t", "", "k"))
    asked = {"wh": 0, "broken": 0, "dead": 0}

    def read(conn_id, conn_type):
        asked[conn_id] += 1
        if conn_id == "dead":
            NEVER.wait(5)
            return None
        if conn_id == "broken":
            return None
        return [{"name": "thelook", "tables": [{"name": "orders", "row_count": 7}]}]

    monkeypatch.setattr(catalog_router, "quick_schemas", read)
    monkeypatch.setattr(catalog_router, "TREE_WAIT_SECONDS", 0.3)
    monkeypatch.setattr(catalog_router, "_reading", {})
    monkeypatch.setattr(catalog_router, "_last_read", {})
    monkeypatch.setattr(catalog_router, "_failed_at", {})
    monkeypatch.setattr(datasets_router, "_listed", {})
    NEVER.clear()
    yield asked
    NEVER.set()


def _tree() -> dict:
    return {e["conn_id"]: e for e in asyncio.run(catalog_router.get_catalog_tree())["sections"][0]["entries"]}


def test_a_warehouse_is_asked_once_and_the_tree_reads_what_was_kept(catalogs):
    first = _tree()
    for _ in range(3):
        again = _tree()
    assert catalogs["wh"] == 1                                         # the kept list, not BigQuery, each visit
    assert again["wh"]["read"] == "now" and again["wh"]["schemas"] == first["wh"]["schemas"]


def test_a_failed_catalog_is_said_and_not_asked_again_for_a_while(catalogs):
    for _ in range(3):
        tree = _tree()
    assert tree["broken"]["read"] == "failed"
    assert catalogs["broken"] == 1


def test_a_catalog_that_never_answers_costs_one_wait_not_one_per_visit(catalogs):
    _tree()                                                             # the first visit waits, once
    started = time.monotonic()
    tree = _tree()
    assert time.monotonic() - started < catalog_router.TREE_WAIT_SECONDS   # not waited for again
    assert tree["dead"]["read"] == "reading" and tree["dead"]["schemas"] == []
    assert catalogs["dead"] == 1


def test_forgetting_a_connections_schemas_asks_it_again(catalogs):
    from pramanyx.routers._shared import forget_schemas
    _tree()
    forget_schemas("wh")
    forget_schemas("broken")
    _tree()
    assert catalogs["wh"] == 2 and catalogs["broken"] == 2

"""Catalog type changes must survive rebuilding an upload from its active file."""
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.connectors.file.local_upload import LocalUploadConnection, evict_base
from pramanyx.control_plane import vending
from pramanyx.db import type_overrides
from pramanyx.db.pool import evict_conn
from pramanyx.db.registry import add_connection
from pramanyx.routers import connections


@pytest.fixture
def upload(tmp_path, monkeypatch):
    from pramanyx.semantic import vector_store

    monkeypatch.setattr(vending, "STORAGE_ROOT", tmp_path / "files")
    monkeypatch.setattr(type_overrides, "_OVERRIDES_FILE", tmp_path / "overrides.json")
    monkeypatch.setattr(vector_store, "delete_by_filter", lambda *_: 0)
    monkeypatch.setattr(connections, "_rearm_exploration_after_upload", lambda *_: False)
    key = add_connection("Private import", "local_upload", "local://")
    db = LocalUploadConnection(connection_id=key)
    for name, value in (("old.csv", 1), ("current.csv", 42)):
        path = tmp_path / name
        path.write_text(f"code,amount,note\n001,{value},private-text\n002,,other\n")
        db.ingest_file(path, table_name="orders", schema="sales", column_types={"code": "VARCHAR"})
    app = FastAPI()
    app.include_router(connections.router)
    client = TestClient(app)
    url = f"/connections/{key}/tables"

    def alter(target, column="amount", table="orders", schema="sales"):
        return client.post(f"{url}/{table}/alter-column", params={"schema": schema},
                           json={"column": column, "new_type": target})

    directory = db._upload_dir / "sales"
    try:
        yield SimpleNamespace(key=key, db=db, alter=alter, client=client, url=url,
                              active=directory / "current.csv.import.json",
                              old=directory / "old.csv.import.json")
    finally:
        client.close()
        db.close()
        evict_conn(key)
        evict_base(key)


def _reopen(key):
    evict_conn(key)
    evict_base(key)
    return LocalUploadConnection(connection_id=key)


def test_only_active_import_changes_and_cold_reload_keeps_revision(upload, tmp_path):
    u = upload
    old = u.old.read_bytes()
    original = json.loads(u.active.read_text())
    response = u.alter(" double ")
    assert response.status_code == 200, response.text
    assert response.json()["applied"] and not response.json()["override_only"]
    cold = _reopen(u.key)
    try:
        assert cold._describe_contract("sales", "orders") == {**original["schema_contract"], "amount": "DOUBLE"}
        assert cold._duckdb.execute("SELECT code, amount FROM sales.orders ORDER BY code").fetchall() == [
            ("001", 42.0), ("002", None)]
        changed = json.loads(u.active.read_text())
        assert changed["schema_contract"] == cold._describe_contract("sales", "orders")
        assert changed["column_types"] == {"code": "VARCHAR", "amount": "DOUBLE"}
        assert changed["created_at"] == original["created_at"]
        assert changed["schema_revision"] != original["schema_revision"]
        # A separate interpreter has neither the pooled handle nor the shared DuckDB base.
        env = dict(PYTHONPATH=str(Path(__file__).resolve().parents[2]), PYTHONNOUSERSITE="1",
                   HOME=str(tmp_path), TMPDIR=str(tmp_path), PRAMANYX_STATE_DIR=str(tmp_path / "state"),
                   PRAMANYX_UPLOAD_DIR=str(tmp_path / "files"), PRAMANYX_SKIP_DOTENV="1",
                   PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled")
        subprocess.run([sys.executable, "-B", "-c", """
import sys
def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind", "subprocess.Popen"}:
        raise PermissionError("Private upload restart")
sys.addaudithook(offline)
from contextlib import closing
from pramanyx.connectors.file.local_upload import LocalUploadConnection
with closing(LocalUploadConnection(connection_id=sys.argv[1])) as db:
    assert db.schema_revision("sales", "orders") == sys.argv[2]
    assert db._duckdb.execute("SELECT typeof(amount), max(amount) OVER () FROM sales.orders LIMIT 1").fetchone() == ("DOUBLE", 42.0)
""", u.key, changed["schema_revision"]], check=True, cwd=tmp_path, env=env, timeout=30)
        assert u.alter("DOUBLE").status_code == 200
        assert json.loads(u.active.read_text()) == changed
        assert u.alter("BIGINT").status_code == 200
        restored = json.loads(u.active.read_text())
        assert restored["schema_contract"] == original["schema_contract"]
        assert len({cfg["schema_revision"] for cfg in (original, changed, restored)}) == 3
        assert u.old.read_bytes() == old
        assert not type_overrides.get_table_overrides(u.key, "orders")
    finally:
        cold.close()


def test_invalid_change_never_saves_an_override_or_changes_data(upload):
    u = upload
    before = u.active.read_bytes(), u.old.read_bytes()
    for target, choices in [
        ("BIGINT", {"column": "missing"}), ("DOUBLE", {"schema": "absent"}),
        ("VARCHAR", {"table": "missing"}), ("BOGUS", {}), ("DOUBLE;", {}), ("DECIMAL(2,9)", {}),
        ("INTEGER", {"column": "note"}), ("DOUBLE", {"column": 'am"ount'}),
    ]:
        response = u.alter(target, **choices)
        assert 400 <= response.status_code < 500, response.text
        assert "private-text" not in response.text
        assert (u.active.read_bytes(), u.old.read_bytes()) == before
        assert not type_overrides._OVERRIDES_FILE.exists()
    assert not (u.active.parent.parent / "absent").exists()


def test_tombstoned_import_cannot_be_reactivated_by_alter(upload):
    u = upload
    data = u.active.parent / "current.csv"
    original = u.active.read_bytes(), data.read_bytes()
    u.db.delete_table("orders", "sales")
    # Simulate surviving files after a deletion. The marker still wins.
    u.active.write_bytes(original[0])
    data.write_bytes(original[1])
    assert u.alter("VARCHAR").status_code == 404
    assert u.active.read_bytes() == original[0]
    assert not type_overrides._OVERRIDES_FILE.exists()
    with closing(_reopen(u.key)) as cold:
        assert not cold._describe_contract("sales", "orders")


@pytest.mark.parametrize("failure", ["publish", "commit"])
def test_sidecar_publication_failure_rolls_back_live_table(upload, monkeypatch, failure):
    u = upload
    before = u.active.read_bytes(), u.old.read_bytes()
    replace = Path.replace
    reached = []

    def fail(path, target):
        if target == u.active:
            reached.append("publish")
            raise OSError("synthetic disk failure")
        return replace(path, target)

    with closing(_reopen(u.key)) as live:
        handle = live._duckdb

        class FailCommit:
            def __getattr__(self, name):
                return getattr(handle, name)

            def execute(self, sql, *args):
                if sql == "COMMIT":
                    assert u.active.read_bytes() != before[0]
                    reached.append("commit")
                    raise OSError("synthetic commit failure")
                return handle.execute(sql, *args)

        if failure == "publish":
            monkeypatch.setattr(Path, "replace", fail)
        else:
            monkeypatch.setattr(live, "_duckdb", FailCommit())
        with closing(LocalUploadConnection(connection_id=u.key)) as observer:
            monkeypatch.setattr(connections, "open_connection_for", lambda _: live)
            response = u.alter("VARCHAR")
            assert reached == [failure] and response.status_code == 500
            assert not type_overrides._OVERRIDES_FILE.exists()
            assert (u.active.read_bytes(), u.old.read_bytes()) == before
            assert observer._describe_contract("sales", "orders")["amount"] == "BIGINT"
    with closing(_reopen(u.key)) as cold:
        assert cold._duckdb.execute("SELECT max(amount) FROM sales.orders").fetchone() == (42,)


def test_decorated_number_round_trip_and_legacy_display_override(upload, tmp_path):
    u = upload
    path = tmp_path / "prices.csv"
    path.write_text("price\n$12\n$34\n$56\n$78\n")
    u.db.ingest_file(path, table_name="prices")
    type_overrides.set_override(u.key, "prices", "price", "DATE")
    assert u.alter("TEXT", "price", "prices", "main").status_code == 200
    with closing(_reopen(u.key)) as cold:
        assert cold._duckdb.execute("SELECT min(price) FROM prices").fetchone() == ("$12",)
        assert "price  VARCHAR" in cold.get_schema()
        revision = cold.schema_revision("main", "prices")
    assert u.alter("VARCHAR", "price", "prices", "main").status_code == 200
    assert u.db.schema_revision("main", "prices") == revision
    assert u.alter("INTEGER", "price", "prices", "main").status_code == 200
    with closing(_reopen(u.key)) as cold:
        assert cold._duckdb.execute("SELECT sum(price), count(price) FROM prices").fetchone() == (180, 4)
        assert cold._describe_contract("main", "prices") == {"price": "INTEGER"}
    columns = u.client.get(f"{u.url}/prices/columns").json()["columns"]
    assert columns == [{"name": "price", "type": "INTEGER"}]
    rich = u.client.get(f"/connections/{u.key}/schema/rich").json()
    prices = next(t for t in rich["tables"] if t["name"].split(".")[-1] == "prices")
    assert prices["columns"][0]["type"] == "INTEGER"
    assert type_overrides.get_override(u.key, "prices", "price") == "DATE"


def test_one_filename_multiple_tables_survive_restart_replacement_and_delete(upload):
    u = upload
    url = f"/connections/{u.key}/files"

    def put(table, amount):
        response = u.client.post(url, data={"table_name": table},
                                 files={"file": ("report.csv", f"amount\n{amount}\n", "text/csv")})
        assert response.status_code == 201, response.text
        assert response.json()["table_name"] == table
        return response.json()["filename"]

    def files():
        return {item["table_name"]: item for item in u.client.get(url).json()["files"]
                if item["schema"] == "main"}

    first = put("north", 10)
    second = put("south", 20)
    with closing(_reopen(u.key)) as cold:
        assert cold._duckdb.execute("SELECT north.amount, south.amount FROM north, south").fetchone() == (10, 20)
    assert first == "report.csv" and first != second
    assert {name: f["filename"] for name, f in files().items()} == {"north": first, "south": second}
    assert {f["source_file"] for f in files().values()} == {"report.csv"}
    assert put("south", 21) == second
    assert u.alter("VARCHAR", table="south", schema="main").status_code == 200
    result = u.client.post(url + "/bulk", files={"files": ("report.csv", "amount\n30\n", "text/csv")})
    assert result.status_code == 201 and result.json()["added"] == 1
    third = result.json()["results"][0]
    assert third["table_name"] == "report" and third["filename"] == files()["report"]["filename"]
    assert len({first, second, third["filename"]}) == 3
    with closing(_reopen(u.key)) as cold:
        rows = cold._duckdb.execute("SELECT north.amount, south.amount, report.amount FROM north, south, report")
        assert rows.fetchone() == (10, "21", 30)
    assert u.client.delete(f"{url}/{first}").status_code == 200
    assert put("south", 22) == second
    assert u.client.delete(f"{url}/{third['filename']}").status_code == 200
    assert list(files()) == ["south"]
    with closing(_reopen(u.key)) as cold:
        assert cold._duckdb.execute("SHOW TABLES FROM main").fetchall() == [("south",)]
        assert cold._describe_contract("sales", "orders")["amount"] == "BIGINT"
        assert cold._duckdb.execute("SELECT amount FROM south").fetchone() == (22,)

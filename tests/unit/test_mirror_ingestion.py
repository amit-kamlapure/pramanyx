"""Private synthetic mirrors and local ingestion. All storage requests stay in memory."""
from __future__ import annotations

import json
import os
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from pramanyx.connectors.api import base_sync
from pramanyx.connectors.api.stripe import StripeConnector
from pramanyx.connectors.file import local_upload as upload
from pramanyx.control_plane import object_store as store, vending


@pytest.fixture(autouse=True)
def private_roots(tmp_path, monkeypatch):
    monkeypatch.setattr(vending, "STORAGE_ROOT", tmp_path / "uploads")
    monkeypatch.setattr(vending, "current_org_id", lambda: "team")
    monkeypatch.setattr(base_sync, "_STATE_ROOT", tmp_path)
    monkeypatch.setattr(base_sync, "_SYNC_ROOT", tmp_path / "api_sync")
    monkeypatch.delenv(store.TOKEN_ENV, raising=False)


def mirror(objects="invoices"):
    return closing(StripeConnector(connection_id="mirror", meta={"objects": objects, "secret_key": "fixture"}))


def test_schema_and_samples_are_from_the_persistent_mirror_only():
    with mirror() as db:
        db._duckdb.execute("CREATE TABLE invoices AS SELECT 'original' AS label")
        db._duckdb.execute("ATTACH ':memory:' AS sibling")
        db._duckdb.execute("CREATE TABLE sibling.main.foreign_table AS SELECT 1 AS other")
        db._duckdb.execute("CREATE TEMP TABLE invoices AS SELECT 'temporary' AS label")
        schema = db.get_schema()
        assert "foreign_table" not in schema and "temporary" not in schema
        assert "original" in schema and schema.count("label") == 1


def test_narrowing_mirror_selection_only_hides_retired_collections():
    with mirror("customers,invoices") as db:
        db._fetch_page = lambda obj, **kw: ([{"id": obj, "label": obj + "value"}], None)
        assert db.sync_all() == {"customers": 1, "invoices": 1}
        db._duckdb.execute("CREATE TABLE checkpoint AS SELECT 2 AS n")
        db._duckdb.execute("CREATE SCHEMA history")
        db._duckdb.execute("CREATE TABLE history.customers AS SELECT 3 AS n")
    with mirror() as db:
        assert "customers" not in db.get_schema()
        assert set(db.catalog_table_names()) == {("main", "invoices"), ("main", "checkpoint"), ("history", "customers")}
    with mirror("customers") as db:
        assert "customersvalue" in db.get_schema()


def test_missing_empty_snapshot_has_no_freshness_even_if_a_temp_table_remains():
    with mirror() as db:
        db._fetch_page = lambda *a, **kw: ([], None)
        assert db.sync_object("invoices") == 0
        assert db.sync_status()["last_complete"]
        db._duckdb.execute("DROP TABLE invoices")
        db._duckdb.execute("CREATE TEMP TABLE invoices(id VARCHAR)")
        status = db.sync_status()
        assert status["synced_objects"] == []
        assert status["last_complete"] is status["last_sync"] is None


def test_nested_stripe_values_apply_the_same_secret_exclusion():
    with mirror() as db:
        row = {"id": "a", "client_secret": "omit1", "items": [{"client_secret": "omit2", "n": 4}],
               "metadata": {"nested": {"client_secret": "omit3", "note": "keep"}}}
        db._fetch_page = lambda *a, **kw: ([row], None)
        db.sync_object("invoices")
    with mirror() as db:
        items, metadata = db._duckdb.execute("SELECT items, metadata FROM invoices").fetchone()
        assert json.loads(items) == [{"n": 4}]
        assert json.loads(metadata) == {"nested": {"note": "keep"}}
        assert "omit" not in db.get_schema()


def test_ambiguous_flattened_keys_keep_previous_snapshot():
    with mirror() as db:
        db._fetch_page = lambda *a, **kw: ([{"id": "a", "net": 30}], None)
        db.sync_object("invoices")
        before = db.sync_status()["last_complete"]
        db._fetch_page = lambda *a, **kw: ([{"id": "b", "unit.cost": 1, "unit_cost": 2}], None)
        with pytest.raises(base_sync.MirrorSchemaError):
            db.sync_object("invoices")
        assert db.sync_status()["last_complete"] == before
        assert db._duckdb.execute("SELECT net FROM invoices").fetchall() == [("30",)]


@pytest.fixture
def blobs(monkeypatch):
    contents = {}
    def transport(request):
        path = request.url.path.lstrip("/")
        if request.method == "GET" and not path:
            prefix = request.url.params["prefix"]
            rows = [{"pathname": key, "url": "https://memory.invalid/" + key, "size": len(data)}
                    for key, data in contents.items() if key.startswith(prefix)]
            return httpx.Response(200, json={"blobs": rows, "hasMore": False})
        if request.method == "GET":
            if path.endswith("broken.csv"):
                return httpx.Response(503)
            return httpx.Response(200, content=contents[path])
        if request.method == "PUT":
            assert request.headers["x-vercel-blob-access"] == "private"
            contents[path] = request.content
        elif request.method == "POST":
            for url in json.loads(request.content)["urls"]:
                del contents[httpx.URL(url).path.lstrip("/")]
        else:
            pytest.fail("Unknown operation")
        return httpx.Response(200)

    monkeypatch.setattr(store, "available", lambda: True)
    monkeypatch.setattr(store, "_headers", lambda: {})
    monkeypatch.setattr(store, "_BLOB_API", "https://memory.invalid")
    monkeypatch.setattr(store, "_client", lambda: httpx.Client(transport=httpx.MockTransport(transport)))
    return contents


@pytest.mark.parametrize("cid", ["sales", ""])
def test_fast_listing_uses_the_vended_tenant_and_connection(blobs, cid):
    slot = cid or "default"
    blobs[f"uploads/team/{slot}/main/kept.csv"] = b"n\n1\n"
    blobs[f"uploads/{slot}/main/legacy.csv"] = b"n\n2\n"
    blobs[f"uploads/other/{slot}/main/foreign.csv"] = b"n\n3\n"
    assert upload.uploaded_tables(cid) == {"main": ["kept"]}
    with closing(upload.LocalUploadConnection(connection_id=cid)) as db:
        assert [item["table_name"] for item in db.list_files()] == ["kept"]


def test_prefix_neighbour_is_neither_downloaded_nor_deleted(blobs, tmp_path):
    sibling = "uploads/team/sales2/main/other.csv"
    blobs[sibling] = b"n\n3\n"
    prefix = "uploads/team/sales"
    assert store.mirror_up(tmp_path, prefix) == 0
    assert sibling in blobs
    assert store.mirror_down(tmp_path, prefix) == 0


def test_incomplete_download_keeps_previous_local_snapshot(blobs, tmp_path):
    root = tmp_path / "cold"
    root.mkdir()
    (root / "a.csv").write_bytes(b"amount\n30\n")
    blobs.update({"p/a.csv": b"total\n40\n", "p/broken.csv": b"n\n0\n"})
    with pytest.raises(httpx.HTTPStatusError):
        store.mirror_down(root, "p")
    assert (root / "a.csv").read_bytes() == b"amount\n30\n"


def test_same_size_replacement_reaches_a_cold_reader(blobs, tmp_path):
    src = tmp_path / "a.csv"
    src.write_bytes(b"n\n30\n")
    assert store.mirror_up(tmp_path, "p") == 1
    src.write_bytes(b"n\n40\n")
    assert store.mirror_up(tmp_path, "p") == 1
    assert store.mirror_up(tmp_path, "p") == 0
    assert blobs["p/a.csv"] == b"n\n40\n"


@pytest.mark.parametrize("drop", ["table", "schema"])
def test_surviving_file_stays_hidden_from_file_and_schema_lists(tmp_path, drop):
    source = tmp_path / "orders.csv"
    source.write_text("amount\n30\n")
    with closing(upload.LocalUploadConnection(connection_id="files")) as db:
        db.ingest_file(source, schema="sales")
        db.ingest_file(source, schema="keep")
        if drop == "table":
            db.delete_table("orders", schema="sales")
        else:
            db.drop_schema("sales")
        directory = db._upload_dir / "sales"
        directory.mkdir(exist_ok=True)
        (directory / source.name).write_bytes(source.read_bytes())
    with closing(upload.LocalUploadConnection(connection_id="files")) as db:
        assert upload.uploaded_tables("files") == {"keep": ["orders"]}
        assert [item["schema"] for item in db.list_files()] == ["keep"]
        assert ("sales" in db.list_schemas()) == (drop == "table")


def test_transcode_cache_distinguishes_equal_size_replacements(tmp_path):
    path = tmp_path / "items.csv"
    path.write_bytes("n\ncafé\n".encode("cp1252"))
    stamp = path.stat().st_mtime_ns
    first = upload._transcode_to_utf8(path)
    assert "café" in first.read_text()
    replacement = tmp_path / "next.csv"
    replacement.write_bytes("n\nthé!\n".encode("cp1252"))
    os.utime(replacement, ns=(stamp, stamp))
    replacement.replace(path)
    assert "thé!" in upload._transcode_to_utf8(path).read_text()


def test_cold_open_failure_cannot_delete_unseen_objects_on_local_mutation(tmp_path, blobs):
    key = "uploads/team/files/main/broken.csv"
    blobs[key] = b"n\n8\n"
    src = tmp_path / "new.csv"
    src.write_text("amount\n30\n")
    with closing(upload.LocalUploadConnection(connection_id="files")) as db:
        db.ingest_file(src)
        assert db._duckdb.execute("SELECT amount FROM new").fetchone() == (30,)
    assert key in blobs


def test_renamed_file_replay_reopens_the_last_published_schema(tmp_path):
    old, new = tmp_path / "z.csv", tmp_path / "a.csv"
    old.write_text("id,amount\n1,10\n2,20\n")
    new.write_text("id,total\n1,15\n3,25\n")
    with closing(upload.LocalUploadConnection(connection_id="files")) as db:
        db.ingest_file(old, table_name="orders")
        for _ in range(2):
            db.ingest_file(new, table_name="orders")
    upload.evict_base("files")
    with closing(upload.LocalUploadConnection(connection_id="files")) as db:
        assert upload.uploaded_tables("files") == {"main": ["orders"]}
        assert db._duckdb.execute("SELECT sum(total), count(DISTINCT id) FROM orders").fetchone() == (40, 2)
        assert {item["filename"] for item in db.list_files()} == {"a.csv", "z.csv"}
        db.delete_file(old.name)
    upload.evict_base("files")
    with closing(upload.LocalUploadConnection(connection_id="files")) as db:
        assert db._duckdb.execute("SELECT sum(total) FROM orders").fetchone() == (40,)


def test_sidecar_cannot_be_published_or_deleted_as_data(tmp_path):
    data = tmp_path / "sales.csv"
    data.write_text("amount\n30\n")
    incoming = tmp_path / "sales.csv.import.json"
    incoming.write_text('{"table_name":"other"}')
    with closing(upload.LocalUploadConnection(connection_id="files")) as db:
        db.ingest_file(data, table_name="orders")
        contract = db._upload_dir / "main" / incoming.name
        original = contract.read_bytes()
        with pytest.raises(ValueError):
            db.ingest_file(incoming)
        db.delete_file(incoming.name)
        assert contract.read_bytes() == original
        assert upload.uploaded_tables("files") == {"main": ["orders"]}


def test_independent_file_handles_keep_each_others_tombstones(tmp_path):
    files = [tmp_path / f"{name}.csv" for name in ("orders", "invoices")]
    with closing(upload.LocalUploadConnection(connection_id="files")) as first:
        for path in files:
            path.write_text("n\n1\n")
            first.ingest_file(path)
        with closing(upload.LocalUploadConnection(connection_id="files")) as second:
            first.delete_file("orders.csv")
            second.delete_table("invoices")
        for path in files:
            (first._upload_dir / "main" / path.name).write_bytes(path.read_bytes())
    assert upload.uploaded_tables("files") == {}


def test_download_publish_failure_rolls_back_the_file_pair(tmp_path, blobs, monkeypatch):
    root = tmp_path / "snapshot"
    root.mkdir()
    for file in ("a.csv", "a.csv.import.json"):
        (root / file).write_bytes(b"prior")
        blobs["p/" + file] = b"replacement"
    replace = Path.replace

    def fail_second(self, dest):
        if dest.name.endswith(".json"):
            raise OSError("synthetic publication failure")
        return replace(self, dest)

    monkeypatch.setattr(Path, "replace", fail_second)
    with pytest.raises(OSError):
        store.mirror_down(root, "p")
    assert [f.read_bytes() for f in root.iterdir()] == [b"prior", b"prior"]


def test_invalid_storage_path_does_not_publish_any_files(tmp_path, blobs):
    blobs.update({"p/valid.csv": b"n\n1\n", "p/../invalid.csv": b"n\n2\n"})
    with pytest.raises(ValueError):
        store.mirror_down(tmp_path / "snapshot", "p")
    assert not (tmp_path / "invalid.csv").exists()
    assert not (tmp_path / "snapshot" / "valid.csv").exists()


def test_failed_deletion_marker_or_restore_never_reverses_prior_intent(tmp_path, monkeypatch):
    data = tmp_path / "orders.csv"
    data.write_text("n\n30\n")
    replace = Path.replace

    def fail_marker(self, target):
        if target.name == "_removed_seeds.json":
            raise OSError("synthetic marker failure")
        return replace(self, target)

    with closing(upload.LocalUploadConnection(connection_id="files")) as db:
        db.ingest_file(data)
        with monkeypatch.context() as patch:
            patch.setattr(Path, "replace", fail_marker)
            with pytest.raises(OSError):
                db.delete_table("orders")
        assert db._duckdb.execute("SELECT n FROM orders").fetchone() == (30,)
        assert upload.uploaded_tables("files") == {"main": ["orders"]}
        db.delete_table("orders")
        with monkeypatch.context() as patch:
            patch.setattr(Path, "replace", fail_marker)
            with pytest.raises(OSError):
                db.ingest_file(data)
        assert db._duckdb.execute("SHOW TABLES").fetchall() == []
        assert not (db._upload_dir / "main" / data.name).exists()
        assert upload.uploaded_tables("files") == {}


def test_replacement_with_new_schema_after_process_restart(tmp_path):
    import subprocess
    import sys

    script = """
from pathlib import Path
from contextlib import closing
from pramanyx.connectors.file.local_upload import LocalUploadConnection, RequiredValuesError
import sys
step = sys.argv[1]
with closing(LocalUploadConnection(connection_id="offline")) as db:
    if step == "first":
        path = Path("z.csv")
        path.write_text("id,amount\\n1,10\\n2,20\\n")
        db.ingest_file(path, table_name="orders")
        path = Path("a.csv")
        path.write_text("id,total\\n1,15\\n3,\\n")
        try:
            db.ingest_file(path, table_name="orders", required_columns=("total",))
        except RequiredValuesError:
            pass
        else:
            raise AssertionError("Incomplete upload accepted")
    if step == "retry":
        assert db._duckdb.execute("SELECT sum(amount) FROM orders").fetchone() == (30,)
        path = Path("a.csv")
        path.write_text("id,total\\n1,15\\n3,25\\n")
        for _ in range(2):
            db.ingest_file(path, table_name="orders", required_columns=("total",))
    if step == "reopened":
        assert db._duckdb.execute("SELECT sum(total), count(*), count(DISTINCT id) FROM orders").fetchone() == (40,2,2)
"""
    env = dict(PATH=os.environ["PATH"], PYTHONPATH=str(Path(upload.__file__).resolve().parents[3]),
               HOME=str(tmp_path), TMPDIR=str(tmp_path), PRAMANYX_STATE_DIR=str(tmp_path / "state"),
               PRAMANYX_UPLOAD_DIR=str(tmp_path / "storage"), PRAMANYX_SKIP_DOTENV="1",
               PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled", PYTHONDONTWRITEBYTECODE="1")
    for step in ("first", "retry", "reopened"):
        subprocess.run([sys.executable, "-c", script, step], cwd=tmp_path, env=env, check=True, timeout=45)


@pytest.mark.parametrize("fallback", [False, True])
def test_catalog_preserves_estimates_and_other_tables_after_deselection(monkeypatch, fallback):
    from pramanyx.db import registry
    from pramanyx.routers.catalog import quick_schemas

    cid = registry.add_connection("Synthetic mirror", "stripe", "stripe://",
                                  meta={"objects": "invoices", "secret_key": "fixture"})
    try:
        previous = {"objects": "customers,invoices", "secret_key": "fixture"}
        with closing(StripeConnector(connection_id=cid, meta=previous)) as db:
            db._fetch_page = lambda obj, **kw: ([{"id": obj}], None)
            assert db.sync_all() == {"customers": 1, "invoices": 1}
            db._duckdb.execute("CREATE SCHEMA history")
            db._duckdb.execute("CREATE TABLE history.customers AS SELECT * FROM range(2)")
            # An allowed provider name without a checkpoint is ordinary user data.
            db._duckdb.execute("CREATE TABLE main.charges AS SELECT * FROM range(3)")
        if fallback:
            read = StripeConnector._duckdb_read
            probes = []

            def without_database_probe(self, handle, hypothesis_id, sql, max_rows):
                probes.append(sql.lower())
                if sql.strip().lower() == "select current_database()":
                    raise RuntimeError("Synthetic probe unavailable")
                return read(self, handle, hypothesis_id, sql, max_rows)

            monkeypatch.setattr(StripeConnector, "_duckdb_read", without_database_probe)

        schemas = quick_schemas(cid, "stripe")
        if fallback:
            assert any("duckdb_tables()" in sql for sql in probes)
            assert all("information_schema.tables" not in sql for sql in probes)
        assert {(s["name"], t["name"]): t["row_count"] for s in schemas for t in s["tables"]} == {
            ("main", "invoices"): 1, ("main", "charges"): 3, ("history", "customers"): 2,
        }
        with closing(StripeConnector(connection_id=cid, meta=previous)) as db:
            assert db._duckdb.execute("SELECT id FROM main.customers").fetchall() == [("customers",)]
            assert ("main", "customers") in db.catalog_table_names()
    finally:
        registry.delete_connection(cid)


def test_failed_first_sync_does_not_claim_an_existing_user_table():
    with mirror("customers") as db:
        db._duckdb.execute("CREATE TABLE main.customers AS SELECT 'local' AS origin")

        def interrupted(*args, **kwargs):
            raise TimeoutError("Synthetic interruption")

        db._fetch_page = interrupted
        with pytest.raises(TimeoutError):
            db.sync_object("customers")
    with mirror("invoices") as db:
        assert db.catalog_table_names() == [("main", "customers")]
        assert "local" in db.get_schema()


def test_only_deselected_collection_does_not_leave_a_phantom_schema():
    from pramanyx.db import registry
    from pramanyx.routers._shared import schemas_of_connection
    from pramanyx.routers.catalog import quick_schemas

    cid = registry.add_connection("Empty selection", "stripe", "stripe://",
                                  meta={"objects": "invoices", "secret_key": "fixture"})
    try:
        previous = {"objects": "customers", "secret_key": "fixture"}
        with closing(StripeConnector(connection_id=cid, meta=previous)) as db:
            db._fetch_page = lambda obj, **kw: ([], None)
            assert db.sync_all() == {"customers": 0}
        assert quick_schemas(cid, "stripe") == []
        assert schemas_of_connection(cid, fresh=True) == []
    finally:
        registry.delete_connection(cid)


@pytest.fixture
def sheets_client(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from pramanyx.routers import sheets

    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path / "state"))
    # The Sheets reader otherwise attempts INSTALL excel even for a CSV.
    monkeypatch.setattr(upload, "ensure_excel_extension", lambda con: None)
    app = FastAPI()
    app.include_router(sheets.router)
    with TestClient(app) as client:
        yield client


def _picker(client):
    response = client.get("/sheets")
    assert response.status_code == 200
    return [(f["schema"], f["file"]) for f in response.json()["uploads"]]


def _stage(client, schema, name):
    return client.post("/sheets/files/uploaded", json={"schema_name": schema, "file": name})


@pytest.mark.parametrize("drop", ["schema", "table", "file"])
def test_sheets_picker_uses_upload_deletions_without_touching_surviving_bytes(tmp_path, drop, sheets_client):
    from pramanyx.db.registry import WORKSPACE_ID
    from pramanyx.sheets import files

    source = tmp_path / "export.csv"
    source.write_text("id,amount\n1,30\n")
    with closing(upload.LocalUploadConnection(connection_id=WORKSPACE_ID)) as db:
        for schema in ("sales", "keep"):
            db.ingest_file(source, table_name="orders", schema=schema)
        folder = db._upload_dir / "sales"
        snapshot = {path: path.read_bytes() for path in folder.iterdir()}
        if drop == "schema":
            db.drop_schema("sales")
        elif drop == "table":
            db.delete_table("orders", "sales")
        else:
            db.delete_file(source.name, "sales")
        folder.mkdir(exist_ok=True)
        for path, contents in snapshot.items():
            path.write_bytes(contents)
    assert _picker(sheets_client) == [("keep", "export.csv")]
    assert not upload.is_data_file(folder / source.name)
    missing = _stage(sheets_client, "sales", "missing.csv")
    denied = _stage(sheets_client, "sales", source.name)
    assert denied.status_code == missing.status_code == 404
    assert denied.content == missing.content
    assert files.upload_path("sales", source.name) is None
    assert not (files.root() / "_staged").exists()
    assert _stage(sheets_client, "keep", source.name).status_code == 200
    assert {path: path.read_bytes() for path in folder.iterdir()} == snapshot
    source.write_text("id,total\n1,40\n")
    with closing(upload.LocalUploadConnection(connection_id=WORKSPACE_ID)) as db:
        db.ingest_file(source, table_name="orders", schema="sales")
    assert _picker(sheets_client) == [("keep", "export.csv"), ("sales", "export.csv")]
    restored = _stage(sheets_client, "sales", source.name)
    assert restored.status_code == 200
    assert files.staged(restored.json()["token"]).read_bytes() == source.read_bytes()
    assert [c["name"] for c in restored.json()["tabs"][0]["columns"]] == ["id", "total"]


def test_sheets_workspace_formats_match_picker_and_preserve_source(sheets_client):
    import duckdb
    from pramanyx.db.registry import WORKSPACE_ID
    from pramanyx.sheets import files

    folder = vending.vend_storage(WORKSPACE_ID).root / "sales"
    folder.mkdir(parents=True)
    (folder / "Jane's orders.CSV").write_text("amount\n30\n")
    (folder / ("annual report " * 7 + "sales.csv")).write_text("amount\n40\n")
    (folder / "prices.tsv").write_text("id\tamount\n1\t30\n")
    (folder / "orders.json").write_text('[{"amount":30}]')
    with duckdb.connect(":memory:") as db:
        for name in ("orders.parq", "orders.parquet"):
            db.execute("COPY (SELECT 30 AS amount) TO ? (FORMAT PARQUET)", [str(folder / name)])
    expected = sorted(f.name for f in folder.iterdir())
    # Path eligibility only. Parsing a workbook would require the Excel extension.
    workbook = folder / "orders.xlsx"
    workbook.touch()
    assert _picker(sheets_client) == [("sales", name) for name in sorted([*expected, workbook.name])]
    assert files.upload_path("sales", workbook.name) == workbook.resolve()
    for name in expected:
        path = folder / name
        original = path.read_bytes()
        response = _stage(sheets_client, "sales", name)
        assert response.status_code == 200
        result = response.json()
        assert result["upload"] == {"schema": "sales", "file": name}
        assert result["tabs"][0]["rows"] == 1
        assert files.staged(result["token"]).read_bytes() == path.read_bytes() == original


def test_sheets_direct_staging_cannot_select_non_picker_paths(sheets_client, tmp_path):
    from pramanyx.db.registry import WORKSPACE_ID
    from pramanyx.sheets import files

    base = vending.vend_storage(WORKSPACE_ID).root
    for schema in ("sales", "sales/nested", "keep", "_internal", ".hidden"):
        folder = base / schema
        folder.mkdir(parents=True)
        (folder / "orders.csv").write_text("amount\n30\n")
    folder = base / "sales"
    excluded = ("notes.txt", "legacy.xls", "orders.csv.import.json", "unsupported.bin")
    for name in excluded:
        (folder / name).write_text("{}")
    (base / "_removed_seeds.json").write_text("{}")
    outside = tmp_path / "outside.csv"
    outside.write_text("amount\n42\n")
    (folder / "link.csv").symlink_to(outside)
    (base / "alias").symlink_to(base / "keep", target_is_directory=True)
    assert _picker(sheets_client) == [("keep", "orders.csv"), ("sales", "orders.csv")]
    refused = [("sales", name) for name in excluded] + [
        ("sales", "nested/orders.csv"), ("sales/nested", "orders.csv"), ("sales", "../keep/orders.csv"),
        ("_internal", "orders.csv"), (".hidden", "orders.csv"), ("alias", "orders.csv"),
        ("sales", "link.csv"), ("sales", str(outside)), ("sales", str(folder / "orders.csv")),
        ("sales", "../_removed_seeds.json"), ("SALES", "orders.csv"), ("sales", "ORDERS.CSV"),
    ]
    for schema, name in refused:
        assert files.upload_path(schema, name) is None
        assert _stage(sheets_client, schema, name).status_code == 404
    assert not (files.root() / "_staged").exists()
    # A new text attachment remains supported independently of Workspace storage.
    fresh = sheets_client.post("/sheets/files", files={"file": ("notes.txt", b"amount\n30\n", "text/plain")})
    assert fresh.status_code == 200 and fresh.json()["tabs"][0]["rows"] == 1

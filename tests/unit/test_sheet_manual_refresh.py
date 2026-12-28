"""A person can re-read a Google Sheet before the snapshot expires."""
from contextlib import closing
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from pramanyx.api import app
from pramanyx.connectors.api import gsheets
from pramanyx.db import matcache, registry
from pramanyx.db.connection import open_connection_for
from pramanyx.routers._shared import invalidate_schema_cache

client = TestClient(app)
SQL = "SELECT order_id, amount FROM orders ORDER BY order_id"


@pytest.fixture
def sheet(tmp_path, monkeypatch):
    monkeypatch.setattr(gsheets, "_CACHE_DIR", tmp_path / "exports")
    monkeypatch.setattr(matcache, "_CACHE_PATH", tmp_path / "results.duckdb")
    monkeypatch.setattr(matcache, "_conn", None)
    data = {"Orders": "order_id,amount\n101,10\n102,20\n103,30\n", "Notes": "n\n1\n"}
    calls = []

    def download(url, path):
        tab = parse_qs(urlsplit(url).query)["sheet"][0]
        calls.append(tab)
        if tab not in data:
            raise OSError("private provider diagnostic")
        path.write_text(data[tab])

    monkeypatch.setattr(gsheets, "_download_csv", download)
    cid = registry.add_connection("Warm", "gsheets", "gsheet://synthetic", {"sheets": "Orders,Notes"})
    try:
        yield cid, data, calls
    finally:
        invalidate_schema_cache(cid)
        registry.delete_connection(cid)
        if matcache._conn is not None:
            matcache._conn.close()


def read(cid):
    r = client.post("/query/run", json={"sql": SQL, "conn_id": cid, "format": "typed", "use_cache": True})
    assert r.status_code == 200 and not r.json()["error"], r.text
    return r.json()


def refresh(cid):
    return client.post(f"/connections/{cid}/sheets/refresh")


def test_refresh_replaces_warm_rows_and_old_handles(sheet):
    cid, data, calls = sheet
    first = read(cid)
    assert first["rows"] == [[101, 10], [102, 20], [103, 30]]
    data["Orders"] = "order_id,amount,code\n101,15,a\n103,30,c\n"
    assert read(cid)["rows"] == first["rows"]
    assert calls == ["Orders", "Notes"]
    with closing(open_connection_for(cid)) as old:
        r = refresh(cid)
        assert r.status_code == 200, r.text
        assert not old.is_healthy()
    updated = read(cid)
    assert updated["rows"] == [[101, 15], [103, 30]] and not updated["cached"]
    assert updated["sheet_snapshot_at"] == r.json()["sheet_snapshot_at"] != first["sheet_snapshot_at"]
    assert "code" in client.get(f"/connections/{cid}/schema").json()["schema"]
    page = client.post("/query/more", json={"conn_id": cid, "sql": SQL, "offset": 1, "limit": 1})
    assert page.status_code == 200, page.text
    assert page.json()["sheet_snapshot_at"] == updated["sheet_snapshot_at"]
    assert calls == ["Orders", "Notes"] * 2


def test_result_cache_cannot_outlive_a_sheet(sheet):
    cid, data, calls = sheet
    read(cid)
    data["Orders"] = "order_id,amount\n103,30\n"
    gsheets.invalidate_sheet_cache("synthetic")
    assert read(cid)["rows"] == [[103, 30]]
    assert calls == ["Orders", "Notes"] * 2


def test_failed_refresh_does_not_replace_complete_export(sheet):
    cid, data, calls = sheet
    first = read(cid)
    data["Orders"] = "order_id,amount\n103,30\n"
    del data["Notes"]
    r = refresh(cid)
    assert r.status_code == 502 and "private provider diagnostic" not in r.text
    invalidate_schema_cache(cid)
    assert read(cid)["rows"] == first["rows"]
    assert calls == ["Orders", "Notes"] * 2
    data["Notes"] = "n\n2\n"
    assert refresh(cid).is_success
    assert read(cid)["rows"] == [[103, 30]]


def test_only_registered_google_sheets(sheet):
    assert refresh("workspace").status_code == 400
    assert refresh("absent").status_code == 404
    assert not sheet[2]


@pytest.mark.parametrize("request_path", ["run", "bound", "more"])
def test_unavailable_sheet_reports_source_instead_of_catalog_suggestion(sheet, request_path):
    cid, data, _ = sheet
    read(cid)
    gsheets.invalidate_sheet_cache("synthetic")
    data.clear()
    body = {"sql": SQL, "conn_id": cid, "format": "typed", "use_cache": True}
    if request_path == "bound":
        body.update(sql="SELECT amount FROM orders WHERE order_id = :id", params={"id": 101})
    if request_path == "more":
        body = {"conn_id": cid, "sql": SQL, "offset": 1, "limit": 1}
    res = client.post("/query/more" if request_path == "more" else "/query/run", json=body)
    assert res.status_code == 200, res.text
    result = res.json()
    assert not result.get("rows") and not result.get("sheet_snapshot_at")
    assert "private provider diagnostic" not in res.text
    assert "Google Sheets could not load" in result["error"]
    assert "Check access" in result["error"] and "Catalog Error" not in result["error"]


def test_loaded_sheet_preserves_real_sql_error(sheet):
    cid, _, _ = sheet
    result = client.post("/query/run", json={"sql": "SELECT * FROM absent_table", "conn_id": cid}).json()
    assert "absent_table" in result["error"] and "Google Sheets could not load" not in result["error"]


def test_slow_worker_cannot_publish_over_a_newer_export(sheet):
    cid, data, _ = sheet
    with closing(gsheets.GoogleSheetsConnector("gsheet://synthetic", meta={"sheets": "Orders,Notes"})) as slow:
        started = slow._export_started
        data["Orders"] = "order_id,amount\n103,30\n"
        newer = refresh(cid)
        assert newer.is_success
        # Simulate an older process that finished saving its DuckDB after
        # the manual refresh had already replaced the snapshot.
        slow._save_to_cache(["orders", "notes"], started)
        assert not slow.is_healthy()
    invalidate_schema_cache(cid)
    assert read(cid)["rows"] == [[103, 30]]


def test_other_worksheet_selection_stays_warm(sheet):
    cid, data, calls = sheet
    with closing(gsheets.GoogleSheetsConnector("gsheet://synthetic", meta={"sheets": "Notes"})) as other:
        data["Notes"] = "n\n2\n"
        assert refresh(cid).is_success
        assert other.is_healthy()
        assert other.raw_execute("select n from notes")[1] == [(1,)]
    assert calls == ["Notes", "Orders", "Notes"]


def test_shared_export_refresh_replaces_cached_schema_for_other_connection(sheet):
    from pramanyx.routers._shared import peek_schema_cached

    cid, data, calls = sheet
    peer = registry.add_connection("Peer", "gsheets", "gsheet://synthetic", {"sheets": "Orders,Notes"})
    try:
        url = f"/connections/{peer}/schema"
        old = client.get(url).json()["schema"]
        assert "amount" in old and peek_schema_cached(peer) == old
        data["Orders"] = "order_id,code\n101,A\n"
        assert refresh(cid).is_success
        before_read = peek_schema_cached(peer)
        updated = client.get(url).json()["schema"]
        assert "code" in updated and "amount" not in updated
        assert before_read is None
        assert peek_schema_cached(peer) == updated
        assert calls == ["Orders", "Notes"] * 2
    finally:
        invalidate_schema_cache(peer)
        registry.delete_connection(peer)


def test_removed_export_cannot_hide_incomplete_reload_behind_cached_schema(sheet):
    from pramanyx.routers._shared import get_schema_cached, peek_schema_cached

    cid, data, _ = sheet
    with closing(open_connection_for(cid)) as db:
        assert "amount" in get_schema_cached(cid, db)
    gsheets.invalidate_sheet_cache("synthetic")
    assert peek_schema_cached(cid) is None
    del data["Notes"]
    with closing(open_connection_for(cid)) as db:
        with pytest.raises(RuntimeError, match="only 1 of 2"):
            get_schema_cached(cid, db)

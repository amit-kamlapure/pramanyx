"""Exercise the actual Google Sheets importer with offline HTTP responses."""
from __future__ import annotations

import gzip
import io
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email.message import Message
from pathlib import Path
from threading import Event
from urllib.parse import parse_qs, urlparse

import pytest

from pramanyx.connectors.api import gsheets
from pramanyx.connectors.api.gsheets import GoogleSheetsConnector, invalidate_sheet_cache


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(gsheets, "_CACHE_DIR", tmp_path / "snapshots")
    monkeypatch.setattr(gsheets.urllib.request, "urlopen", lambda *_a, **_kw: pytest.fail("unexpected network"))


class Export(io.BytesIO):
    status = 200
    length = 0

    def __init__(self, data: bytes, compressed=False, content_type="text/csv"):
        super().__init__(gzip.compress(data) if compressed else data)
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        if compressed:
            self.headers["Content-Encoding"] = "gzip"


def _connector(monkeypatch, url_for: dict[str, str], sheets: str = "") -> GoogleSheetsConnector:
    def export(request, timeout):
        sheet = parse_qs(urlparse(request.full_url).query).get("sheet", [""])[0]
        if sheet not in url_for:
            raise OSError("worksheet missing")
        return Export(Path(url_for[sheet]).read_bytes())

    monkeypatch.setattr(gsheets.urllib.request, "urlopen", export)
    return GoogleSheetsConnector("gsheet://test-sheet-id", meta={"sheets": sheets})


def test_a_host_without_a_writable_home_loads_without_httpfs(monkeypatch, tmp_path):
    for var in ("HOME", "USERPROFILE", "DUCKDB_HOME"):
        monkeypatch.delenv(var, raising=False)
    csv = tmp_path / "ok.csv"
    csv.write_text("a,b\n1,2\n")
    with closing(_connector(monkeypatch, {"": str(csv)})) as conn:
        assert conn.test()[0]
        assert conn.raw_execute("select * from sheet1")[1] == [(1, 2)]
        assert not conn.raw_execute("select loaded from duckdb_extensions() where extension_name='httpfs'")[1][0][0]


def test_a_writable_home_keeps_the_shared_extension_cache(monkeypatch, tmp_path):
    """A laptop/CI must not be pushed onto a temp extension dir (network on every run)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    csv = tmp_path / "ok.csv"
    csv.write_text("a,b\n1,2\n")
    conn = _connector(monkeypatch, {"": str(csv)})
    try:
        ext = conn._duckdb.execute("SELECT current_setting('extension_directory')").fetchone()[0]
        assert str(ext) == ""  # untouched default -> ~/.duckdb
    finally:
        conn.close()


def test_a_load_failure_reaches_test_with_the_true_reason(monkeypatch):
    conn = _connector(monkeypatch, {})  # every sheet resolves to a nonexistent path
    ok, msg = conn.test()
    assert ok is False
    # The captured error, not the sharing guess: the message names the failed table
    # and carries the underlying reader error.
    assert "sheet1: worksheet missing" in msg
    assert "shared" not in msg.split("—")[0]  # the guess no longer leads
    conn.close()


def test_failed_export_explains_catalog_refusal_only(monkeypatch):
    with closing(_connector(monkeypatch, {})) as conn:
        ok, reason = conn.dry_run("select * from sheet1")
        assert not ok and "Check access" in reason and "worksheet missing" not in reason
        result = conn.execute("editor", "select * from sheet1")
        assert result.error == reason and result.error_kind == "connection"
        assert "Parser Error" in conn.dry_run("select * from")[1]


def test_a_partial_load_connects_and_names_the_failed_sheet(monkeypatch, tmp_path):
    csv = tmp_path / "good.csv"
    csv.write_text("x,y\n1,2\n3,4\n")
    conn = _connector(monkeypatch, {"good": str(csv)}, sheets="good,bad")
    ok, msg = conn.test()
    assert ok is True
    assert "good" in msg
    assert "1 sheet(s) failed: bad" in msg
    assert not conn.is_healthy()
    assert not conn._cache_path.exists()
    conn.close()


def test_the_sharing_hint_survives_when_nothing_was_captured(monkeypatch, tmp_path):
    """A genuinely empty result with no recorded error still gets the actionable
    hint — the guess is wrong as a diagnosis, right as a last resort."""
    csv = tmp_path / "placeholder.csv"
    csv.write_text("a,b\n1,2\n")
    conn = _connector(monkeypatch, {"": str(csv)})
    conn._load_errors.clear()
    conn._duckdb.execute('DROP TABLE IF EXISTS "sheet1"')
    ok, msg = conn.test()
    assert ok is False and "shared" in msg
    conn.close()


def test_a_sheet_that_will_not_answer_fails_in_seconds(monkeypatch):
    waits = []

    def fail(request, timeout):
        waits.append(timeout)
        raise TimeoutError("Google export timed out")

    monkeypatch.setattr(gsheets.urllib.request, "urlopen", fail)
    with closing(GoogleSheetsConnector("gsheet://slow")) as conn:
        assert "timed out" in conn.test()[1]
        assert not conn.is_healthy()
    assert waits == [gsheets.SHEET_HTTP_TIMEOUT_S]
    assert 0 < waits[0] <= 15


def test_concurrent_prewarm_and_suggestions_download_once(monkeypatch):
    started, release = Event(), Event()
    requests = []

    def download(request, timeout):
        requests.append(request)
        started.set()
        assert release.wait(3)
        return Export(b'city,orders\n"A,B",2\nC,4\n', compressed=True)

    def read():
        with closing(GoogleSheetsConnector("gsheet://abc", meta={"sheets": "US & EU"})) as conn:
            return conn.raw_execute('select * from us_eu order by orders')

    monkeypatch.setattr(gsheets.urllib.request, "urlopen", download)
    with ThreadPoolExecutor(2) as executor:
        first = executor.submit(read)
        assert started.wait(3)
        second = executor.submit(read)
        release.set()
        assert first.result() == second.result() == (["city", "orders"], [("A,B", 2), ("C", 4)], ["VARCHAR", "BIGINT"])
    assert len(requests) == 1
    assert requests[0].get_header("Accept-encoding") == "gzip"
    assert parse_qs(urlparse(requests[0].full_url).query)["sheet"] == ["US & EU"]


def test_replacement_between_stat_and_attach_keeps_rows_and_stamp_together(monkeypatch):
    exports = iter([b"version\n1\n", b"version\n2\n"])
    monkeypatch.setattr(gsheets.urllib.request, "urlopen", lambda *a, **kw: Export(next(exports)))
    with closing(GoogleSheetsConnector("gsheet://abc")) as old:
        path = old._cache_path
        prior = old.sheet_snapshot_at
    with closing(GoogleSheetsConnector("gsheet://replacement")) as new:
        replacement = new._cache_path
        expected = new.sheet_snapshot_at
    assert prior != expected

    # Another worker publishes a complete file after the reader observes the old timestamp.
    fresh_stamp = GoogleSheetsConnector._fresh_stamp

    def replace_after_stat(self):
        stamp = fresh_stamp(self)
        if replacement.exists():
            os.replace(replacement, path)
        return stamp

    monkeypatch.setattr(GoogleSheetsConnector, "_fresh_stamp", replace_after_stat)
    with closing(GoogleSheetsConnector("gsheet://abc")) as reader:
        assert reader.raw_execute("select * from sheet1")[1] == [(2,)]
        assert reader.sheet_snapshot_at == expected
        assert reader.is_healthy()


def test_snapshot_expires_even_if_used_and_invalidation_reaches_pool(monkeypatch):
    downloads = []

    def export(request, timeout):
        downloads.append(request)
        return Export(f"version\n{len(downloads)}\n".encode())

    monkeypatch.setattr(gsheets.urllib.request, "urlopen", export)
    with closing(GoogleSheetsConnector("gsheet://abc")) as first:
        assert first.is_healthy()
        path = first._cache_path
        stamp = path.stat().st_mtime_ns
        with closing(GoogleSheetsConnector("gsheet://abc")) as second:
            assert second.raw_execute("select * from sheet1")[1] == [(1,)]
            assert path.stat().st_mtime_ns == stamp
            assert first.sheet_snapshot_at and second.sheet_snapshot_at == first.sheet_snapshot_at
        assert len(downloads) == 1
        expired = time.time() - gsheets._SHEET_TTL_SECONDS - 1
        os.utime(path, (expired, expired))
        assert not first.is_healthy()
        with closing(GoogleSheetsConnector("gsheet://abc")) as third:
            assert third.raw_execute("select * from sheet1")[1] == [(2,)]
            assert third.sheet_snapshot_at and third.sheet_snapshot_at != first.sheet_snapshot_at
            assert not first.is_healthy()
            invalidate_sheet_cache("other")
            assert third.is_healthy()
            invalidate_sheet_cache("abc")
            assert not third.is_healthy()
            assert not path.exists()


def test_corrupt_cache_reloads_from_google(monkeypatch, tmp_path):
    csv = tmp_path / "sheet.csv"
    csv.write_text("number\n1\n")
    with closing(_connector(monkeypatch, {"": str(csv)})) as conn:
        conn._cache_path.write_bytes(b"not a complete snapshot")
    csv.write_text("number\n2\n")
    with closing(_connector(monkeypatch, {"": str(csv)})) as conn:
        assert conn.is_healthy()
        assert conn.raw_execute("select * from sheet1")[1] == [(2,)]


@pytest.mark.parametrize("failure", ["html", "truncated", "broken_gzip"])
def test_invalid_response_never_published(monkeypatch, failure):
    response = Export(b"n\n1\n", content_type="text/html" if failure == "html" else "text/csv")
    if failure == "truncated":
        response.length = 30
    if failure == "broken_gzip":
        response.headers["Content-Encoding"] = "gzip"
    monkeypatch.setattr(gsheets.urllib.request, "urlopen", lambda *a, **kw: response)
    with closing(GoogleSheetsConnector("gsheet://abc")) as conn:
        assert not conn.test()[0]
        assert not conn._cache_path.exists()
        assert response.closed


@pytest.mark.parametrize("partial", [False, True])
def test_incomplete_sheet_warmup_fails_then_retries(monkeypatch, tmp_path, partial):
    from pramanyx.routers import connections

    csv = tmp_path / "tab.csv"
    csv.write_text("id,label\n")
    tabs = "good,missing" if partial else "missing"
    loaded = {"good": str(csv)} if partial else {}
    db = _connector(monkeypatch, loaded, sheets=tabs)
    monkeypatch.setattr(connections, "open_connection_for", lambda _: db)
    with pytest.raises(RuntimeError, match="only 1 of 2" if partial else "could not load any"):
        connections._warm_profiles("synthetic")
    assert not db._cache_path.exists()

    loaded["missing"] = str(csv)
    with closing(_connector(monkeypatch, loaded, sheets=tabs)) as retry:
        assert retry.is_healthy()
        assert "TABLE: missing" in retry.get_schema()
        assert retry.raw_execute("select count(*) from missing")[1] == [(0,)]
    # A newly opened handle can use the persisted snapshot without Google.
    with closing(_connector(monkeypatch, {}, sheets=tabs)) as fresh:
        assert fresh.is_healthy()
        assert "TABLE: missing" in fresh.get_schema()

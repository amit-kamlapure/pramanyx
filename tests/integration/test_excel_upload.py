"""Real workbook bytes through Workspace import, SQL, rollback and cold opens."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from pramanyx.connectors.file import local_upload
from pramanyx.control_plane import vending
from pramanyx.db import pool
from pramanyx.routers import connections

FILES = "/connections/workspace/files"
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def book(rows, *, second=False):
    import xlsxwriter

    out = io.BytesIO()
    with xlsxwriter.Workbook(out, {"in_memory": True}) as wb:
        sheet = wb.add_worksheet("Transactions")
        for i, row in enumerate(rows):
            sheet.write_row(i, 0, row)
        if second:
            other = wb.add_worksheet("Notes")
            other.write_row(0, 0, ["id", "amount"])
            other.write_row(1, 0, [99, 999])
    return out.getvalue()


def original():
    return book([["id", "amount"], ["001", 10], ["002", 20]], second=True)


def replace_part(data, name, transform):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(data)) as src, ZipFile(out, "w", ZIP_DEFLATED) as dst:
        assert name in src.namelist()
        for member in src.namelist():
            raw = src.read(member)
            if member == name:
                raw = transform(raw)
            if raw is not None:
                dst.writestr(member, raw)
    return out.getvalue()


@pytest.fixture
def workspace(client, tmp_path, monkeypatch):
    # These cases qualify the installed Python workbook reader offline.
    # The format unit test covers native-only installations separately.
    pytest.importorskip("openpyxl")
    pytest.importorskip("xlsxwriter")

    def no_install(*args):
        pytest.fail("A local workbook must not require a DuckDB extension download")

    monkeypatch.setattr(local_upload, "_ensure_excel_extension", no_install)

    pool.evict_conn("workspace")
    local_upload.evict_base("workspace")
    monkeypatch.setattr(vending, "STORAGE_ROOT", tmp_path / "uploads")
    monkeypatch.setattr(connections, "_kickoff_exploration", lambda *a, **kw: False)
    yield client
    pool.evict_conn("workspace")
    local_upload.evict_base("workspace")


def send(client, payload, *, name="orders.xlsx", preview=False, **fields):
    return client.post(FILES + ("/analyze" if preview else ""),
                       files={"file": (name, payload, MIME)}, data={"table_name": "orders", **fields})


def read(client, measure):
    result = client.post("/query/run", json={
        "conn_id": "workspace", "sql": f"SELECT id, {measure} FROM main.orders ORDER BY id",
        "use_cache": False, "use_bulk": False, "source": "query_workbench",
    })
    assert result.status_code == 200, result.text
    body = result.json()
    assert not body["error"] and body["columns"] == ["id", measure], body
    return body["rows"]


def test_real_excel_preview_upload_and_sql(workspace):
    data = original()
    preview = send(workspace, data, preview=True)
    assert preview.status_code == 200, preview.text
    assert preview.json()["row_count"] == 2
    assert preview.json()["preview"] == {"columns": ["id", "amount"], "rows": [["001", "10"], ["002", "20"]]}
    assert workspace.get(FILES).json()["files"] == []
    response = send(workspace, data)
    assert response.status_code == 201, response.text
    assert read(workspace, "amount") == [["001", "10"], ["002", "20"]]


def cold_read(tmp_path, measure, expected):
    """A new interpreter has neither the materialized base nor a pooled reader."""
    script = """
import json
import sys
from contextlib import closing
from pramanyx.connectors.file.local_upload import LocalUploadConnection

column = sys.argv[1]
with closing(LocalUploadConnection(connection_id='workspace')) as db:
    query = f'SELECT sum({column}), count(*), count(DISTINCT id) FROM main.orders'
    result = db.execute("excel_reopen", query)
    assert not result.error, result.error
    print(json.dumps([result.rows[0], db.schema_revision("main", "orders")]))
"""
    env = dict(PATH=os.environ["PATH"], PYTHONPATH=str(Path(local_upload.__file__).resolve().parents[3]),
               HOME=str(tmp_path), TMPDIR=str(tmp_path), PRAMANYX_STATE_DIR=str(tmp_path / "state"),
               PRAMANYX_UPLOAD_DIR=str(vending.STORAGE_ROOT), PRAMANYX_SKIP_DOTENV="1",
               PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled", PYTHONDONTWRITEBYTECODE="1")
    child = subprocess.run([sys.executable, "-c", script, measure], cwd=tmp_path, env=env,
                           text=True, capture_output=True, check=True, timeout=45)
    row, revision = json.loads(child.stdout.splitlines()[-1])
    assert row == [str(expected), "2", "2"] and revision
    return revision


def test_excel_bad_replacements_resume_then_changed_column_replays_once(workspace, tmp_path):
    data = original()
    assert send(workspace, data).status_code == 201
    root = vending.vend_storage("workspace").resolve("main")
    saved = root / "orders.xlsx"
    sidecar = root / "orders.xlsx.import.json"
    before = sidecar.read_bytes()
    previous = json.loads(before)
    assert saved.read_bytes() == data and previous["created_at"] and previous["schema_revision"]
    assert previous["schema_contract"] == {"id": "VARCHAR", "amount": "BIGINT"}

    # The second worksheet is valid. It must never become the import when
    # the first is missing or cannot be read past the preview.
    part = "xl/worksheets/sheet1.xml"
    many = book([["id", "total"]] + [[i, i * 10] for i in range(1, 80)])
    for broken in (
        b"not a workbook", data[:len(data) // 2],
        replace_part(data, part, lambda xml: None),
        replace_part(data, part, lambda xml: xml.replace(b'<row r="3"', b'<row r="2"')),
        replace_part(data, part, lambda xml: xml.replace(b'r="B3"', b'r="A3"')),
        replace_part(data, part, lambda xml: xml.replace(b'r="B3"', b'r="B4"')),
        replace_part(many, part, lambda xml: xml[:-50]),
        replace_part(many, part, lambda xml: xml.replace(b"<v>790</v>", b"<v>private-invalid-cell</v>")),
        book([["id", "TOTAL", "total"], [1, 2, 3]]),
        book([["id", "total"], [1, 2, "unlabelled"]]),
        book([]),
    ):
        preview = send(workspace, broken, preview=True)
        assert preview.status_code == 400 and "private-invalid-cell" not in preview.text, preview.text
        assert send(workspace, broken).status_code == 400
        assert read(workspace, "amount") == [["001", "10"], ["002", "20"]]
        assert saved.read_bytes() == data and sidecar.read_bytes() == before

    for batch in ([["id", "total"], ["001", 15], ["003", None]],
                  [["id", "net"], ["001", 15], ["003", 25]]):
        rejected = send(workspace, book(batch), required_columns='["total"]')
        assert rejected.status_code == 422 and "required" in rejected.text.lower()
        assert sidecar.read_bytes() == before and saved.read_bytes() == data
    assert workspace.get(FILES).json()["files"][0]["created_at"] == previous["created_at"]
    assert cold_read(tmp_path, "amount", 30) == previous["schema_revision"]

    # Retry through the HTTP handler with the old table rebuilt from disk.
    pool.evict_conn("workspace")
    local_upload.evict_base("workspace")
    assert read(workspace, "amount") == [["001", "10"], ["002", "20"]]
    replacement = book([["id", "total"], ["001", 15], ["003", 25]])
    new = root / "april.xlsx.import.json"
    for attempt in range(2):
        response = send(workspace, replacement, name="april.xlsx", required_columns='["id","total"]')
        assert response.status_code == 201, response.text
        assert read(workspace, "total") == [["001", "15"], ["003", "25"]]
        metadata = json.loads(new.read_bytes())
        assert metadata["created_at"] > previous["created_at"]
        assert metadata["schema_contract"] == {"id": "VARCHAR", "total": "BIGINT"}
        assert metadata["schema_revision"] != previous["schema_revision"]
        if attempt == 0:
            revision = metadata["schema_revision"]
        assert cold_read(tmp_path, "total", 40) == revision
    assert sidecar.read_bytes() == before and saved.read_bytes() == data
    assert send(workspace, data).status_code == 201
    restored = cold_read(tmp_path, "amount", 30)
    assert restored not in (revision, previous["schema_revision"])


def test_excel_sidecar_publish_failure_restores_previous_workbook(workspace, tmp_path, monkeypatch):
    data = original()
    assert send(workspace, data).status_code == 201
    root = vending.vend_storage("workspace").resolve("main")
    original_bytes = {p.name: p.read_bytes() for p in root.iterdir()}
    rename = Path.replace
    published = []

    def interrupt(source, target):
        if Path(target) == root / "orders.xlsx.import.json":
            published.append((root / "orders.xlsx").read_bytes())
            raise OSError("synthetic sidecar failure")
        return rename(source, target)

    changed = book([["id", "total"], ["001", 15], ["003", 25]])
    with monkeypatch.context() as fault:
        fault.setattr(Path, "replace", interrupt)
        assert send(workspace, changed).status_code == 400
    assert published == [changed]
    assert {p.name: p.read_bytes() for p in root.iterdir()} == original_bytes
    assert read(workspace, "amount") == [["001", "10"], ["002", "20"]]
    assert cold_read(tmp_path, "amount", 30) == json.loads(original_bytes["orders.xlsx.import.json"])["schema_revision"]


def test_excel_inline_strings_stale_dimensions_and_formula_cache(workspace):
    from datetime import datetime

    import openpyxl

    out = io.BytesIO()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["id", "amount", "placed", "O'Brien", "confirmed"])
    ws.append(["02134", 1.25, datetime(2025, 5, 1), 'Café "A", North', True])
    ws.append([])
    ws.append(["00234", 2.5, datetime(2025, 5, 2), "line\nbreak", False])
    wb.save(out)
    part = "xl/worksheets/sheet1.xml"
    data = replace_part(out.getvalue(), part, lambda xml: xml.replace(b"A1:E4", b"A1:B2"))
    preview = send(workspace, data, preview=True)
    assert preview.status_code == 200, preview.text
    assert preview.json()["preview"]["rows"] == [
        ["02134", "1.25", "2025-05-01 00:00:00", 'Café "A", North', "True"],
        ["00234", "2.5", "2025-05-02 00:00:00", "line\nbreak", "False"],
    ]
    assert send(workspace, data).status_code == 201
    assert read(workspace, "amount") == [["00234", "2.5"], ["02134", "1.25"]]
    ws["B2"] = "=2+3"  # openpyxl writes no cached result
    missing = io.BytesIO()
    wb.save(missing)
    wb.close()
    assert send(workspace, missing.getvalue()).status_code == 400
    assert read(workspace, "amount") == [["00234", "2.5"], ["02134", "1.25"]]
    cached = replace_part(missing.getvalue(), part, lambda xml: xml.replace(b"</f><v></v>", b"</f><v>5</v>"))
    assert send(workspace, cached).status_code == 201
    assert read(workspace, "amount") == [["00234", "2.5"], ["02134", "5.0"]]


def test_excel_binary_or_error_cells_refused_without_publishing(workspace):
    old = send(workspace, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", name="legacy.xls", preview=True)
    assert old.status_code == 400 and "Save the workbook as .xlsx" in old.text
    assert send(workspace, b"PK\x03\x04", name="broken.xlsx").status_code == 400
    broken = replace_part(original(), "xl/worksheets/sheet1.xml", lambda xml: xml.replace(
        b'<c r="B3"><v>20</v>', b'<c r="B3" t="e"><v>#REF!</v>'))
    assert send(workspace, broken).status_code == 400
    assert workspace.get(FILES).json()["files"] == []


def test_excel_required_cast_failure_and_header_only_are_distinct(workspace, tmp_path):
    assert send(workspace, original()).status_code == 201
    invalid = book([["id", "total"], ["001", "12"], ["003", "oops"]])
    types = '{"total":"BIGINT"}'
    refused = send(workspace, invalid, column_types=types, required_columns='["total"]')
    assert refused.status_code == 422 and "oops" not in refused.text
    assert cold_read(tmp_path, "amount", 30)
    empty = book([["id", "total"]])
    preview = send(workspace, empty, preview=True)
    assert preview.status_code == 200 and preview.json()["row_count"] == 0
    assert send(workspace, empty, column_types=types).status_code == 201
    assert read(workspace, "total") == []
    assert workspace.get(FILES).json()["files"][0]["schema_contract"] == {"id": "VARCHAR", "total": "BIGINT"}


def test_excel_pinned_type_survives_changed_rows_and_cold_open(workspace, tmp_path):
    # Whole numbers would otherwise infer BIGINT. The saved choice must survive
    # re-parsing the workbook, even after a same-name refresh of just the data.
    for values, expected in [((10, 20), 30.0), ((15, 25), 40.0)]:
        data = book([["id", "amount"], ["001", values[0]], ["002", values[1]]])
        response = send(workspace, data, column_types='{"amount":"DOUBLE"}')
        assert response.status_code == 201, response.text
        info = workspace.get(FILES).json()["files"][0]
        assert info["schema_contract"] == {"id": "VARCHAR", "amount": "DOUBLE"}
        assert read(workspace, "amount") == [["001", str(float(values[0]))], ["002", str(float(values[1]))]]
        reopened = cold_read(tmp_path, "amount", expected)
        if expected == 30.0:
            first_revision = reopened
        else:
            assert reopened == first_revision

"""Exercise a standalone copy of the reader with invented packages only."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "inspect_report_package.py"
LIMIT = 2 * 1024 * 1024
SECRET = "private_sample"
SQL = "queries/private_sample.sql"
FILES = {
    "definition.json": json.dumps({"sources": {SECRET: {}}, "metrics": [SECRET, SECRET]}),
    "dashboard.json": json.dumps({"filters": [SECRET], "title": "\x1b[31m" + SECRET}),
    "dependencies.json": '{"nodes": [], "edges": []}',
    "evidence.json": json.dumps([{"token": SECRET}]),
    "README.txt": f"Review café ☕\r\n{SECRET}\n",
    SQL: f"DROP TABLE {SECRET};\r\nSELECT '€';\n",
}


def envelope(files=None):
    files = FILES.copy() if files is None else files
    return {
        "format": "report/1",
        "files": files,
        "sha256": {name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()},
    }


def encode(package):
    return json.dumps(package, ensure_ascii=False).encode()


@pytest.fixture
def run_reader(tmp_path):
    work = tmp_path.resolve()
    shutil.copyfile(SCRIPT, work / SCRIPT.name)

    def run(data, *args, valid=False):
        package = work / "package.json"
        package.write_bytes(data)
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", SCRIPT.name, package.name, *args],
            cwd=work,
            capture_output=True,
            timeout=10,
        )
        assert result.returncode == (0 if valid else 2), result
        assert package.read_bytes() == data
        output = result.stdout + result.stderr
        assert len(output) < 1024
        assert SECRET.encode() not in output
        assert b"\x1b" not in output
        assert b"Traceback" not in output
        if valid:
            assert not result.stderr
            return result.stdout.decode()
        assert not result.stdout
        assert result.stderr
        assert not (work / "new").exists()
        return result.stderr.decode()

    return run


def test_offline_summary_only(tmp_path, run_reader):
    output = run_reader(encode(envelope()), valid=True)
    assert "report/1" in output and "SHA-256" in output
    assert "corruption, not authenticity" in output
    assert "sources=1" in output and "metrics=2" in output and "filters=1" in output
    assert "edges=0" in output and "evidence.json: array, items=1" in output
    assert "SQL files: 1 (not executed)" in output
    assert "DROP" not in output
    assert {p.name for p in tmp_path.iterdir()} == {SCRIPT.name, "package.json"}


def test_extract_exact_bytes_and_refuse_reuse(tmp_path, run_reader):
    files = FILES | {f"queries/a{'_' * 46}{i}.sql": str(i) for i in range(7)}
    raw = encode(envelope(files))
    target = tmp_path.resolve() / "export"
    assert "SQL files: 8" in run_reader(raw, "--extract", target, valid=True)
    assert {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in target.rglob("*")
        if path.is_file()
    } == {name: text.encode() for name, text in files.items()}
    for path in [target, *target.rglob("*")]:
        assert not path.is_symlink()
        assert path.stat().st_mode & 0o077 == 0
    (target / SQL).write_bytes(b"local edits")
    run_reader(raw, "--extract", target)
    assert (target / SQL).read_bytes() == b"local edits"


def test_size_limit_counts_utf8_bytes_with_whitespace(run_reader):
    raw = encode(envelope()).ljust(LIMIT)
    run_reader(raw, valid=True)
    assert "2 MiB" in run_reader(raw + b" ", "--extract", "new")


def test_summary_does_not_grow_with_metadata_or_print_unknown_fields(run_reader):
    fields = {f"{SECRET}_{i}": SECRET for i in range(5000)}
    raw = encode(envelope(FILES | {"dashboard.json": json.dumps(fields)}))
    assert "fields=5000" in run_reader(raw, valid=True)


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"[]",
        b"null",
        b"\xff",
        b"{",
        b"[" * 5000 + b"]" * 5000,
        encode(envelope()) + b"{}",
        encode(envelope()).decode().encode("utf-16"),
        encode(envelope()).replace(b'"format":', b'"for\\u006dat":"report/1","format":'),
        encode(envelope()).replace(b'"files": {', b'"files": {"README.txt":"private_sample",'),
        encode(envelope()).replace(b'"sha256": {', b'"sha256": {"README.txt":"private_sample",'),
        encode(envelope()).replace(b"Review", b"\\ud800"),
    ],
)
def test_invalid_envelope_bytes(run_reader, bad):
    run_reader(bad, "--extract", "new")


@pytest.mark.parametrize(
    ("name", "bad"),
    [
        ("definition.json", '{"x": [{"private_sample": 1, "private_sample": 2}]}'),
        ("dashboard.json", '{"private_sample":'),
        ("dependencies.json", "[] []"),
        ("evidence.json", '[{"x": NaN}]'),
        ("evidence.json", "[Infinity]"),
        ("definition.json", '{"x": -Infinity}'),
        ("definition.json", '{"\\udfff": 1}'),
        ("dashboard.json", '["\\ud800"]'),
        ("evidence.json", "[" * 5000 + "]" * 5000),
    ],
)
def test_invalid_document_even_with_matching_hash(run_reader, name, bad):
    run_reader(encode(envelope(FILES | {name: bad})), "--extract", "new")


@pytest.mark.parametrize(
    "change",
    [
        {"format": "report/2"},
        {"format": 1},
        {"private_sample": {}},
        {"files": []},
        {"sha256": None},
        {"sha256": {}},
    ],
)
def test_wrong_envelope_shape(run_reader, change):
    run_reader(encode(envelope() | change), "--extract", "new")


@pytest.mark.parametrize("name", [*FILES, "format", "files", "sha256"])
def test_missing_required_entry(run_reader, name):
    package = envelope()
    if name in FILES:
        del package["files"][name]
        del package["sha256"][name]
    else:
        del package[name]
    run_reader(encode(package), "--extract", "new")


@pytest.mark.parametrize(
    "path",
    [
        "../private_sample",
        "queries/../private_sample.sql",
        "/queries/a.sql",
        "queries\\a.sql",
        "./queries/a.sql",
        "queries//a.sql",
        "queries/a/b.sql",
        "queries/.sql",
        "queries/A.sql",
        "queries/0a.sql",
        "queries/_a.sql",
        "queries/café.sql",
        "queries/a-b.sql",
        "queries/a.sql\n",
        "queries/a.sql\0",
        "queries/a.SQL",
        "queries/" + "a" * 49 + ".sql",
        "other.json",
    ],
)
def test_extra_path_even_with_matching_hash(run_reader, path):
    run_reader(encode(envelope(FILES | {path: ""})), "--extract", "new")


def test_nine_queries(run_reader):
    files = FILES | {f"queries/a{i}.sql": "select 1" for i in range(8)}
    run_reader(encode(envelope(files)), "--extract", "new")


@pytest.mark.parametrize("value", [None, 0, [], {"link": SECRET}])
def test_non_text_content(run_reader, value):
    package = envelope()
    package["files"][SQL] = value
    run_reader(encode(package), "--extract", "new")


@pytest.mark.parametrize(
    "change", ["extra", "missing", "uppercase", "short", "wrong", "type", "tamper"]
)
def test_checksum_mismatch(run_reader, change):
    package = envelope()
    hashes = package["sha256"]
    if change == "extra":
        hashes[SECRET] = hashes[SQL]
    elif change == "missing":
        del hashes[SQL]
    elif change == "tamper":
        package["files"][SQL] += " "
    else:
        hashes[SQL] = {
            "uppercase": hashes[SQL].upper(),
            "short": hashes[SQL][:-1],
            "wrong": "0" * 64,
            "type": 123,
        }[change]
    run_reader(encode(package), "--extract", "new")


def test_existing_directories_and_links(tmp_path, run_reader):
    raw = encode(envelope())
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "alias").symlink_to(outside, target_is_directory=True)
    (tmp_path / "dangling").symlink_to(outside / "missing", target_is_directory=True)
    for target in ["outside", "alias", "alias/subdir", "dangling"]:
        run_reader(raw, "--extract", target)
    assert not list(outside.iterdir())
    original = outside / "original"
    original.write_bytes(b"untouched")
    os.link(original, tmp_path / "hardlink")
    run_reader(raw, "--extract", "hardlink")
    assert original.read_bytes() == b"untouched"

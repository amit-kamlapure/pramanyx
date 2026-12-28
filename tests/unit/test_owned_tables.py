"""Coordinator checks without optional native engines."""

from contextlib import closing, contextmanager
import sqlite3
from uuid import uuid4

from fastapi import HTTPException
import pytest
from pydantic import ValidationError

from pramanyx.pipeline import owned


def test_iceberg_files_follow_the_configured_state_directory(tmp_path, monkeypatch):
    from pramanyx.pipeline import owned_iceberg

    monkeypatch.setattr(owned.runner, "is_postgres", lambda: False)
    monkeypatch.chdir(tmp_path)
    for home in (tmp_path / "first", tmp_path / "second"):
        monkeypatch.setenv("PRAMANYX_STATE_DIR", str(home))
        with owned.locked("scope", "iceberg:orders") as (root, _):
            assert root.parent == home / "owned-tables"
            folder = root / "retail" / "orders" / owned_iceberg._PARQUET_SUBDIR
            assert folder == root / "retail" / "orders" / "data"
            page = folder / "part.parquet"
            assert owned_iceberg._local_file(folder, page.as_uri()) == page
    assert not (tmp_path / "data").exists()


@pytest.fixture
def table(tmp_path, monkeypatch):
    @contextmanager
    def store():
        with closing(sqlite3.connect(tmp_path / "journal.db")) as db, db:
            yield db

    data = []

    def engine(lock, fmt, **args):
        if "operation" in args:
            data.append(
                dict(
                    identity="id",
                    operation=args["operation"],
                    version=str(len(data)),
                    rows=args["rows"],
                )
            )
        if "version" in args:
            return data[int(args["version"])]
        return data[-1] if data else None

    monkeypatch.setattr(owned.runner, "store", store)
    monkeypatch.setattr(owned.runner, "is_postgres", lambda: False)
    monkeypatch.setattr(owned, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(owned, "authority", lambda *_: ("scope", "user"))
    monkeypatch.setattr(owned, "native", engine)
    return data


def command(action="create", expected="", **args):
    return owned.Operation(operation=uuid4(), action=action, expected=expected, **args)


def run(body=None, version=""):
    return owned.operate(None, "duck", "delta", "orders", body=body, version=version)


A = dict(id=1, amount=10)
B = dict(id=2, amount=20)


@pytest.mark.parametrize(
    "fields",
    [
        dict(rows=[A, A]),
        dict(rows=[A], remove=[2]),
        dict(rows=[dict(A, amount=True)]),
        dict(rows=[dict(A, amount="2")]),
        dict(rows=[dict(A, memo="extra")]),
        dict(rows=[A], path="/tmp"),
        dict(rows=[A], expected="1"),
        dict(rows=[]),
        dict(action="correct", expected="0", rows=[A], remove=[1]),
        dict(action="append", rows=[A]),
        dict(action="restore", expected="0"),
        dict(action="recover", rows=[A]),
    ],
)
def test_schema(fields):
    with pytest.raises(ValidationError):
        command(**fields)


def test_replay_restore_and_conflicts(table):
    first = command(rows=[A])
    assert run(first)["version"] == "0"
    for invalid in [
        command("append", "0", rows=[A]),
        command("correct", "0", remove=[1]),
        command("correct", "0", remove=[2]),
        command("append", "1", rows=[B]),
        first.model_copy(update={"rows": [owned.Row(**B)]}),
    ]:
        with pytest.raises(HTTPException) as err:
            run(invalid)
        assert err.value.status_code == 409
    assert run(command("append", "0", rows=[B]))["rows"] == [A, B]
    assert run(first)["version"] == "1"
    assert run(command("restore", "1", restore="0"))["rows"] == [A]
    assert run(version="1")["rows"] == [A, B]
    assert len(table) == len(run()["history"]) == 3


def test_mismatched_receipt_held(table, monkeypatch):
    run(command(rows=[A]))
    engine = owned.native

    def uncertain(*args, **kw):
        result = engine(*args, **kw)
        if "operation" in kw:
            result["identity"] = "foreign"
            raise owned.Uncertain
        return result

    monkeypatch.setattr(owned, "native", uncertain)
    body = command("append", "0", rows=[B])
    assert run(body)["state"] == "held"
    assert run()["state"] == "pending"
    assert run(body)["state"] == "held"
    assert len(table) == 2 and len(run()["history"]) == 1
    with pytest.raises(HTTPException):
        run(command("append", "0", rows=[B]))


def test_changed_actor_before_commit(table, monkeypatch):
    calls = iter(["user", "user", "other"])
    monkeypatch.setattr(owned, "authority", lambda *_: ("scope", next(calls)))
    with pytest.raises(HTTPException) as err:
        run(command(rows=[A]))
    assert err.value.status_code == 403 and not table


def test_lock_and_no_link(table, tmp_path):
    with owned.locked("scope", "delta:orders") as (path, _):
        with pytest.raises(HTTPException):
            run()
    (path / ".lock").unlink()
    dest = tmp_path / "target"
    (path / ".lock").symlink_to(dest)
    with pytest.raises(HTTPException):
        run()
    assert not dest.exists()

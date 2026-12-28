"""Version-bound Trino reads. The live comparison uses scripts/verify_lakehouse.py."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pramanyx.pipeline import lakehouse as lake
from pramanyx.sql.rls import inject_row_filters

SQL = "SELECT SUM(amount) FROM retail.orders"
SNAPSHOT = "9007199254740993"


class Catalog:
    dialect = "trino"

    def __init__(self, rows):
        self.rows = rows
        self.statements = []
        self.error = None
        self.caveats = []

    def execute_bounded(self, name, sql, n, *, internal):
        assert internal and name == "__metadata__" and n in (1, 2)
        self.statements.append(sql)
        return SimpleNamespace(
            columns=["token"],
            rows=self.rows,
            row_count=len(self.rows),
            error=self.error,
            caveats=self.caveats,
        )


@pytest.fixture(autouse=True)
def registered(monkeypatch):
    monkeypatch.setattr(
        lake, "get_meta", lambda _: {"catalog": "commerce", "schema_name": "retail"}
    )


def read(db, sql=SQL, version=None, kind="delta", table="retail.orders"):
    body = lake.LakeQuery(
        conn_id="test", format=kind, sql=sql, version=version, table=table, limit=30
    )
    return lake.bound_statement(db, body, ["id", "amount"])


@pytest.mark.parametrize(
    ("kind", "token", "suffix"),
    [("delta", "0", "history"), ("iceberg", SNAPSHOT, "refs")],
)
def test_current_uses_main_and_binds_before_read(kind, token, suffix):
    db = Catalog([[token]])
    sql, resolved = read(db, kind=kind)
    assert resolved == token
    assert (
        sql
        == f"SELECT SUM(amount) FROM retail.orders FOR VERSION AS OF {token} LIMIT 31"
    )
    (probe,) = db.statements
    assert f'"commerce"."retail"."orders${suffix}"' in probe
    assert ("name = 'main'" if kind == "iceberg" else "ORDER BY version DESC") in probe
    # A row policy rewrite must preserve the physical version.
    scoped = inject_row_filters(sql, {"orders": "id = 1"}, "trino")
    assert f"FOR VERSION AS OF {token}" in scoped
    assert "WHERE id = 1" in scoped


@pytest.mark.parametrize(
    ("kind", "token", "suffix"),
    [("iceberg", SNAPSHOT, "snapshots"), ("delta", "0", "history")],
)
def test_field_inline_or_both_are_equivalent(kind, token, suffix):
    db = Catalog([[token]])
    clause = f" FOR VERSION AS OF {token}"
    query, actual = read(db, SQL + clause, kind=kind)
    assert actual == token
    assert read(db, version=token, kind=kind) == (query, actual)
    assert read(db, SQL + clause, token, kind) == (query, actual)
    match = (
        f"version >= {token} ORDER BY version ASC LIMIT 2"
        if kind == "delta"
        else f"snapshot_id = {token} LIMIT 1"
    )
    assert all(f'orders${suffix}" WHERE {match}' in s for s in db.statements)


@pytest.mark.parametrize("token", ["-1", "4.0", " 0", "01", "1e2", "", 5, False])
def test_no_lossy_input(token):
    with pytest.raises(ValidationError):
        read(Catalog([]), version=token)


@pytest.mark.parametrize(
    ("sql", "field"),
    [
        (SQL + " FOR VERSION AS OF 0", "1"),
        (SQL, "9223372036854775808"),
        (SQL + " FOR VERSION AS OF '1'", None),
        (SQL + " FOR TIMESTAMP AS OF 1", None),
        (SQL + " FOR VERSION AS OF 1.5", None),
        (SQL + " FOR VERSION AS OF -1", None),
        ("SELECT * FROM another.retail.orders FOR VERSION AS OF 1", None),
        ("SELECT old_field FROM retail.orders FOR VERSION AS OF 1", None),
        ("SELECT * FROM retail.orders JOIN retail.others ON true", None),
    ],
)
def test_invalid_selection_stops_before_metadata(sql, field):
    db = Catalog([["1"]])
    with pytest.raises(HTTPException) as exc:
        read(db, sql, version=field)
    assert exc.value.status_code == 422 and not db.statements


@pytest.mark.parametrize(
    "rows", [[], [["9"]], [["NULL"]], [["0"], ["0"]], [["9223372036854775808"]]]
)
def test_expired_changed_or_invalid_never_falls_back(rows):
    db = Catalog(rows)
    with pytest.raises(HTTPException) as exc:
        read(db, version="0")
    assert exc.value.status_code == (410 if not rows or rows == [["9"]] else 409)
    assert len(db.statements) == 1 and "WHERE version >= 0" in db.statements[0]


def test_metadata_refusal_stays_private():
    db = Catalog([["0"]])
    db.error = "sensitive driver detail"
    with pytest.raises(HTTPException) as exc:
        read(db)
    assert exc.value.status_code == 409 and "sensitive" not in exc.value.detail
    db.error = None
    db.caveats = ["mask applied"]
    with pytest.raises(HTTPException):
        read(db)


def test_star_expands_to_authorized_names_and_preserves_tighter_limit():
    sql, _ = read(Catalog([["0"]]), "SELECT * FROM retail.orders LIMIT 7", "0")
    assert sql == 'SELECT "id", "amount" FROM retail.orders FOR VERSION AS OF 0 LIMIT 7'
    sql, _ = read(Catalog([["0"]]), "SELECT count(*) FROM retail.orders", "0")
    assert "COUNT(*)" in sql


class Retained(Catalog):
    def __init__(self, fields=("amount",), answer="True"):
        super().__init__([["0"], ["1"]])
        self.fields = fields
        self.answer = answer

    def execute_bounded(self, name, sql, n, *, internal=False):
        if "$history" in sql:
            return super().execute_bounded(name, sql, n, internal=internal)
        self.statements.append(sql)
        if "$partitions" in sql:
            assert name == "__metadata__" and internal and "(p.data).*" in sql
            return SimpleNamespace(
                columns=self.fields, rows=[], row_count=0, error=None, caveats=[]
            )
        assert name == "lakehouse_retention" and not internal and n == 1
        return SimpleNamespace(
            rows=[[self.answer]], row_count=1, error=None, caveats=[]
        )


def test_historical_count_checks_physical_files_with_current_access():
    db = Retained()
    sql, version = read(db, "SELECT COUNT(*) FROM retail.orders", "0")
    assert version == "0" and "COUNT(*)" in sql
    assert len(db.statements) == 3
    assert 'count_if("amount" IS NULL)' in db.statements[-1]
    assert db.statements[-1].endswith("FOR VERSION AS OF 0")


@pytest.mark.parametrize(
    "fields,answer",
    [
        ((), "True"),
        (("dropped",), "True"),
        (("amount",), "False"),
        (("amount",), "NULL"),
    ],
)
def test_unverifiable_files_do_not_return_log_counts(fields, answer):
    with pytest.raises(HTTPException) as exc:
        read(Retained(fields, answer), "SELECT COUNT(*) FROM retail.orders", "0")
    assert exc.value.status_code == 409

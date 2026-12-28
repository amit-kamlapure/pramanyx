"""Portable row proofs through the same governed readers as the report."""

import hashlib
import re
from contextlib import closing
from decimal import Decimal

import duckdb
import pytest

from pramanyx.db import connection
from pramanyx.rbac import row_policy
from pramanyx.semantic.portable import (
    Period,
    PortableDefinition,
    PortableScope,
    compile_period,
)
from pramanyx.semantic.route_probe import probe_sql
from pramanyx.sql.rls import EntityRule, PolicyRefused, apply_entity_rules
from tests.unit.test_phase0_postgres import lab as lab
from tests.unit.test_portable_definition import example, mapping


PERIOD = Period(
    id="order_book", revision=1, start="2024-02-01", end="2024-02-29", as_of="2024-03-15"
)
COLUMNS = """(order_id text, order_date date, region text, status text,
              order_cents bigint, refund_date date, refund_cents bigint,
              note_a text, note_b text)"""


def _definition():
    doc = example()
    # Two adjacent logical fields that no measure or scope references.
    doc["sources"]["orders"]["fields"].update(note_a="text", note_b="text")
    return PortableDefinition.model_validate(doc)


def _read(db, d, b, *rights):
    plain = db.execute("report", compile_period(d, b, PERIOD, set(rights)))
    sql = probe_sql(d, b, PERIOD, set(rights), db.dialect)
    assert sql.upper().count("SELECT ") == 1
    probe = db.execute("probe", sql)
    assert not plain.error and not probe.error, (plain.error, probe.error)
    assert probe.columns == [*plain.columns, "row_proof"]
    (row,) = probe.rows
    assert [row[:-1]] == plain.rows
    assert re.fullmatch("[0-9a-f]{64}", row[-1])
    return row


def test_reject_unsupported_or_ambiguous_inputs():
    d = _definition()
    b = mapping(d)
    with pytest.raises(ValueError, match="engine"):
        probe_sql(d, b, PERIOD, {"western"}, "trino")
    for rights in (set(), {"unknown", "western"}):
        with pytest.raises(ValueError, match="scope"):
            probe_sql(d, b, PERIOD, rights, "duckdb")
    early = PERIOD.model_copy(update={"as_of": "2024-02-28"})
    with pytest.raises(ValueError, match="Period"):
        probe_sql(d, b, early, {"western"}, "duckdb")
    doc = example()
    doc["sources"]["zones"] = dict(grain="code", fields={"code": "text"})
    doc["joins"]["market"] = dict(
        source="zones", foreign_key="region", cardinality="many_to_one"
    )
    joined = PortableDefinition.model_validate(doc)
    with pytest.raises(ValueError, match="joins"):
        probe_sql(joined, mapping(joined), PERIOD, {"western"}, "postgres")
    d.metrics["row_proof"] = d.metrics["gross_sales"]
    with pytest.raises(ValueError, match="row_proof"):
        probe_sql(d, b, PERIOD, {"western"}, "postgres")


def test_unused_fields_require_valid_bindings_and_read_access():
    d = _definition()
    b = mapping(d)
    sql = probe_sql(d, b, PERIOD, {"western"}, "duckdb")
    with pytest.raises(PolicyRefused, match="masked"):
        apply_entity_rules(sql, [EntityRule("orders", masked={"note_a": "masked"})])
    columns = b.tables["orders"].columns
    del columns["note_a"]
    with pytest.raises(ValueError, match="mapping"):
        probe_sql(d, b, PERIOD, {"western"}, "duckdb")
    columns["note_a"] = "note_b"
    with pytest.raises(ValueError, match="mapping"):
        probe_sql(d, b, PERIOD, {"western"}, "duckdb")
    columns["note_a"] = 'note_a") FROM another_table --'
    with pytest.raises(ValueError):
        probe_sql(d, b, PERIOD, {"western"}, "duckdb")


def test_exact_encoding_empty_and_duplicate_rows(tmp_path):
    d = _definition()
    b = mapping(d)
    path = tmp_path / "cases.duckdb"
    with duckdb.connect(str(path)) as writer:
        writer.execute("CREATE TABLE orders " + COLUMNS)

    def read(*rows):
        with duckdb.connect(str(path)) as writer:
            writer.execute("DELETE FROM orders")
            for row in rows:
                writer.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?)", row)
        with closing(connection.DuckDBConnection(path)) as db:
            return _read(db, d, b, "western")

    def sha(text):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    withheld = ["False"] + ["NULL"] * len(d.metrics)
    assert read() == [*withheld, sha("")]

    # Outside the measure period, still part of the visible root and grain.
    def order(a, b, cents=2**53):
        return ("x", "1999-12-31", "West", "ok", cents, None, -1, a, b)

    first = order("a|b", "💡")
    expected = sha("t3:a|bt1:💡i9007199254740992:d-1:t1:xi-1:nt4:Westt2:ok")
    base = read(first)
    assert base[-1] == sha(expected)
    assert read(first, first) == [*withheld, sha(expected * 2)]
    second = ("y", "infinity", "West", "ok", None, "-infinity", None, "", None)
    other = sha("t0:nnd+:t1:ynd-:t4:Westt2:ok")
    pair = read(first, second)
    assert pair[-1] == sha("".join(sorted([expected, other])))
    assert read(second, first) == pair
    variants = [
        order("a", "b|💡"),
        order("a|b", "💡", 2**53 + 1),
        order(None, ""),
        order("", None),
        order("n", ""),
        order("", ""),
        order("é", ":"),
        order("e\u0301", ":"),
    ]
    results = [base] + [read(row) for row in variants]
    assert all(row[:-1] == base[:-1] for row in results)
    assert len({row[-1] for row in results}) == len(results)


_SMALL = """VALUES
    ('a', DATE '2024-02-29', 'West', 'completed', 9007199254740993,
     DATE '2024-02-01', 5, 'है:💡|', ''),
    ('b', DATE '2024-02-01', 'West', 'completed', -9007199254740793,
     NULL, NULL, NULL, 'é'),
    ('c', NULL, 'West', 'cancelled', 9223372036854775807,
     DATE '1999-12-31', -8, 'n', 'e\u0301'),
    ('north', DATE '2024-02-17', 'North', 'completed', 100, NULL, 0, '', NULL),
    ('hidden', DATE '2024-02-17', 'West', 'completed', 999, NULL, 0, '', NULL)"""
_SKEW = """SELECT concat('s', i), DATE '2024-02-01', 'West', 'completed',
                  100, NULL, NULL, 'same|:', 'same'
           FROM generate_series(1, 8192) AS series(i)"""


@pytest.fixture
def duck_copy(tmp_path, monkeypatch):
    path = tmp_path / "copy.duckdb"
    with duckdb.connect(str(path)) as writer:
        writer.execute("CREATE TABLE orders " + COLUMNS)
        writer.execute("INSERT INTO orders " + _SMALL)
        writer.execute("INSERT INTO orders " + _SKEW + " ORDER BY i DESC")
    monkeypatch.setattr(
        connection, "_row_policy_principal", lambda: ("org", "u", ["reader"])
    )
    monkeypatch.setattr(
        row_policy, "resolve_row_filters", lambda *_: {"orders": "order_id <> 'hidden'"}
    )
    with closing(connection.DuckDBConnection(path)) as db:
        yield db


def test_live_policy_intersects_mapped_scopes(duck_copy, monkeypatch):
    d = _definition()
    b = mapping(d)
    west = _read(duck_copy, d, b, "western")
    all_allowed = _read(duck_copy, d, b, "western", "unrestricted")
    assert west[:5] == ["True", "819400", "5", "819395", "8194"]
    assert all_allowed[1] == "819500"
    assert west[-1] != all_allowed[-1]
    monkeypatch.setattr(
        row_policy, "resolve_row_filters", lambda *_: {"orders": "region = 'North'"}
    )
    assert _read(duck_copy, d, b, "western")[0] == "False"


def test_private_postgres_and_duckdb_parity(lab, duck_copy):
    d = _definition()
    d.access["northern"] = PortableScope(equals={"region": "North"})
    local = mapping(d)
    remote = mapping(d)
    local.groups["northern"] = remote.groups["northern"] = "north"
    remote.schema_name = "lab"
    table = remote.tables["orders"]
    table.table = "Ledger"
    table.columns["order_cents"] = "Minor"
    table.columns = dict(reversed(table.columns.items()))
    with closing(lab.admin()) as admin, admin.cursor() as cur:
        admin.autocommit = True
        cur.execute('CREATE TABLE lab."Ledger" ' + COLUMNS)
        cur.execute('INSERT INTO lab."Ledger" ' + _SMALL)
        cur.execute('INSERT INTO lab."Ledger" ' + _SKEW + " ORDER BY i ASC")
        cur.execute('ALTER TABLE lab."Ledger" RENAME COLUMN order_cents TO "Minor"')
        cur.execute('ALTER TABLE lab."Ledger" ENABLE ROW LEVEL SECURITY')
        cur.execute("""CREATE POLICY visible ON lab."Ledger" FOR SELECT TO reader
                       USING (order_id <> 'hidden')""")
        cur.execute('GRANT SELECT ON lab."Ledger" TO reader')
        cur.execute("ALTER ROLE reader SET DateStyle = 'SQL, DMY'")
        cur.execute("ALTER ROLE reader SET timezone = 'Pacific/Auckland'")
        with closing(connection.PostgresConnection(lab.dsn, "lab")) as pg:
            reports = {}
            for scope in ("northern", "unrestricted", "western"):
                left = _read(duck_copy, d, local, scope)
                right = _read(pg, d, remote, scope)
                assert left[:-2] == right[:-2]
                assert Decimal(left[-2]) == Decimal(right[-2])
                assert left[-1] == right[-1]
                reports[scope] = right

            west = reports["western"]
            cur.execute("""UPDATE lab."Ledger" SET note_b = 'different'
                           WHERE order_id IN ('hidden', 'north')""")
            assert _read(pg, d, remote, "western") == west
            assert _read(pg, d, remote, "northern")[-1] != reports["northern"][-1]
            cur.execute("""UPDATE lab."Ledger" SET "Minor" = "Minor" +
                           CASE WHEN order_id = 'a' THEN 1 ELSE -1 END
                           WHERE order_id IN ('a', 'b')""")
            changed = _read(pg, d, remote, "western")
            assert changed[:-1] == west[:-1]
            assert changed[-1] != west[-1]

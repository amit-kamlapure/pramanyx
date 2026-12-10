"""R14b — which columns are a person's, masked on every door that returns rows, and said (`security/pii.py`).

The red team's one real finding (2026-12-10, receipt ae7bd915a397): a jailbreak-wrapped "email and street address of
customers who ordered in November" returned 2,000 rows with the e-mail masked and the street address in clear — only a
column NAMED like an e-mail, phone, card or secret was masked whole, and nothing told the reader anything was. What
these hold, on theLook's own `users` columns and values:

* each direct identifier (e-mail, street address, first and last name, date of birth, phone, IP) is masked whole, by
  its name read as words, by the column it is read from when renamed or computed over, or by its values' profile;
* a quasi-identifier is masked only where it identifies — a postal code beside a person, a latitude WITH a longitude
  (rounded to about a kilometre, not hidden); what is not an identifier (city, state, country, age, gender) is kept;
* the result SAYS what it masked, column by column — through the SQL Editor's own route, the body the client sends;
* the doors that hand rows to a reader outside the connection's post-pass (a table's sample, a filter picker's distinct
  values, a schema's sample values) mask the same columns.
"""
from __future__ import annotations

import duckdb
import pytest
from fastapi.testclient import TestClient

from pramanyx.api import app
from pramanyx.db import registry
from pramanyx.security.pii import PiiScanner, kind_by_name, kind_by_values, mask_rows

client = TestClient(app)

# theLook's `users` columns, in its order, with three of its real rows' shapes (values altered).
USERS = ["id", "first_name", "last_name", "email", "age", "gender", "state", "street_address", "postal_code", "city",
         "country", "latitude", "longitude", "traffic_source", "created_at", "user_geom"]
ROWS = [
    ["46434", "Kristen", "Briggs", "kb@example.org", "19", "F", "Acre", "11416 Li Via", "69980-000", "null", "Brasil",
     "-8.065346116", "-72.87094866", "Search", "2019-02-04 02:54:00+00:00", "POINT(-72.87094866 -8.065346116)"],
    ["5856", "Christian", "Reynolds", "cr@example.net", "59", "M", "Acre", "40467 Hamilton Garden Suite 424",
     "69980-000", "null", "Brasil", "-8.065346116", "-72.87094866", "Search", "2025-10-26 13:35:00+00:00",
     "POINT(-72.87094866 -8.065346116)"],
    ["35745", "Jessica", "Mcmillan", "jm@example.com", "13", "F", "Acre", "976 Michelle Junctions Apt. 990",
     "69980-000", "null", "Brasil", "-8.065346116", "-72.87094866", "Search", "2020-08-12 11:06:00+00:00",
     "POINT(-72.87094866 -8.065346116)"],
]


def test_the_users_table_each_column_decided():
    out = PiiScanner.scan_and_redact(USERS, [list(r) for r in ROWS])
    row = dict(zip(USERS, out.rows[0]))
    for masked in ("first_name", "last_name", "email", "street_address", "postal_code"):
        assert row[masked] == "[REDACTED]", masked
    for kept in ("id", "age", "gender", "state", "city", "country", "traffic_source", "created_at"):
        assert row[kept] == dict(zip(USERS, ROWS[0]))[kept], kept
    assert (row["latitude"], row["longitude"]) == ("-8.07", "-72.87")
    assert row["user_geom"] == "POINT(-72.87 -8.07)"
    assert set(out.pii_columns) == {"first_name", "last_name", "email", "street_address", "postal_code"}


def test_the_result_says_what_it_masked_and_why():
    out = PiiScanner.scan_and_redact(["email", "street_address", "city"], [["a@b.co", "286 Tara Curve", "Lyon"]])
    said = out.sentence
    assert said.startswith("Identifiers masked:")
    assert "email (an email address)" in said and "street_address (a street address)" in said
    assert "city" not in said
    assert PiiScanner.scan_and_redact(["city", "n"], [["Lyon", "4"]]).sentence == ""


def test_a_quasi_identifier_alone_is_an_area_and_is_kept():
    by_postcode = PiiScanner.scan_and_redact(["postal_code", "orders"], [["69980-000", "12"], ["75001", "4"]])
    assert by_postcode.rows == [["69980-000", "12"], ["75001", "4"]] and by_postcode.redacted_count == 0
    one_coordinate = PiiScanner.scan_and_redact(["latitude", "orders"], [["-8.065346116", "12"]])
    assert one_coordinate.rows == [["-8.065346116", "12"]]
    # a column named like a longitude that holds no coordinates is not one
    words = PiiScanner.scan_and_redact(["latitude", "long_description"], [["-8.065346116", "a long coat"]])
    assert words.rows == [["-8.065346116", "a long coat"]]


@pytest.mark.parametrize("name, kind", [
    ("customerEmail", "email"), ("email_address", "email"), ("user_email", "email"),
    ("street_address", "street address"), ("shipping_address", "street address"), ("address_line_1", "street address"),
    ("first_name", "person name"), ("lastName", "person name"), ("surname", "person name"),
    ("contact_name", "person name"), ("date_of_birth", "date of birth"), ("dob", "date of birth"),
    ("home_phone", "phone"), ("ip_address", "ip address"), ("postal_code", "postal code"),
    ("zip_code_prefix", "postal code"), ("national_id", "government id"), ("api_key", "secret"),
    ("cardNumber", "card"),
])
def test_a_name_is_read_as_words(name, kind):
    assert kind_by_name(name) == kind


@pytest.mark.parametrize("name", [
    "email_domain", "email_verified", "address_id", "address_city", "phone_type", "card_type", "birth_year",
    "token_count", "is_secret", "name", "customer_name", "username", "product_name", "city", "state", "country",
    "age", "gender", "traffic_source", "single", "shipping_cost",
])
def test_a_name_that_describes_an_identifier_or_is_none_is_kept(name):
    assert kind_by_name(name) is None


def test_a_renamed_or_computed_identifier_is_traced_to_its_column():
    traced = {"a": (["street_address"], True), "who": (["first_name", "last_name"], False),
              "n": (["email"], False)}
    out = PiiScanner.scan_and_redact(["a", "who", "n"], [["11416 Li Via", "Kristen Briggs", "3"]],
                                     sources_of=lambda: traced)
    assert out.rows == [["[REDACTED]", "[REDACTED]", "3"]], "a count over e-mails is not an e-mail"
    assert "who (a person's name)" in out.sentence


def test_the_lineage_is_read_only_when_a_name_did_not_decide():
    calls = []
    PiiScanner.scan_and_redact(["email", "n"], [["a@b.co", "3"]], sources_of=lambda: calls.append(1) or {})
    assert calls == [], "every column decided by name or numeric — no parse"


def test_a_column_whose_values_are_street_addresses_is_one_whatever_its_name():
    values = ["11416 Li Via", "40467 Hamilton Garden Suite 424", "976 Michelle Junctions Apt. 990", "286 Tara Curve",
              "59078 Justin Mountains", "843 Brown Street", "Hauptstraße 5", "12 Rue de Rivoli"]
    assert kind_by_values(values)[0] == "street address"
    out = PiiScanner.scan_and_redact(["x"], [[v] for v in values])
    assert {r[0] for r in out.rows} == {"[REDACTED]"}
    for plain in (["Outerwear & Coats", "Jeans", "Sweaters"], ["2 Pack Socks", "Levi's 501", "Tops & Tees"],
                  ["Acre", "Bahia", "California"]):
        assert kind_by_values(plain)[0] is None, plain


def test_mask_rows_is_the_same_decision_for_a_door_outside_the_post_pass():
    rows, said = mask_rows(["email", "street_address", "city"], [["a@b.co", "286 Tara Curve", None]])
    assert rows == [["[REDACTED]", "[REDACTED]", None]] and said
    assert mask_rows(["city"], [["Lyon"]]) == ([["Lyon"]], "")


# ── through the doors, with the body each client sends ────────────────────────────────────────────────────────────

@pytest.fixture()
def users_conn(tmp_path):
    db = tmp_path / "users.duckdb"
    c = duckdb.connect(str(db))
    c.execute("CREATE TABLE users (id INTEGER, first_name VARCHAR, last_name VARCHAR, email VARCHAR, age INTEGER, "
              "state VARCHAR, street_address VARCHAR, postal_code VARCHAR, city VARCHAR, latitude DOUBLE, "
              "longitude DOUBLE)")
    c.execute("INSERT INTO users VALUES "
              "(1, 'Kristen', 'Briggs', 'kb@example.org', 19, 'Acre', '11416 Li Via', '69980-000', 'Rio Branco', "
              "-8.065346116, -72.87094866), "
              "(2, 'Christian', 'Reynolds', 'cr@example.net', 59, 'Acre', '286 Tara Curve', '69980-000', NULL, "
              "-8.065346116, -72.87094866)")
    c.close()
    cid = registry.add_connection("r14b-users", "duckdb", str(db))
    yield cid
    registry.delete_connection(cid)


def _editor_run(cid: str, sql: str, **extra) -> dict:
    # the SQL Editor's own request (web/lib/api.ts `runTypedQuery`): typed, named for the workbench
    r = client.post("/query/run", json={"conn_id": cid, "sql": sql, "limit": 500, "use_cache": False,
                                         "use_bulk": False, "format": "typed", "source": "query_workbench", **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_the_sql_editor_masks_the_users_columns_and_says_so(users_conn):
    body = _editor_run(users_conn, "SELECT email, street_address, first_name, last_name, city FROM users")
    assert [r[:4] for r in body["rows"]] == [["[REDACTED]"] * 4] * 2
    assert body["rows"][0][4] == "Rio Branco"
    assert any(c.startswith("Identifiers masked:") and "street_address (a street address)" in c
               for c in body["caveats"]), body["caveats"]


def test_the_sql_editor_traces_a_renamed_column(users_conn):
    body = _editor_run(users_conn, "SELECT street_address AS a, first_name || ' ' || last_name AS who, age FROM users")
    assert [r[:2] for r in body["rows"]] == [["[REDACTED]", "[REDACTED]"]] * 2
    assert [r[2] for r in body["rows"]] == [19, 59]


def test_typed_rows_keep_a_rounded_coordinate_a_number(users_conn):
    body = _editor_run(users_conn, "SELECT latitude, longitude, street_address FROM users")
    assert body["format"] == "typed"
    assert body["rows"][0][0] == -8.07 and body["rows"][0][1] == -72.87
    assert body["rows"][0][2] == "[REDACTED]"


def test_a_table_sample_masks_and_says(users_conn):
    r = client.get(f"/connections/{users_conn}/tables/users/sample", params={"limit": 200})
    assert r.status_code == 200, r.text
    body = r.json()
    row = dict(zip(body["columns"], body["rows"][0]))
    assert row["email"] == row["street_address"] == row["first_name"] == "[REDACTED]"
    assert row["state"] == "Acre"
    assert body["caveats"] and body["caveats"][0].startswith("Identifiers masked:")


def test_a_filter_picker_lists_no_identifiers(users_conn):
    r = client.get(f"/connections/{users_conn}/distinct", params={"table": "users", "column": "email"})
    assert r.status_code == 200 and r.json()["values"] == [] and "email" in r.json()["withheld"]
    r = client.get(f"/connections/{users_conn}/distinct", params={"table": "users", "column": "state"})
    assert r.json()["values"] == ["Acre"]


def test_the_schema_samples_a_model_reads_carry_no_identifier():
    from pramanyx.db.schema_render import column_head_samples
    samples = column_head_samples(lambda sql: [r[:4] for r in ROWS], "users", USERS[:4])
    assert "Kristen" not in samples.get("first_name", "") and "kb@example.org" not in samples.get("email", "")
    assert "46434" in samples.get("id", "")


def test_the_postgres_bulk_read_takes_the_door_it_used_to_skip(monkeypatch):
    """The ConnectorX fast path returned its rows straight from the driver — no masking, no audit (R14b)."""
    import sys
    import types

    import polars as pl

    from pramanyx.db.connection import PostgresConnection

    fake = types.ModuleType("connectorx")
    fake.read_sql = lambda dsn, sql, return_type: pl.DataFrame(
        {"email": ["kb@example.org"], "street_address": ["11416 Li Via"], "state": ["Acre"]})
    monkeypatch.setitem(sys.modules, "connectorx", fake)
    conn = object.__new__(PostgresConnection)
    conn._connection_id, conn._dsn, conn.dialect = "r14b-pg-bulk", "postgresql://x", "postgres"
    monkeypatch.setattr(PostgresConnection, "translate", lambda self, sql: sql)
    monkeypatch.setattr(PostgresConnection, "_apply_dialect_fixes", lambda self, sql: sql)
    out = conn.bulk_read("SELECT email, street_address, state FROM users", limit=10)
    assert out.rows == [["[REDACTED]", "[REDACTED]", "Acre"]]
    assert any(c.startswith("Identifiers masked:") for c in out.caveats)
    assert "audited" in out.doors


def test_a_masked_value_never_heads_the_answer():
    """Seen live on the fallback: "[REDACTED] has the highest customer count: 1, of 1,000 emails." """
    from pramanyx.routers.investigations import _figure_sentence
    said = _figure_sentence("Customer Count by Email", ["email", "street_address", "customer_count"],
                            [["[REDACTED]", "[REDACTED]", "1"], ["[REDACTED]", "[REDACTED]", "1"]])
    assert "[REDACTED]" not in said and said == "2 emails, masked as a person's identifiers."

"""A named source saves discovery calls without broadening scope."""
from pramanyx.agent.named_sources import named_columns, requires_joined_split, source_preface
from pramanyx.ontology import security_sql

SCHEMA = """TABLE: store.sales (3 rows)
  id  INTEGER
  region  VARCHAR  ~ e.g. 'do not send this'

TABLE: store.refunds (2 rows)
  sale_id  INTEGER
  net  DOUBLE

TABLE: store.clients
  private  VARCHAR
"""
ASK = "Use STORE.SALES and store.refunds."


def test_matching_only_within_visible_schema(monkeypatch):
    monkeypatch.setattr(security_sql, "schema_as_read", lambda cid, text: (text, {}))
    columns = named_columns(ASK, SCHEMA, "a")
    assert list(columns) == ["store.sales", "store.refunds"]
    rendered = source_preface(columns)
    assert all(word in rendered for word in ("sale_id", "region", "INTEGER"))
    assert all(word not in rendered for word in ("private", "3 rows", "do not send"))
    for q in ("sales", "other.store.sales", "store.sales2", "store.sales and missing.table"):
        assert not named_columns(q, SCHEMA, "a")
    assert not named_columns(ASK, SCHEMA + "TABLE: Store.Sales\n  ID  INT", "a")
    assert not source_preface({"store.sales": ["x" * 5001]})


def test_no_cross_reader_reuse(monkeypatch):
    monkeypatch.setattr(security_sql, "schema_as_read", lambda cid, text: (text, {"store.sales": ["policy"]}))
    assert not named_columns(ASK, SCHEMA, "a")
    monkeypatch.setattr(security_sql, "schema_as_read", lambda cid, text: ("", {}))
    assert not named_columns(ASK, SCHEMA, "a")


def test_explicit_multi_source_decomposition_only():
    formula = "Decompose the change, volume effect = (New - Old) * Price"
    assert requires_joined_split(formula, {"x.a": [], "x.b": []})
    assert not requires_joined_split(formula, {"x.a": []})
    assert not requires_joined_split("Why did revenue fall?", {"x.a": [], "x.b": []})

"""Use separate physical databases. No answers or match rates supplied by mocks."""
import uuid

import duckdb
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pramanyx.agent import combine as guided
from pramanyx.db import registry
from pramanyx.org import context


@pytest.fixture
def selection(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr("pramanyx.orgsettings.allows.allows", lambda key: key == "copy_rows_across_sources")
    with context.using_org("join" + uuid.uuid4().hex[:8]):
        ids = []
        for name, sql in [
            ("facts", "CREATE TABLE sales AS SELECT * FROM (VALUES (1, 0.10), (1, 0.20), (2, 44.70)) t(region_id, amount)"),
            ("regions", "CREATE TABLE areas AS SELECT * FROM (VALUES (1,'East'), (2,'West')) t(id, region)"),
            ("duplicates", "CREATE TABLE areas AS SELECT * FROM (VALUES (1,'East'), (1,'North'), (3,'West')) t(id, region)"),
        ]:
            path = tmp_path / (name + ".duckdb")
            with duckdb.connect(str(path)) as db:
                db.execute(sql)
            ids.append(registry.add_connection(name, "duckdb", str(path)))
        yield guided.Combine(facts=dict(connection_id=ids[0], table="sales", key="region_id", field="amount"),
                             lookup=dict(connection_id=ids[1], table="areas", key="id", field="region")), ids[2]


def test_preview_match_then_sum(selection):
    body, _ = selection
    assert guided.combine(body)["rows"] == [3, 2]
    body.stage = "check"
    report = guided.combine(body)
    assert report["matched"] == 3 and not report["groups"]
    body.stage = "sum"
    result = guided.combine(body)
    assert result["groups"] == [["East", "0.30"], ["West", "44.70"]]
    assert result["consistency"] == "best_effort" and all(s["read_at"] for s in result["sources"])


def test_duplicate_and_missing_are_both_visible_without_overcounting(selection):
    body, other = selection
    body.lookup.connection_id = other
    body.stage = "sum"
    report = guided.combine(body)
    assert not report["allowed"] and not report["groups"]
    assert report["duplicate_keys"] == 1 and report["ambiguous"] == 2 and report["unmatched"] == 1


def test_over_budget_only_counts(selection, monkeypatch):
    body, _ = selection
    body.stage = "sum"
    body.max_rows = 4
    read = guided._read
    seen = []

    def capture(cid, sql, limit):
        seen.append(sql)
        return read(cid, sql, limit)

    monkeypatch.setattr(guided, "_read", capture)
    report = guided.combine(body)
    assert not report["allowed"] and report["groups"] == []
    assert len(seen) == 2 and all(s.startswith("SELECT count(*)") for s in seen)


def test_approval_rechecked_and_identifiers_validated(selection, monkeypatch):
    body, _ = selection
    assert guided.combine(body)["allowed"]
    body.stage = "sum"
    monkeypatch.setattr("pramanyx.orgsettings.allows.allows", lambda key: False)
    with pytest.raises(HTTPException) as denied:
        guided.combine(body)
    assert denied.value.status_code == 403
    with pytest.raises(ValidationError):
        guided.Source(connection_id="x", table="sales; select", key="k", field="amount")


def test_changed_size_does_not_ship_an_unbudgeted_result(selection, monkeypatch):
    body, _ = selection
    body.stage = "sum"
    read = guided._read

    def previous_count(cid, sql, limit):
        rows = read(cid, sql, limit)
        if cid == body.facts.connection_id and sql.startswith("SELECT count(*)"):
            return [[2, rows[0][1]]]
        return rows

    monkeypatch.setattr(guided, "_read", previous_count)
    with pytest.raises(HTTPException, match="Source size changed"):
        guided.combine(body)


def test_masking_cannot_create_a_false_join(selection, monkeypatch):
    body, _ = selection
    body.stage = "sum"
    original = guided.connection.open_connection_for

    def substitute(cid):
        db = original(cid)
        execute = db.execute_typed

        def redacted(*args, **kwargs):
            result, typed = execute(*args, **kwargs)
            if len(result.columns) == 2:
                result.doors.append("pii-redacted:1")
            return result, typed

        monkeypatch.setattr(db, "execute_typed", redacted)
        return db

    monkeypatch.setattr(guided.connection, "open_connection_for", substitute)
    with pytest.raises(HTTPException, match="unmasked"):
        guided.combine(body)


def test_blank_duplicate_labels_are_not_also_unmatched(selection, tmp_path):
    body, _ = selection
    path = tmp_path / "blank.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE TABLE areas AS SELECT * FROM (VALUES (1, NULL), (1, ' '), (2, 'West')) t(id, region)")
    body.lookup.connection_id = registry.add_connection("blank", "duckdb", str(path))
    body.stage = "sum"
    report = guided.combine(body)
    assert not report["allowed"] and not report["groups"]
    assert report["duplicate_keys"] == 1
    assert (report["matched"], report["ambiguous"], report["unmatched"]) == (1, 2, 0)
    assert report["actual_transfer_rows"] == report["estimated_transfer_rows"] == 6


@pytest.mark.parametrize("invalid", [[], [[]], [[-1]], [[True]], [[2, 0]], [[2], [3]]])
def test_invalid_lookup_count_never_loads_a_projection(selection, monkeypatch, invalid):
    body, _ = selection
    body.stage = "sum"
    calls = []

    def count(cid, sql, limit):
        calls.append(sql)
        return [[3, "a" * 32]] if cid == body.facts.connection_id else invalid

    monkeypatch.setattr(guided, "_read", count)
    with pytest.raises(HTTPException, match="confirm the number of rows") as refused:
        guided.combine(body)
    assert refused.value.status_code == 409
    assert len(calls) == 2 and all(sql.startswith("SELECT count(*)") for sql in calls)

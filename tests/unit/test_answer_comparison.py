"""Immutable answer evidence and visibility boundaries."""
from uuid import uuid4

import pytest

from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import reset_actor, set_actor, using_org
from pramanyx.semantic.answer_comparison import attribution, capture, choices, compare
from pramanyx.workspace.context import workspace_scope


@pytest.fixture
def save():
    conn = uuid4().hex

    def write(rows, **changes):
        plan = {"id": "v1", "metric": "sales", "unit": "USD", "cut": {}, **changes}
        payload = {"semantic_plan": plan, **attribution(None, None, "")}
        key = Ledger.default().artifact_write("chat_answer", uuid4().hex, payload, conn_id=conn)
        capture(key, plan, rows)
        return key

    write.conn = conn
    return write


def test_grouped_changes(save):
    cut = {"by": ["city"]}
    a = save([["A", 2], ["B", 0], ["C", None], ["D", "0.01"]], cut=cut)
    b = save([["C", 0], ["A", "2.0"], ["E", None], ["D", "0.03"]], cut=cut)
    result = compare(a, b)
    assert [(r["group"], r["state"], r["delta"]) for r in result["rows"]] == [
        (["B"], "removed", None), (["C"], "matched", None), (["D"], "matched", "0.02"), (["E"], "added", None)]
    assert "same plan" in result["note"]
    assert "agree" in compare(save([[None]]), save([[None]]))["note"]


@pytest.mark.parametrize("change", [{"unit": "kg"}, {"metric": "tax"}, {"cut": {"grain": "month"}},
                                    {"cut": {"by": ["region"]}}])
def test_no_invalid_subtraction(save, change):
    result = compare(save([[0]]), save([[3]], **change))
    assert result["rows"] == [] and result["left"]["value"] == "0"
    assert "misleading" in result["note"]


def test_incomplete_evidence(save):
    a = save([[3]])
    for rows in (None, [["a", 4], ["a", 5]], [["bad"]]):
        assert "unavailable" in compare(a, save(rows))["note"]
    many = [[str(i), i] for i in range(1001)]
    assert "1,000" in compare(save(many), save(many))["note"]


def test_revision_evidence_and_search(save):
    a = save([[1]], filters=["paid"], ontology="a", policy="one")
    b = save([[2]], filters=[], ontology="b", policy="two", id="v2")
    assert {"Filters", "Ontology", "Policy fingerprint"} <= {c["field"] for c in compare(a, b)["changes"]}
    page = choices(save.conn.upper(), limit=1)
    assert page["items"][0]["id"] == b
    assert choices(save.conn, offset=page["next"])["items"][0]["id"] == a
    assert choices(a)["items"][0]["value"] == "1"


def test_isolation(save, monkeypatch):
    with workspace_scope("one"):
        a, b = save([[1]]), save([[2]])

        def denied():
            assert not choices(save.conn)["items"]
            with pytest.raises(LookupError):
                compare(a, b)

        with using_org("other"):
            denied()
        with workspace_scope("two"):
            denied()
        token = set_actor("user:other@example.com")
        try:
            denied()
        finally:
            reset_actor(token)
        monkeypatch.setattr("pramanyx.metastore.sync.accessible_catalog_ids", lambda _: None)
        assert compare(a, b)["rows"][0]["delta"] == "1"
        with monkeypatch.context() as altered:
            altered.setattr("pramanyx.db.connection.result_cache_tenancy", lambda: "changed")
            denied()
        monkeypatch.setattr("pramanyx.security.authz.org_visible_conn_ids", lambda: set())
        denied()


def test_old_revision_remains_selectable():
    ledger = Ledger.default()
    key = uuid4().hex
    payload = {"question": key, **attribution(None, None, "")}
    first, second = [ledger.artifact_write("chat_answer", key, payload, conn_id=key) for _ in range(2)]
    assert [a["id"] for a in choices(key)["items"]] == [second, first]
    assert [a["id"] for a in ledger.artifacts_of_kind("chat_answer", conn_id=key)] == [second]

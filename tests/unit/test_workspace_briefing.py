"""Workspace admission, generation, edit and scheduler contracts."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pramanyx.briefing import delivery, workspace as w
from pramanyx.briefing.models import BriefSubscription
from pramanyx.workspace.context import workspace_scope


@pytest.fixture
def catalog(monkeypatch):
    from pramanyx import metastore
    from pramanyx.db import registry
    from pramanyx.routers import datasets
    monkeypatch.setattr(metastore, "accessible_catalog_ids", lambda ws: {"one", "two", "off"} if ws == "retail" else set())
    monkeypatch.setattr(registry, "list_connections", lambda: [
        {"id": k, "name": k.title()} for k in ("one", "two", "off", "other")])
    monkeypatch.setattr(registry, "get_connection_settings", lambda k: {"briefings_enabled": k != "off"})
    rows = {"one": [{"name": "sales", "tables": [{"name": "orders"}, {"name": "private", "off": True}]},
                    {"name": "ledger", "tables": []},
                    {"name": "blocked", "off": True, "tables": []},
                    {"name": "nothing", "tables": [{"name": "secret", "off": True}]}],
            "two": [{"name": "only", "tables": [{"name": "events"}]}]}
    monkeypatch.setattr(datasets, "datasets", lambda k: {"connection_id": k, "schemas": rows[k]})
    return rows


def test_workspace_boundary_and_catalog(catalog):
    assert w.sources_for("retail") == [
        w.Source("one", "One", "sales", ("orders",)), w.Source("one", "One", "ledger"), w.Source("two", "Two", None)]
    with pytest.raises(LookupError):
        w.sources_for("unknown")
    with workspace_scope("elsewhere"), pytest.raises(LookupError):
        w.generate("retail", "yesterday", "sales")
    catalog["one"][0]["off"] = True
    assert len(w.sources_for("retail")) == 2


@pytest.fixture
def compose(catalog, monkeypatch):
    monkeypatch.setattr(w.guide, "current", lambda *args: (True, None))
    monkeypatch.setattr(w.ranges, "resolve_for", lambda c, p, **kw: (SimpleNamespace(key=p), ""))
    def report(c, spec, **kwargs):
        assert not kwargs["persist"]
        return {"scope": [w.current_org_id(), c, kwargs["scope_key"]], "period": {"covers": spec.key},
                "blocks": [{"type": "lead", "title": kwargs["schema"] or c},
                           {"id": "act", "type": "decision", "text": "Review"}]}
    monkeypatch.setattr(w.write, "compose", Mock(side_effect=report))
    monkeypatch.setattr(w.versions, "record", Mock(return_value={}))
    monkeypatch.setattr(w, "keep_entry", Mock())
    llm = Mock()
    llm.complete.return_value = w.EditorialOrder(lead=1, priorities=[2, 0, 1])
    return llm


@pytest.mark.parametrize("preset", ["yesterday", "last_week", "last_month", "last_year"])
def test_one_edit_distinct_scopes_and_coverage(compose, preset):
    parts = w.generate("retail", preset, "sales", llm=compose)
    assert [s.schema for s, _, _ in parts] == ["ledger", "sales", None]
    assert [e["workspace_issue"]["priorities"]["act"] for _, _, e in parts] == [2, 1, 0]
    assert len({e["workspace_issue"]["id"] for _, _, e in parts}) == 1
    assert len({call.args[0] for call in w.keep_entry.call_args_list}) == 3
    assert all(call.args[0].endswith(f"#{preset}@sales") for call in w.keep_entry.call_args_list)
    compose.complete.assert_called_once()
    assert w.write.compose.call_count == 3
    assert w.write.compose.call_args_list[0].kwargs["tables"] == ("orders",)


def test_invalid_editor_result_and_scope_drift_do_not_publish(compose, catalog):
    compose.complete.return_value = w.EditorialOrder(lead=9, priorities=[])
    with pytest.raises(LookupError, match="unknown story"):
        w.generate("retail", "yesterday", "", llm=compose)
    def revoke(**kw):
        catalog["one"][1]["off"] = True
        return w.EditorialOrder(lead=0, priorities=[0, 1, 2])
    compose.complete.side_effect = revoke
    with pytest.raises(LookupError, match="Catalog changed"):
        w.generate("retail", "yesterday", "", llm=compose)
    w.keep_entry.assert_not_called()


def test_missing_guide_is_explicit_before_any_model_spend(compose, monkeypatch):
    monkeypatch.setattr(w.guide, "current", lambda c, s: (None if s == "ledger" else True, None))
    with pytest.raises(LookupError, match="ledger"):
        w.generate("retail", "yesterday", "", llm=compose)
    w.write.compose.assert_not_called()


def test_scheduled_in_app_run_uses_current_catalog_and_no_external_send(monkeypatch, catalog, compose):
    from pramanyx.llm import provider
    from pramanyx.notifications import executor
    monkeypatch.setattr(provider, "get_provider", lambda role: compose)
    monkeypatch.setattr(executor, "fire_action", Mock())
    sub = BriefSubscription(conn_id="one", name="Retail", period="month", reader="group:sales",
                            workspace_id="retail", content="briefing", workspace_wide=True)
    result = delivery.deliver_subscription(sub, persist=False)
    assert result["status"] == "ok" and not result["sent"]
    assert "3 sources" in result["summary"]
    assert w.write.compose.call_args.kwargs["reader_id"] == "sales"
    assert w.write.compose.call_args.args[1].key == "last_month"
    catalog["one"][0]["off"] = True
    compose.complete.return_value = w.EditorialOrder(lead=1, priorities=[0, 1])
    result = delivery.deliver_subscription(sub, persist=False)
    assert result["status"] == "ok" and "2 sources" in result["summary"]
    executor.fire_action.assert_not_called()


def test_one_heartbeat_rule_survives_removing_a_catalog(monkeypatch):
    from pramanyx import metastore
    from pramanyx.automations import adopt
    from pramanyx.briefing import store
    sub = BriefSubscription(id="first", name="Daily", period="day", conn_id="one", workspace_id="retail",
                            content="briefing", workspace_wide=True)
    rows = [sub.to_dict(), {"id": "legacy", "conn_id": "one"}]
    monkeypatch.setattr(store, "_load", lambda: rows)
    monkeypatch.setattr(store, "_save", lambda updated: rows.__setitem__(slice(None), updated))
    monkeypatch.setattr(metastore, "accessible_catalog_ids", lambda ws: {"one", "two"} if ws == "retail" else set())
    assert store.delete_for_connection("one") == 1
    saved, = store.list_subscriptions()
    assert saved.conn_id == "two"
    job = adopt.subscription_as_automation(saved)
    assert job.workspace_id == "retail" and job.id == "brief:first"
    assert len(job.effects) == 1 and job.effects[0].config["subscription_id"] == "first"


def test_source_read_respects_current_workspace_and_membership(monkeypatch, catalog):
    scope = w.scope_for("retail", "one", "sales")
    monkeypatch.setattr(w, "peek_entry", lambda key: {"scope": [w.current_org_id(), "one", scope]})
    with workspace_scope("retail"):
        assert w.saved_scope("retail", "one", "sales", "key", "legacy") == scope
        assert w.saved_scope("another", "one", "sales", "key", "legacy") == "legacy"
    with workspace_scope("another"):
        assert w.saved_scope("retail", "one", "sales", "key", "legacy") == "legacy"


def test_departure_hold_on_second_source_prevents_any_send(monkeypatch, compose):
    from pramanyx.govern import departure
    from pramanyx.llm import provider
    from pramanyx.notifications import executor, store
    monkeypatch.setattr(provider, "get_provider", lambda role: compose)
    monkeypatch.setattr(executor, "fire_action", Mock())
    monkeypatch.setattr(store, "get_trigger", lambda name: SimpleNamespace(enabled=True))
    monkeypatch.setattr(w.write, "departure_measurement", Mock())
    monkeypatch.setattr(w.write, "sheet_lines", Mock(return_value=[]))
    monkeypatch.setattr(delivery, "_checked_departure", Mock(return_value={"markdown": "Content", "held_lines": []}))
    gate = Mock(side_effect=lambda **kw: SimpleNamespace(held=kw["conn_id"] == "two",
                                                        reason_sentence=lambda: "restricted"))
    monkeypatch.setattr(departure, "gate_departure", gate)
    sub = BriefSubscription(conn_id="one", name="Retail", period="month", reader="group:sales",
                            workspace_id="retail", trigger_id="test", content="briefing", workspace_wide=True)
    result = delivery.deliver_subscription(sub, persist=False)
    assert result["status"] != "ok" and "restricted" in result["error"]
    assert {c.kwargs["conn_id"] for c in gate.call_args_list} == {"one", "two"}
    executor.fire_action.assert_not_called()

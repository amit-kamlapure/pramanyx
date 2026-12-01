"""An agent bound to a connection that is gone is not offered to delegate to (2026-12-01: "Olist Delivery Performance",
its connection removed, was offered on every theLook conversation); one with no binding, or a live one, still is."""
from __future__ import annotations

from types import SimpleNamespace

from pramanyx.agent import delegate_tool as D


def _agent(aid, conn):
    return SimpleNamespace(id=aid, name=aid, enabled=True, purpose="p", connection_id=conn, schema_scope="")


def test_only_agents_with_data_behind_them_are_offered(monkeypatch):
    monkeypatch.setattr("pramanyx.custom_agents.list_agents",
                        lambda: [_agent("gone", "olist"), _agent("live", "thelook"), _agent("unbound", "")])
    monkeypatch.setattr("pramanyx.db.registry.list_connections", lambda: [{"id": "thelook"}])
    assert [t["id"] for t in D.delegation_targets()] == ["live", "unbound"]

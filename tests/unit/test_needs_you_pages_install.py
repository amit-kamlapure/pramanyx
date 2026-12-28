"""The install's own pages, read into the one "Needs you" list (audit R9, 2026-12-09): each page's box by the same rule
the page used, a few named things a row each and many one counted row, the install-wide admin items only for an
organisation admin, and a slow box read in the background and said not read until it is."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from pramanyx.record import needs_you_pages as P
from pramanyx.waiting_pages import install as I

CONNS = {"c1": "theLook", "c2": "PostgreSQL"}
ADMIN_ONLY = ("security_audit", "spend", "access", "models", "owners")


def _scope(*, curator: bool = True, connections: dict | None = None):
    return NS(person="user:test", connections=dict(connections or CONNS), curator=curator, request=None)


def _ago(**kw) -> str:
    return (datetime.now(timezone.utc) - timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture(autouse=True)
def _fresh():
    for b in (I._AUDIT, I._DATASETS, I._SEARCH):
        b.forget()
    P._KEPT.forget()
    yield
    for b in (I._AUDIT, I._DATASETS, I._SEARCH):
        b.forget()


def _source(name: str) -> P.PageSource:
    return next(s for s in P.PAGE_SOURCES if s.source == name)


def test_every_page_box_is_registered_once_and_opens_its_page():
    names = [s.source for s in P.PAGE_SOURCES]
    for want in ("security_audit", "health", "spend", "access", "models", "integrations", "delivery", "catalog",
                 "documents", "owners"):
        assert names.count(want) == 1, want
    assert _source("delivery").page == "actions" and _source("documents").page == "documents"


# ── Security & Audit ───────────────────────────────────────────────────────────────────────────────────────────────


def _audit(monkeypatch, latest, blocked):
    """The audit log as the page reads it for ONE connection: its latest checks, its blocked ones on their own read."""
    from pramanyx.security.audit import AuditLogger

    def recent(limit=100, connection_id=None, verdict=None, label=None, org_id=None, **_):
        rows = blocked if verdict == "blocked" else latest
        return [r for r in rows if not connection_id or r.get("connection_id") == connection_id][:limit]
    monkeypatch.setattr(AuditLogger, "recent", classmethod(lambda cls, **kw: recent(**kw)))


def test_security_lists_flags_from_people_and_agents_and_this_weeks_blocks_per_connection(monkeypatch):
    def rec(i, hyp, verdict, ts, conn="c1", error=None):
        return {"id": f"a{i}", "ts": ts, "connection_id": conn, "hypothesis_id": hyp, "verdict": verdict,
                "error": error, "sql_digest": "SELECT 1"}
    latest = [rec(1, "query_workbench", "suspicious", _ago(hours=1)),
              rec(2, "__explorer__", "suspicious", _ago(hours=1)),          # the platform's own: not listed
              rec(3, "profile-calibrate", "suspicious", _ago(hours=2)),      # the platform's own too
              rec(4, "analyst", "suspicious", _ago(hours=3), conn="gone"),   # a connection out of view
              rec(5, "analyst", "safe", _ago(hours=3))]
    blocked = [rec(6, "query_builder", "blocked", _ago(days=1), conn="c2", error="DROP is not allowed"),
               rec(7, "query_workbench", "blocked", _ago(days=9), conn="c2")]   # older than the week
    _audit(monkeypatch, latest, blocked)
    flagged, blk = I._security(_scope(), set(CONNS))
    assert flagged["id"].startswith("flagged:c1:") and flagged["count"] == 1 and flagged["connection_id"] == "c1"
    assert flagged["title"] == "1 flagged query on theLook from people or agents"
    assert flagged["resolve"]["href"] == "?tab=security&conn=c1"      # the page reads the connection chosen
    assert blk["title"] == "1 query on PostgreSQL blocked this week" and "DROP is not allowed" in blk["line"]
    assert blk["resolve"]["href"] == "?tab=security&conn=c2"


def test_security_says_nothing_when_every_flag_is_the_platforms_own(monkeypatch):
    _audit(monkeypatch, [{"id": "x", "ts": _ago(hours=1), "connection_id": "c1", "hypothesis_id": "__monitor__",
                          "verdict": "suspicious", "error": None}], [])
    assert I._security(_scope(), set(CONNS)) == []
    assert I.platform_caller("__fed_driver__") and I.platform_caller("cb2_review")
    assert not I.platform_caller("query_builder") and not I.platform_caller("____")


# ── Health ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def _metric(name, status):
    return {"name": name, "label": name.replace("_", " ").title(), "status": status, "current": 1.0, "target": 2.0}


def test_health_lists_metrics_off_target_or_at_a_warning_by_connection(monkeypatch):
    monkeypatch.setattr(I, "_targeted", lambda cid: cid in ("c1", "c2"))
    cards = {"c1": [_metric("aov", "red"), _metric("margin", "yellow"), _metric("conv", "green"),
                    _metric("nope", "unknown")],
             "c2": [_metric(f"m{i}", "yellow") for i in range(4)] + [_metric("late", "red")]}
    monkeypatch.setattr(I, "_scorecard", lambda cid: ("2026-12-09T10:00:00Z", cards[cid]))
    rows = I._health(_scope(curator=False), set(CONNS))
    few = [r for r in rows if r["connection_id"] == "c1"]
    assert [r["title"] for r in few] == ["Aov is off target", "Margin is past its warning line"]
    assert few[0]["resolve"]["href"] == "?tab=health&conn=c1" and "scored at" in few[0]["line"]
    (many,) = [r for r in rows if r["connection_id"] == "c2"]
    assert many["count"] == 5 and many["title"] == "5 metrics on PostgreSQL off target or at a warning"
    assert many["line"].startswith("1 off target · Late")


def test_health_reads_no_warehouse_for_a_connection_with_no_target(monkeypatch):
    ran = []
    monkeypatch.setattr(I, "_targeted", lambda cid: False)
    monkeypatch.setattr(I, "_scorecard", lambda cid: ran.append(cid) or [])
    assert I._health(_scope(), set(CONNS)) == [] and ran == []


def test_health_reads_only_the_scorecard_the_page_made_never_the_warehouse(monkeypatch):
    """A read never builds (R9): the list reads `routers/metrics.SCORED`, which only the Health page's own route writes;
    a targeted connection Health has not scored is said not read, and nothing is run."""
    from pramanyx.routers import metrics as M
    monkeypatch.setattr(I, "_targeted", lambda cid: cid in ("c1", "c2"))
    monkeypatch.setattr(M, "get_health_scorecard", lambda cid: pytest.fail("the list ran the scorecard"))
    monkeypatch.setattr(M, "SCORED", {})
    pending = I._health(_scope(), set(CONNS))
    assert [(r["connection_id"], r["title"]) for r in pending] == [
        ("c1", "Check metric health"), ("c2", "Check metric health")]
    M.SCORED[(I._org(), "c1")] = ("2026-12-09T10:00:00Z", [_metric("aov", "red")])
    rows = I._health(_scope(), set(CONNS))
    assert [(r["connection_id"], r["title"]) for r in rows] == [
        ("c2", "Check metric health"), ("c1", "Aov is off target")]
    assert "scored at 2026-12-09 10:00 UTC" in rows[1]["line"]


def _usage(*rows):
    return {"axes": ["provider", "model"], "total_calls": sum(r["calls"] for r in rows), "rows": list(rows)}


def _urow(provider, model, calls, unpriced):
    return {"provider": provider, "model": model, "calls": calls, "unpriced_calls": unpriced, "cost_usd": 0.0}


def test_spend_says_unpriced_calls_and_a_missing_cap(monkeypatch):
    import pramanyx.govern.cap_store as caps
    monkeypatch.setattr(I, "_usage_by_model", lambda: _usage(
        _urow("chatgpt", "gpt-6.2-sol", 3384, 0), _urow("nvidia-nim", "nvidia/nemotron-3-ultra-550b-a55b", 564, 559)))
    monkeypatch.setattr(caps, "list_caps", lambda: [])
    unpriced, cap = I._spend(_scope(), set(CONNS))
    assert unpriced["title"] == "559 calls have no price, so the real spend is unknown" and unpriced["count"] == 559
    assert "nemotron" in unpriced["line"] and unpriced["resolve"]["href"] == "?tab=spend"
    assert cap["id"] == "no-cap"
    monkeypatch.setattr(caps, "list_caps", lambda: [NS(scope="org")])
    monkeypatch.setattr(I, "_usage_by_model", lambda: _usage(_urow("chatgpt", "gpt-6.2-sol", 10, 0)))
    assert I._spend(_scope(), set(CONNS)) == []


# ── Access ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def _groups(monkeypatch, members: dict):
    import pramanyx.rbac.groups as G
    monkeypatch.setattr(G, "list_groups", lambda org: [NS(id=g, name=g.replace("-", " ").title(), created_at="")
                                                       for g in members])
    monkeypatch.setattr(G, "list_members", lambda org, gid: members[gid])


def test_access_says_no_attribution_and_each_group_with_no_members(monkeypatch):
    import pramanyx.routers.admin as A
    monkeypatch.setattr(A, "list_users", lambda scan=5000: {"total_calls": 4408, "coverage": 0.0,
                                                            "oidc_configured": False})
    _groups(monkeypatch, {"finance": [], "leadership": ["user:ann"]})
    attribution, finance = I._access(_scope(), set(CONNS))
    assert attribution["title"] == "No recorded call carries a person (4,408 recorded)"
    assert attribution["resolve"]["href"] == "?tab=settings&layer=access"
    assert finance["id"] == "empty-group:finance" and finance["title"] == "Finance has no members"


def test_access_folds_many_empty_groups_into_one_counted_row(monkeypatch):
    import pramanyx.routers.admin as A
    monkeypatch.setattr(A, "list_users", lambda scan=5000: {"total_calls": 4408, "coverage": 0.6,
                                                            "unattributed_calls": 1763})
    _groups(monkeypatch, {g: [] for g in ("digital-and-growth", "finance", "leadership", "supply-chain")})
    (only,) = I._access(_scope(), set(CONNS))
    assert only["count"] == 4 and only["title"] == "4 function groups have no members"


def test_access_says_the_real_counts_when_most_calls_carry_no_person(monkeypatch):
    """Audit R11 — 1.3% attributed (59 of 4,408) read as nothing to set up: the rule asked for exactly 0%."""
    import pramanyx.routers.admin as A
    monkeypatch.setattr(A, "list_users", lambda scan=5000: {"total_calls": 4408, "coverage": 0.013,
                                                            "unattributed_calls": 4349})
    _groups(monkeypatch, {"finance": ["user:ann"]})
    (attribution,) = I._access(_scope(), set(CONNS))
    assert attribution["title"] == "4,349 of 4,408 recorded calls carry no person"
    assert attribution["line"].startswith("59 carry one.")


# ── Models ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def _llm_config(**over):
    cfg = {"backend": "nvidia-nim",
           "models": {"coder": "nvidia/nemotron-3-ultra-550b-a55b", "narrator": "nvidia/nemotron-3-ultra-550b-a55b",
                      "fast": "nvidia/nemotron-3-ultra-550b-a55b"},
           "fallback": {"backend": "nvidia-nim", "model": "nvidia/nemotron-3-ultra-550b-a55b", "chain": ["nvidia-nim"],
                        "active": False},
           "keys_set": {"openai": False, "nvidia-nim": True}, "keys_state": {"openai": "unset", "nvidia-nim": "set"},
           "needs_key": ["groq", "openai", "openrouter"], "sign_in_backends": ["chatgpt"],
           "chatgpt_plan": {"signed_in": False, "plan_usage": False, "ended": None},
           "providers": [{"id": "nvidia-nim", "name": "NVIDIA NIM", "key_state": "set"}]}
    cfg.update(over)
    return cfg


def test_models_reads_the_saved_binding_as_the_page_does(monkeypatch):
    import pramanyx.llm.provider as prov
    monkeypatch.setattr(I, "_usage_by_model", lambda: _usage(
        _urow("nvidia-nim", "nvidia/nemotron-3-ultra-550b-a55b", 564, 559),
        _urow("openrouter", "nvidia/nemotron-3-ultra-550b-a55b", 9, 9)))    # the same id on another provider: not bound
    monkeypatch.setattr(prov, "current_config", lambda: _llm_config())
    (price,) = I._models(_scope(), set(CONNS))       # the live install's one: a bound model with no price
    assert price["title"] == "nvidia/nemotron-3-ultra-550b-a55b has no price"
    assert "559 calls unpriced" in price["line"]
    assert price["resolve"]["href"] == "?tab=settings&layer=models"

    monkeypatch.setattr(I, "_usage_by_model", lambda: _usage())
    monkeypatch.setattr(prov, "current_config", lambda: _llm_config(
        backend="openai", models={"coder": "gpt-x", "narrator": "", "fast": ""},
        fallback={"backend": "openrouter", "model": "", "chain": ["openrouter"], "active": True}))
    ids = [r["id"] for r in I._models(_scope(), set(CONNS))]
    assert ids == ["key:openai:unset", "roles:narrator,fast", "fallback-model:openrouter", "fallback-key:openrouter",
                   "fallback-active"]

    monkeypatch.setattr(prov, "current_config", lambda: _llm_config(backend="chatgpt"))
    assert [r["title"] for r in I._models(_scope(), set(CONNS))] == ["Nobody is signed in to the ChatGPT plan"]


# ── Integrations ───────────────────────────────────────────────────────────────────────────────────────────────────


def _providers():
    return [
        {"id": "google", "name": "Google", "configured": True, "client_id_problem": "", "oauth_ready": True,
         "alt_door": "", "connection": {"status": "needs_reconnect", "updated_at": "2026-11-23T06:42:19Z"},
         "products": [{"id": "gmail", "connected": False}]},
        {"id": "slack", "name": "Slack", "configured": True, "client_id_problem": "", "oauth_ready": False,
         "alt_door": "slack_app", "connection": None, "products": []},
        {"id": "microsoft", "name": "Microsoft", "configured": True, "client_id_problem": "not a Microsoft client id",
         "oauth_ready": False, "alt_door": "", "connection": None, "products": []},
        {"id": "notion", "name": "Notion", "configured": True, "client_id_problem": "", "oauth_ready": True,
         "alt_door": "", "connection": None, "products": []},
    ]


def _slack(**over):
    s = {"bots": [{"id": "sb_1", "name": "Aughor", "enabled": True, "disabled_reason": "", "agent_id": "ua_1",
                   "connection_id": "c1", "listening": None, "liveness_hint": "not listening — start the supervisor"},
                  {"id": "sb_2", "name": "Ops", "enabled": False, "disabled_reason": "its token was revoked",
                   "agent_id": "ua_gone", "connection_id": "c1", "listening": None}],
         "supervisor": {"managed": False, "state": "off", "preconditions": [], "heartbeat": {"fresh": False}},
         "key_issued": True, "agents": [{"id": "ua_1", "name": "Analyst", "enabled": True, "connection_id": "c1"}]}
    s.update(over)
    return s


def test_integrations_reads_each_provider_and_the_slack_bots_as_the_page_does(monkeypatch):
    monkeypatch.setattr(I, "_catalog", lambda scope: _providers())
    monkeypatch.setattr(I, "_slack_state", lambda: _slack())
    ids = [r["id"] for r in I._integrations(_scope(), set(CONNS))]
    assert ids == ["reconnect:google", "client:microsoft", "half:notion", "bot-deaf:sb_1", "bot-refused:sb_2",
                   "bot-off:sb_2"]
    monkeypatch.setattr(I, "_slack_state", lambda: _slack(key_issued=False, supervisor={
        "managed": True, "state": "failed", "last_error": "exit 1", "preconditions": [], "heartbeat": None}))
    rows = I._integrations(_scope(), set(CONNS))
    assert "supervisor-down" in [r["id"] for r in rows] and "bot-deaf:sb_1" not in [r["id"] for r in rows]
    assert all(r["resolve"]["href"] == "?tab=settings&layer=integrations" for r in rows)


def test_a_viewer_sees_only_their_own_grants_on_integrations(monkeypatch):
    monkeypatch.setattr(I, "_catalog", lambda scope: _providers())
    monkeypatch.setattr(I, "_slack_state", lambda: pytest.fail("a viewer's list reads no Slack supervisor"))
    assert [r["id"] for r in I._integrations(_scope(curator=False), set(CONNS))] == ["reconnect:google", "half:notion"]


def test_binding_problem_is_the_pages_rule():
    agents = [{"id": "a", "name": "Analyst", "enabled": True, "connection_id": "c1"},
              {"id": "b", "name": "Off", "enabled": False}]
    name = CONNS.get
    assert I.binding_problem({"agent_id": ""}, agents, name) == ""
    assert "no longer exists" in I.binding_problem({"agent_id": "z"}, agents, name)
    assert "is disabled" in I.binding_problem({"agent_id": "b"}, agents, name)
    assert "bound to theLook but this bot asks on PostgreSQL" in I.binding_problem(
        {"agent_id": "a", "connection_id": "c2"}, agents, name)


# ── Delivery ───────────────────────────────────────────────────────────────────────────────────────────────────────


def _delivery(monkeypatch, triggers, logs):
    import pramanyx.notifications.store as S
    monkeypatch.setattr(S, "list_triggers", lambda: triggers)
    monkeypatch.setattr(S, "list_logs", lambda limit=100, trigger_id=None: logs[-limit:])


def test_delivery_lists_a_trigger_that_is_on_and_whose_last_send_failed(monkeypatch):
    trig = [NS(id="t1", name="Ops webhook", enabled=True), NS(id="t2", name="Quiet", enabled=False),
            NS(id="t3", name="Healthy", enabled=True)]
    logs = [{"id": "l1", "trigger_id": "t1", "status": "ok", "fired_at": "2026-12-01T10:00:00+00:00"},
            {"id": "l2", "trigger_id": "t1", "status": "failed", "error": "Connection refused",
             "fired_at": "2026-12-02T10:00:00+00:00"},
            {"id": "l3", "trigger_id": "t1", "status": "timeout", "fired_at": "2026-12-03T10:00:00+00:00"},
            {"id": "l4", "trigger_id": "t2", "status": "failed", "fired_at": "2026-12-03T10:00:00+00:00"},
            {"id": "l5", "trigger_id": "t3", "status": "failed", "fired_at": "2026-12-01T10:00:00+00:00"},
            {"id": "l6", "trigger_id": "t3", "status": "ok", "fired_at": "2026-12-04T10:00:00+00:00"}]
    _delivery(monkeypatch, trig, logs)
    (only,) = I._delivery(_scope(curator=False), set(CONNS))
    assert only["id"] == "t1:l3" and only["title"] == "Ops webhook · its last 2 sends failed"
    assert only["resolve"]["href"] == "?tab=actions"


# ── Catalog ────────────────────────────────────────────────────────────────────────────────────────────────────────


def _schema(name, *, set_layer=None, proposed="business", off=None, held=None, percent=50, tables=2):
    return {"name": name, "off": off, "layer": {"set": {"layer": set_layer} if set_layer else None,
                                                "proposed": {"layer": proposed} if proposed else None},
            "program": {"held": {"why": held} if held else None}, "maturity": {"percent": percent},
            "tables": [{"name": f"t{i}"} for i in range(tables)]}


def test_catalog_lists_layers_waiting_held_exploration_and_a_spent_budget(monkeypatch):
    spent = {"spent_out": True, "sentence": "0 of the organisation's 20,000,000 monthly tokens left"}
    views = {"c1": {"schemas": [_schema("lux", set_layer="business"), _schema("raw"),
                                _schema("gold", off={"table": "*"}), _schema("ops", held="the run failed three times")],
                    "budget": spent},
             "c2": {"schemas": [_schema("public", set_layer="business")], "budget": spent}}
    monkeypatch.setattr(I, "_catalog_reading", lambda cid: {"view": views[cid], "schemas": []})
    rows = I._catalog_rows(_scope(curator=False), set(CONNS))
    titles = [r["title"] for r in rows]
    assert "2 datasets on theLook wait for their layers" in titles        # raw and ops; gold is off
    assert "Exploration of theLook is held" in titles
    budget = [r for r in rows if r["id"].startswith("budget:")]
    assert len(budget) == 1 and budget[0]["connection_id"] == ""            # one budget, said once
    assert rows[0]["resolve"]["href"] == "?tab=catalog&conn=c1"


def test_catalog_finds_a_connection_listed_twice_and_calls_the_less_explored_the_copy(monkeypatch):
    tables = [{"name": "orders", "row_count": 120}, {"name": "users", "row_count": 30}]
    entries = [{"conn_id": "c1", "name": "theLook", "conn_type": "bigquery", "schemas": [{"name": "a", "tables": tables}]},
               {"conn_id": "c2", "name": "BigQuery", "conn_type": "bigquery",
                "schemas": [{"name": "b", "tables": [dict(t, name=f"x.{t['name'].upper()}") for t in tables]}]}]
    (d,) = I.find_duplicates(entries, {"c1": 10, "c2": 90}.get)
    assert (d["copy"]["id"], d["of"]["id"], d["tables"]) == ("c1", "c2", 2)
    (d,) = I.find_duplicates(entries, lambda cid: None)                     # neither read: the later one is the copy
    assert d["copy"]["id"] == "c2"
    entries[1]["conn_type"] = "duckdb"
    assert I.find_duplicates(entries, lambda cid: None) == []              # another type is not a copy
    import pramanyx.db.registry as R
    entries[1]["conn_type"] = "bigquery"
    monkeypatch.setattr(R, "list_connections", lambda org_id=None: [
        {"id": e["conn_id"], "name": e["name"], "conn_type": e["conn_type"]} for e in entries])
    monkeypatch.setattr(I, "_catalog_reading", lambda cid: {
        "view": {"schemas": [], "budget": {}}, "schemas": next(e["schemas"] for e in entries if e["conn_id"] == cid)})
    (twice,) = I._catalog_rows(_scope(), set(CONNS))
    assert twice["title"] == "BigQuery lists the same 2 tables as theLook, with the same row counts"


def test_explored_percent_weights_by_tables_and_leaves_out_what_is_off():
    view = {"schemas": [_schema("a", percent=100, tables=3), _schema("b", percent=0, tables=1),
                        _schema("c", percent=0, off={"table": "*"}), _schema("d", percent=None)]}
    assert I.explored_percent(view) == 75 and I.explored_percent({"schemas": []}) is None


# ── Documents ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_documents_lists_search_down_drift_orphans_and_an_unchecked_index(monkeypatch):
    monkeypatch.setattr(I, "_search_status", lambda: {
        "ready": False, "reason": "no embedder is answering",
        "consistency": {"ok": False, "orphan_chunks": 4, "orphan_documents": 1, "orphans": ["doc9"],
                        "mismatched_documents": {"doctree::c1::ecommerce": {"registry": 9, "store": 0},
                                                 "doctree::elsewhere::x": {"registry": 3, "store": 1},
                                                 "upload-7": {"registry": 5, "store": 4}},
                        "error": "the index was truncated"}})
    rows = I._documents(_scope(curator=False), set(CONNS))
    assert [r["id"].split(":")[0] for r in rows] == ["search", "drift", "orphans", "unchecked"]
    assert rows[1]["count"] == 2            # the doc tree of a connection out of view is not this person's
    assert rows[1]["title"] == "The index and the document list disagree on 2 documents"
    assert rows[0]["resolve"]["href"] == "?tab=documents"
    monkeypatch.setattr(I, "_search_status", lambda: {"ready": True, "consistency": {"ok": True}})
    I._SEARCH.forget()
    assert I._documents(_scope(), set(CONNS)) == []


# ── Organization owners ────────────────────────────────────────────────────────────────────────────────────────────


def test_owners_unresolved_are_one_counted_row(monkeypatch):
    import pramanyx.rbac.owners as O
    seen = {}

    def inventory(org, connection_ids=None):
        seen["ids"] = connection_ids
        return [{"owner_text": "finance", "owner_key": "finance", "resolved": False},
                {"owner_text": "Revenue team", "owner_key": "revenue team", "resolved": False},
                {"owner_text": "Ann", "owner_key": "ann", "resolved": True}]
    monkeypatch.setattr(O, "owner_inventory", inventory)
    (only,) = I._owners(_scope(), set(CONNS))
    assert only["count"] == 2 and only["title"] == "2 owners are unresolved"
    assert only["resolve"]["href"] == "?tab=settings&layer=organization" and seen["ids"] == ["c1", "c2"]


# ── Who sees what ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_viewer_gets_no_install_wide_admin_rows(monkeypatch):
    """Every admin box filled with something to say; a scope that is not an organisation admin reads none of it — and
    reads none of their stores."""
    def never(*a, **k):
        raise AssertionError("an admin store was read for a viewer")
    import pramanyx.govern.cap_store as caps
    import pramanyx.llm.provider as prov
    import pramanyx.rbac.owners as O
    import pramanyx.routers.admin as A
    from pramanyx.security.audit import AuditLogger
    monkeypatch.setattr(AuditLogger, "recent", classmethod(lambda cls, **kw: never()))
    monkeypatch.setattr(I, "_checks", never)
    monkeypatch.setattr(I, "_usage_by_model", never)
    monkeypatch.setattr(caps, "list_caps", never)
    monkeypatch.setattr(A, "list_users", never)
    monkeypatch.setattr(prov, "current_config", never)
    monkeypatch.setattr(O, "owner_inventory", never)
    for name in ADMIN_ONLY:
        assert _source(name).read(_scope(curator=False), set(CONNS)) == [], name


def test_inbox_overlaps_independent_reads_with_request_context_and_keeps_order(monkeypatch):
    from contextvars import ContextVar
    from threading import Barrier

    caller = ContextVar("caller")
    together = Barrier(3, timeout=4)
    calls = []

    def read(scope, allowed):
        together.wait()
        calls.append(caller.get())
        return [{"connection_id": next(iter(allowed))}, {"connection_id": "other"}]

    def pending(scope, allowed):
        together.wait()
        raise P.NotReadYet("pending")

    sources = [P.PageSource(name, "settings", name, fn, concurrent=True)
               for name, fn in [("catalog", read), ("documents", pending), ("spend", read)]]
    # Register lazy readers before substituting the list, even when run alone.
    P._load_sources()
    monkeypatch.setattr(P, "PAGE_SOURCES", sources)
    token = caller.set("reader")
    try:
        rows, failed = P.page_rows(_scope())
        assert P.page_rows(_scope()) == (rows, failed)
    finally:
        caller.reset(token)
    assert calls == ["reader", "reader"]
    assert [r["source"] for r in rows] == ["catalog", "spend"]
    assert failed == ["documents"]


def test_the_rows_land_in_the_list_with_their_page_and_words(monkeypatch):
    import pramanyx.rbac.owners as O
    P._load_sources()       # every reader registered first, so only the one under test is read below
    monkeypatch.setattr(P, "PAGE_SOURCES", [_source("owners")])
    monkeypatch.setattr(O, "owner_inventory", lambda org, connection_ids=None: [
        {"owner_text": "finance", "owner_key": "finance", "resolved": False}])
    rows, failed = P.page_rows(_scope())
    assert failed == [] and rows[0]["source"] == "owners" and rows[0]["page"] == "settings"
    assert rows[0]["kind_words"] == "Owners"
    P._KEPT.forget()
    rows, failed = P.page_rows(_scope(curator=False))
    assert rows == [] and failed == []


def test_missing_scorecard_points_to_health_without_query(monkeypatch):
    monkeypatch.setattr(I, "_targeted", lambda cid: cid == "c1")
    monkeypatch.setattr("pramanyx.routers.metrics.SCORED", {})
    rows = I._health(_scope(), set(CONNS))
    assert len(rows) == 1
    assert rows[0]["connection_id"] == "c1" and rows[0]["resolve"]["tab"] == "health"
    assert "Open Health" in rows[0]["line"]

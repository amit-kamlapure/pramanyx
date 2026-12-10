"""Audit R11 (2026-12-10) — honest settings, one number per word.

Each test sends what the client sends and reads what a person is shown: what is really on and why, a save that patches
only what changed and refuses what changed elsewhere, the real attribution counts, the window a usage figure covers,
every paused deep run, what "running" counts, a grant that must be reconnected before a send, and one currency.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.orgsettings import store as S
from pramanyx.orgsettings.models import OrgSettings
from pramanyx.routers import orgsettings as R


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "_PATH", tmp_path / "org_settings.json")
    monkeypatch.delenv("PRAMANYX_SEMOPS_JEV_CHEAP_TIER", raising=False)


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(R.router)
    return TestClient(app)


# ── 1 · what is really on, and why ────────────────────────────────────────────────────────────────────────────────


def test_a_choice_nobody_made_says_the_variable_that_has_it_on(monkeypatch):
    monkeypatch.setenv("PRAMANYX_SEMOPS_JEV_CHEAP_TIER", "1")
    got = _client().get("/org-settings/allows").json()
    assert got["outside_row_model"] == {"allowed": True, "set": False, "source": "environment",
                                        "variable": "PRAMANYX_SEMOPS_JEV_CHEAP_TIER", "chosen_by": "", "chosen_at": ""}
    assert got["web_search"]["source"] == "default" and got["web_search"]["allowed"] is False


def test_a_choice_says_who_made_it_and_when_and_can_go_back_to_the_installs_default(monkeypatch):
    monkeypatch.setenv("PRAMANYX_SEMOPS_JEV_CHEAP_TIER", "1")
    monkeypatch.setattr("pramanyx.security.authz.caller", lambda: "dana")
    c = _client()
    assert c.put("/org-settings/allows/outside_row_model", json={"allowed": False}).json()["allowed"] is False
    st = c.get("/org-settings/allows").json()["outside_row_model"]
    assert st["source"] == "chosen" and st["allowed"] is False and st["chosen_by"] == "dana" and st["chosen_at"]
    # "Use the install's default" stores nothing — so the variable answers again, and who-chose is dropped.
    out = c.put("/org-settings/allows/outside_row_model", json={"allowed": None}).json()
    assert out == {"key": "outside_row_model", "allowed": True, "set": False}
    assert S.load_org_settings().outside_row_model is None
    assert "outside_row_model" not in S.load_org_settings().allows_chosen
    assert c.get("/org-settings/allows").json()["outside_row_model"]["source"] == "environment"


# ── 4 · Save patches what changed, and refuses what changed elsewhere ─────────────────────────────────────────────


def test_save_writes_only_what_the_person_changed():
    S.save_org_settings(OrgSettings(company_name="Acme", currency_code="EUR"))
    c = _client()
    # The body the Settings page sends: each changed field, and what the page showed for it.
    r = c.patch("/org-settings", json={"changes": {"timezone": "Europe/Berlin"}, "loaded": {"timezone": ""}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["saved"] == ["timezone"] and body["refused"] == []
    saved = S.load_org_settings()
    assert saved.timezone == "Europe/Berlin" and saved.company_name == "Acme" and saved.currency_code == "EUR"


def test_a_stale_page_never_reverts_another_admins_change():
    # The page loaded with the switch on; another admin turned it off and set areas meanwhile.
    S.save_org_settings(OrgSettings(reason_to_read_runs=False, areas=[{"id": "returns", "name": "Returns"}]))
    c = _client()
    r = c.patch("/org-settings", json={"changes": {"reason_to_read_runs": True, "company_name": "Acme"},
                                       "loaded": {"reason_to_read_runs": None, "company_name": ""}})
    body = r.json()
    assert body["saved"] == ["company_name"]
    assert body["refused"] == [{"key": "reason_to_read_runs", "now": False, "yours": True}]
    saved = S.load_org_settings()
    assert saved.reason_to_read_runs is False, "the other admin's choice stands"
    assert [a.id for a in saved.areas] == ["returns"], "a field the page did not change is never written"
    assert saved.company_name == "Acme"


def test_the_record_of_who_chose_is_the_servers_alone():
    r = _client().patch("/org-settings", json={"changes": {"allows_chosen": {"web_search": {"by": "mallory"}}}})
    assert r.status_code == 422
    assert _client().patch("/org-settings", json={"changes": {"not_a_field": 1}}).status_code == 422


def test_a_patched_choice_records_who_made_it(monkeypatch):
    monkeypatch.setattr("pramanyx.security.authz.caller", lambda: "dana")
    _client().patch("/org-settings", json={"changes": {"web_search": True}, "loaded": {"web_search": None}})
    assert S.load_org_settings().allows_chosen["web_search"]["by"] == "dana"


# ── 2 · the summary-statistics switch says what it does ───────────────────────────────────────────────────────────


def test_the_aggregates_setting_is_described_as_an_export_not_a_share():
    words = OrgSettings.model_fields["share_aggregates"].description
    assert "export" in words.lower() and "other installs" not in words


# ── 3 · Access says the real counts ───────────────────────────────────────────────────────────────────────────────


def test_most_calls_carrying_no_person_is_said_with_the_counts():
    from pramanyx.waiting_pages.install import attribution_said
    users = {"total_calls": 4408, "unattributed_calls": 4349, "coverage": 0.013, "oidc_configured": False}
    title, detail = attribution_said(users)
    assert title == "4,349 of 4,408 recorded calls carry no person"
    assert detail.startswith("59 carry one.")
    assert attribution_said({**users, "unattributed_calls": 1000, "coverage": 0.77}) is None
    assert attribution_said({"total_calls": 0, "coverage": 0}) is None


# ── 6 · the spend window is the window read ───────────────────────────────────────────────────────────────────────


def test_a_usage_read_says_its_window(monkeypatch):
    from pramanyx.obs import usage as U

    rows = [{"kind": "llm_call", "provider": "p", "model": "m", "ok": True, "total_tokens": 10,
             "prompt_tokens": 5, "completion_tokens": 5, "at": f"2026-12-0{d}T10:00:00+00:00"} for d in (3, 2, 4)]

    class _L:
        def session_events(self, **kw):
            return rows[: kw["limit"]]
    monkeypatch.setattr("pramanyx.kernel.ledger.Ledger.default", classmethod(lambda cls: _L()))
    full = U.usage_report(scan=5).to_dict()
    assert full["complete"] is True and full["scanned"] == 3 and full["since"].startswith("2026-12-02")
    cut = U.usage_report(scan=2).to_dict()
    assert cut["complete"] is False and cut["scanned"] == 2 and cut["since"].startswith("2026-12-02")


# ── 6 · every paused deep run, however old ────────────────────────────────────────────────────────────────────────


def test_a_paused_run_older_than_the_newest_two_hundred_is_counted():
    from pramanyx.db import history as H
    from pramanyx.record.needs_you import waiting
    old = H.create_investigation("Map the amazon product landscape", "workspace")
    H.pause_investigation(old)
    for i in range(205):
        H.create_investigation(f"question {i}", "workspace")
    got = waiting(sweep=False, scan=500)
    assert got["sources"]["paused_runs"] >= 1
    assert any(r["source"] == "paused_run" and r["id"] == old for r in got["rows"])


# ── 7 · a grant that must be reconnected is said before anything is tried ─────────────────────────────────────────


def test_an_email_is_not_tried_on_a_grant_google_refused_to_renew():
    from pramanyx.automations.email import SEND_SCOPE, sending_connection
    from pramanyx.integrations import store as IS
    from pramanyx.integrations.models import Connection
    for d in list(IS._CONNS.all()):
        IS._CONNS.delete(d["id"])
    IS.save_connection(Connection(id="ic_old", provider="google", user_id="", account="ops@example.com",
                                  scopes=f"openid {SEND_SCOPE}", status="needs_reconnect"))
    try:
        conn_id, why = sending_connection()
        assert conn_id is None and "ops@example.com must be reconnected first" in why and "Reconnect" in why
        IS.save_connection(Connection(id="ic_new", provider="google", user_id="", scopes=SEND_SCOPE, status="active"))
        assert sending_connection() == ("ic_new", "")
    finally:
        for d in list(IS._CONNS.all()):
            IS._CONNS.delete(d["id"])


# ── 5 · one currency ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_currency_asked_for_is_said_not_relabelled(monkeypatch):
    from pramanyx.routers.investigations import _not_converted_said
    S.save_org_settings(OrgSettings(currency_code="EUR"))
    assert _not_converted_said("What was total revenue last month?", "", {"USD"}) == (
        "Shown in USD, the data's currency, not EUR: no EUR rate is set, so nothing was converted (the organisation "
        "reports in EUR).")
    # the person's remembered preference outranks the organisation's
    said = _not_converted_said("What was revenue?", "- always show revenue in GBP with no decimals", {"USD"})
    assert said.startswith("Shown in USD, the data's currency, not GBP:") and "(you asked to be shown GBP)" in said
    # the question's own words outrank both
    assert "you asked for JPY" in _not_converted_said("revenue in yen please", "show revenue in GBP", {"USD"})
    # nothing to say: the same currency, no money, or two currencies
    assert _not_converted_said("revenue in dollars", "", {"USD"}) == ""
    assert _not_converted_said("orders by status", "", set()) == ""
    assert _not_converted_said("revenue", "", {"USD", "BRL"}) == ""


def test_currency_words_are_read_only_as_a_request():
    assert S.currency_asked("Remember: always show revenue in EUR with no decimals") == "EUR"
    assert S.currency_asked("in euros.") == "EUR"
    assert S.currency_asked("orders in December") == ""
    assert S.currency_asked("in real terms") == "" and S.currency_asked("weight in pounds") == ""


# ── 6 · "running" is one rule: the jobs on this workspace's connections ───────────────────────────────────────────


def test_running_now_is_the_jobs_on_this_workspaces_connections(monkeypatch):
    from pramanyx.routers import jobs as J

    rows = [{"id": "a", "conn_id": "c1", "kind": "exploration", "state": "running"},
            {"id": "b", "conn_id": "elsewhere", "kind": "investigation", "state": "running"},
            {"id": "c", "conn_id": "", "kind": "automation", "state": "pending"}]

    class _L:
        def jobs_where(self, **kw):
            return rows
    monkeypatch.setattr(J.Ledger, "default", classmethod(lambda cls: _L()))
    monkeypatch.setattr("pramanyx.metastore.accessible_catalog_ids", lambda ws: {"c1"} if ws == "w1" else None)
    app = FastAPI()
    app.include_router(J.router)
    c = TestClient(app)
    assert [j["id"] for j in c.get("/jobs?state=active&workspace_id=w1").json()] == ["a"]
    assert len(c.get("/jobs?state=active").json()) == 3


# ── 6 · what workspace scoping hides is said ──────────────────────────────────────────────────────────────────────


def test_the_automation_list_says_how_many_other_workspaces_hold(monkeypatch):
    from pramanyx.routers import automations as A

    class _Auto:
        def __init__(self, i, conn):
            self.id, self.conn_id, self.last_status, self.enabled = i, conn, "", False

        def model_dump(self):
            return {"id": self.id, "conn_id": self.conn_id}
    every = [_Auto("x", "c1"), _Auto("y", "lux"), _Auto("z", "lux")]
    monkeypatch.setattr(A, "list_automations", lambda conn_id, enabled_only: every)
    monkeypatch.setattr("pramanyx.metastore.scoped_to_workspace", lambda rows, key: [r for r in rows if r.conn_id == "c1"])
    monkeypatch.setattr("pramanyx.automations.doors.broken_slack_steps", lambda a: [])
    monkeypatch.setattr("pramanyx.automations.store.last_checks", lambda ids: {})
    out = A.list_all()
    assert [a["id"] for a in out["automations"]] == ["x"] and out["elsewhere"] == 2

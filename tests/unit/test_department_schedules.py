"""Exercise the real coordinator with isolated storage, fake decisions and no data connections."""
import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

from pramanyx.agent import department_schedules as schedules, team_inference
from pramanyx.evals import schedule_access
from pramanyx.org.context import current_actor, current_user_id
from pramanyx.routers import goal_teams as teams
from pramanyx.workspace.context import current_workspace_id


@pytest.fixture
def desk(monkeypatch, tmp_path):
    scope = ("org", "workspace", "user:alice", "rp:one")
    env = SimpleNamespace(now=10000, calls=[], member=SimpleNamespace(active=True, team="sales"),
                          allowed=True, backend="test", policy=scope[3], reject=False)
    monkeypatch.setattr(schedules, "time", SimpleNamespace(time=lambda: env.now))
    monkeypatch.setattr(teams.store, "_connect", lambda: sqlite3.connect(tmp_path / "teams.db"))
    monkeypatch.setattr(schedules, "clock_running", lambda: True)
    monkeypatch.setattr(schedules.authz, "require_identity_enabled", lambda: True)
    monkeypatch.setattr(schedules.authz, "authorize_resource", lambda *a: True)
    monkeypatch.setattr(schedules, "result_cache_tenancy", lambda: env.policy)
    monkeypatch.setattr(schedules, "get_workspace", lambda ws: SimpleNamespace(org_id="org"))
    monkeypatch.setattr(schedules.directory, "person", lambda *a: env.member)
    monkeypatch.setattr(schedules.org_config, "config_stamp", lambda org: "config")
    monkeypatch.setattr(schedules.provider, "resolve_binding", lambda role, model: (env.backend, model, "fake"))
    monkeypatch.setattr(teams, "has_permission", lambda *a: True)
    monkeypatch.setattr(teams, "department_audience", lambda *a: "sales-scope")
    monkeypatch.setattr(schedules, "allows", lambda key: env.allowed)
    monkeypatch.setattr(team_inference, "allows", lambda key: env.allowed)
    monkeypatch.setattr(team_inference.provider, "configured_binding",
                        lambda: team_inference.provider.Binding(env.backend, "org-model"))
    principal = SimpleNamespace(user_id="alice", org_id="org")

    def person(org, owner):
        assert current_actor() == current_user_id() == "alice"
        assert current_workspace_id() == "workspace"
        return principal, dict(person=owner, org=org, roles=["editor"])

    monkeypatch.setattr(schedule_access, "_person", person)
    env.catalog = [dict(id=m, label=m, fields=[], additive=True, revision="1", roster_revision="v1")
                   for m in ("orders", "returns")]
    monkeypatch.setattr(teams.team_metrics, "catalog", lambda conn: env.catalog)
    monkeypatch.setattr(teams.team_metrics, "connection_name", lambda conn: "Demo")
    monkeypatch.setattr(teams.admission, "team_capacity", lambda conn: {})
    monkeypatch.setattr(teams, "trace", lambda *a: None)

    @contextmanager
    def assignment(*args, **kwargs):
        yield {}, lambda: None

    monkeypatch.setattr(teams.admission, "assignment", assignment)

    def measure(run, task, catalog, running):
        assert team_inference.scheduled_team.get() and running()
        env.calls.append((current_actor(), run["id"], task["role"]))
        return dict(state="done", evidence={"plan_id": task["role"], "value": 10, "unit": ""}), {}

    monkeypatch.setattr(teams.goal_team, "measure", measure)
    monkeypatch.setattr(teams.goal_team, "review", lambda run: (
        dict(state="held", message="PRIVATE") if env.reject else dict(state="done"), {}))
    monkeypatch.setattr(teams.goal_team, "lead", lambda run: (dict(state="done"), {}))
    env.request = Request({"type": "http", "headers": []})
    with schedule_access.acting(scope):
        ctx = env.ctx = teams.team_context(scope, "shop", principal, "test/org-model")
        source = dict(id="source", started=1, state="complete", revision=ctx["revision"], mode="independent", request_limit=5,
                      goal="Compare counts", tasks=[
                          dict(role=m["id"], brief="Count", label=m["label"], revision=m["revision"],
                               reading={"metric_id": m["id"]}, state="done", result="OLD")
                          for m in env.catalog])
        with teams.storage() as db:
            db.execute("INSERT INTO coworker_goals VALUES(?,?,?,0,?)",
                       (ctx["owner"], "source", 1, teams.pack(source)))
        [roster] = teams.save_team("source", teams.SaveTeam(name="Desk", department="sales"), ctx)
        env.team = roster["id"]
        env.rid = teams.reuse_team(env.team, ctx)["id"]
        yield env


def enable(desk):
    body = schedules.Schedule(hours=1, reviewed=True)
    return teams.schedule_team(desk.rid, body, desk.request, desk.ctx)["teams"][0]["schedule"]


def status(desk):
    with teams.storage() as db:
        return schedules.status(db, desk.team, True)


def test_two_slots_private_fresh_runs_and_pause(desk):
    scheduled = enable(desk)
    assert scheduled["due"] == desk.now + 3600
    with pytest.raises(HTTPException, match="Schedule changed"):
        enable(desk)
    assert schedules.tick() == 0
    ids = set()
    for _ in range(2):
        desk.now += 3600
        assert schedules.tick() == 1
        assert schedules.tick() == 0
        result = status(desk)
        assert result["outcome"] == "complete" and result["due"] == desk.now + 3600
        ids.add(result["run_id"])
        run = teams.detail(result["run_id"], desk.ctx)
        assert run["scheduled_for"] == desk.now and run["state"] == "complete" and "OLD" not in str(run)
    assert len(ids) == 2 and len(desk.calls) == 4
    assert all(c[0] == "alice" for c in desk.calls)
    with teams.storage() as db:
        proof = db.execute("SELECT proof FROM coworker_team_schedules").fetchone()[0]
        assert teams.is_encrypted(proof) and "alice" not in proof
        peer = dict(desk.ctx, owner="bob", person="user:bob")
        visible = teams.roster_list(db, peer)[0]["schedule"]
        assert "run_id" not in visible and "id" not in visible
    pause = schedules.Pause(schedule_id=scheduled["id"])
    with pytest.raises(HTTPException):
        teams.pause_team(desk.team, pause, peer)
    teams.pause_team(desk.team, pause, desk.ctx)
    desk.now += 3600
    assert schedules.tick() == 0 and status(desk)["outcome"] == "paused"
    with pytest.raises(HTTPException):
        enable(desk)
    desk.rid = teams.reuse_team(desk.team, desk.ctx)["id"]
    assert enable(desk)["enabled"]
    with pytest.raises(HTTPException):
        teams.pause_team(desk.team, pause, desk.ctx)
    teams.remove_team(desk.team, desk.ctx)
    assert not status(desk)["enabled"]


@pytest.mark.parametrize("change", ["inactive", "policy", "model", "setting", "metrics", "membership"])
def test_live_change_prevents_work(desk, change, monkeypatch):
    enable(desk)
    if change == "inactive":
        desk.member.active = False
    elif change == "policy":
        desk.policy = "rp:other"
    elif change == "model":
        desk.backend = "other"
    elif change == "setting":
        desk.allowed = False
    elif change == "metrics":
        desk.catalog[0]["revision"] = "2"
    else:
        def revoked(*args):
            raise schedule_access.Refused()
        monkeypatch.setattr(schedule_access, "_person", revoked)
    desk.now += 3600
    assert schedules.tick() == 1
    assert not desk.calls and not status(desk)["enabled"] and status(desk)["outcome"] == "blocked"


@pytest.mark.parametrize("failure", ["missed", "interrupted", "failed"])
def test_escalation_never_replays_uncertain_work(desk, failure):
    enable(desk)
    desk.now += 3600
    if failure == "missed":
        desk.now += schedules.GRACE
        assert status(desk)["outcome"] == "missed"
    elif failure == "interrupted":
        with teams.storage() as db:
            db.execute("UPDATE coworker_team_schedules SET lease='other',claimed=?", (desk.now,))
        assert schedules.tick() == 0
        desk.now += schedules.TIMEOUT
    else:
        desk.reject = True
    assert schedules.tick() == 1
    result = status(desk)
    assert not result["enabled"] and result["outcome"] == failure and "PRIVATE" not in str(result)
    desk.now += 7200
    assert schedules.tick() == 0
    assert len(desk.calls) == (2 if failure == "failed" else 0)


def test_no_personal_delegated_private_or_peer_consent(desk, monkeypatch):
    desk.backend = "chatgpt"
    with pytest.raises(HTTPException, match="organization model"):
        enable(desk)
    desk.backend = "test"
    with monkeypatch.context() as m:
        m.setattr(schedules.delegation, "presented", lambda request: True)
        with pytest.raises(HTTPException, match="directly"):
            enable(desk)
    [private, _] = teams.save_team("source", teams.SaveTeam(name="Private"), desk.ctx)
    desk.rid = teams.reuse_team(private["id"], desk.ctx)["id"]
    with pytest.raises(HTTPException, match="creator"):
        enable(desk)
    desk.ctx = dict(desk.ctx, owner="bob", person="user:bob")
    desk.rid = teams.reuse_team(desk.team, desk.ctx)["id"]
    with pytest.raises(HTTPException, match="creator"):
        enable(desk)


def test_clock_required_and_competing_tick_cannot_duplicate(desk, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(schedules, "clock_running", lambda: False)
        with pytest.raises(HTTPException, match="clock"):
            enable(desk)
    enable(desk)
    desk.now += 3600
    execute = schedules._execute

    def race(*args):
        assert schedules.tick() == 0
        return execute(*args)

    monkeypatch.setattr(schedules, "_execute", race)
    assert schedules.tick() == 1
    assert status(desk)["outcome"] == "complete" and len(desk.calls) == 2


def test_pause_during_review_fences_publication_and_lead(desk, monkeypatch):
    sid = enable(desk)["id"]
    desk.now += 3600
    leads = []

    def review(run):
        with teams.storage() as db:
            schedules.withdraw(db, desk.team, desk.ctx["owner"], sid)
        return dict(state="done"), {}

    monkeypatch.setattr(teams.goal_team, "review", review)
    monkeypatch.setattr(teams.goal_team, "lead", lambda run: leads.append(run))
    assert schedules.tick() == 1
    assert status(desk)["outcome"] == "paused" and not leads
    interrupted = teams.detail(desk.calls[0][1], desk.ctx)
    assert interrupted["state"] == "stopped" and interrupted["review"]["state"] == "stopped"


def test_department_routes_are_mounted_on_coworker():
    from fastapi import FastAPI
    from pramanyx.routers import coworker

    app = FastAPI()
    app.include_router(coworker.router)
    paths = app.openapi()["paths"]
    base = "/coworker/teams/{connection_id}"
    assert "post" in paths[base + "/{rid}/schedule"]
    assert "post" in paths[base + "/teams/{team_id}/pause"]


def test_native_service_key_must_match_the_live_organization(desk, monkeypatch):
    from pydantic import SecretStr
    from pramanyx.secretvault import encrypt_secret

    binding = team_inference.provider.Binding("openai", "model", SecretStr("test-organization-key"))
    monkeypatch.setattr(team_inference.provider, "configured_binding", lambda: binding)
    config = {"backend": "openai", "updated_at": "config", "keys": {}}
    monkeypatch.setattr(team_inference.org_config, "_row", lambda org: config)
    token = team_inference.scheduled_team.set(True)
    try:
        assert team_inference.model() == ""
        config["keys"]["openai"] = encrypt_secret("test-organization-key")
        assert team_inference.model() == "openai/model"
        config["keys"]["openai"] = encrypt_secret("rotated")
        assert team_inference.model() == ""
    finally:
        team_inference.scheduled_team.reset(token)


def test_overdue_status_never_links_an_older_success(desk):
    enable(desk)
    desk.now += 3600
    assert schedules.tick() == 1 and status(desk)["run_id"]
    desk.now += 3600 + schedules.GRACE
    pending = status(desk)
    assert pending["outcome"] == "missed" and not pending["run_id"] and not pending["last_at"]
    assert schedules.tick() == 1 and not status(desk)["enabled"]

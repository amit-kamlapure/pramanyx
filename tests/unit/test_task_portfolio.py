"""Private task routes, on an isolated encrypted store with fixture-authenticated tenants."""
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.evals import benchmark_history as history
from pramanyx.evals import portfolio, store
from pramanyx.orgsettings import allows
from pramanyx.routers import business_suites, profiles

URL = "/ai-factory/business-suites"
TRAIN = """a,A,bulk,2020-01-01,2020-01-03,2,1,1
b,B,bulk,2020-01-01,2020-01-03,2,1,1
c,C,small,2020-01-01,2020-01-03,1,0,1
skip,D,small,2020-01-01,2020-01-03,2,0,0
later,E,small,2020-01-01,2020-02-03,2,0,1"""
TEST = """f,F,bulk,2020-01-05,2020-01-07,2,1,1
g,G,bulk,2020-01-05,2020-01-07,2,1,1
h,H,small,2020-01-05,2020-01-07,1,0,1"""
WATCH = """i,I,bulk,2020-01-10,2020-01-12,2,0,1
j,J,small,2020-01-10,2020-01-12,1,0,1"""


def batch(name, csv):
    return dict(source=name, csv_text=portfolio.HEADER+"\n"+csv, through="2020-01-15", approved=True)


@pytest.fixture
def clients(monkeypatch, tmp_path):
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "evals.db")
    identities = {f"token-{org}": history.Access((org, "ws", "user:owner", "policy"), True)
                  for org in ("one", "two")}
    monkeypatch.setattr(history, "access", lambda req: identities[req.headers["Authorization"]])
    monkeypatch.setattr(profiles, "allowed_tools", lambda req: ["ai-factory"])
    monkeypatch.setattr(allows, "allows", lambda key: key == "train_own_model")
    app = FastAPI()
    app.include_router(business_suites.router)
    return [TestClient(app, headers={"Authorization": key}) for key in identities]


def start(client):
    response = client.post(URL, json=dict(task="local", name="Orders", accuracy=90, **batch("First", TRAIN)))
    assert response.status_code == 200, response.text
    return response.json()


def act(client, state, action, status=200, **args):
    if action in ("approve", "release", "monitor", "retire", "evaluate"):
        args.setdefault("revision", state["models"][-1]["revision"])
    r = client.post(URL+"/"+state["id"], json=dict(head=state["head"], task="local",
                    command=dict(action=action, **args)))
    assert r.status_code == status, r.text
    return r.json()


def approved(client):
    candidate = act(client, start(client), "replay", authorized=True)
    scored = act(client, candidate, "evaluate", **batch("Second", TEST))
    return act(client, scored, "approve")


def test_scoped_retirement_and_routing(clients):
    a, b = clients
    one, two = [act(c, approved(c), "release") for c in clients]
    assert a.get(URL+"/"+two["id"]).status_code == 404
    act(b, one, "retire", 404)
    act(a, one, "retire", 409, revision=two["revision"])
    assert act(a, one, "try", value=1)["prediction"] == dict(route="Fallback", cost=4, result=0)
    assert act(a, one, "try", value=2)["prediction"] == dict(route="Compact", cost=1, result=1)
    retired = act(a, one, "retire")
    assert act(a, retired, "try", value=2)["prediction"]["route"] == "Reference"
    act(a, one, "try", 409, value=2)
    assert b.get(URL).json()["tasks"][0]["revision"] == two["revision"]
    assert act(b, two, "try", value=2)["prediction"]["route"] == "Compact"


def test_review_maturity_dedup_holdout_and_approval(clients, monkeypatch):
    a, _ = clients
    initial = start(a)
    assert initial["sources"][0]["held"] == dict(immature=1, unreviewed=1)
    assert "later" not in str(initial) and "skip" not in str(initial)
    candidate = act(a, initial, "replay", authorized=True)
    assert act(a, candidate, "replay", authorized=True) == candidate
    assert candidate["models"][0]["count"] == 3 and "score" not in candidate["models"][0]
    act(a, candidate, "approve", 409)
    for bad in (TEST.replace("f,F", "a,F"), TEST.replace("f,F", "f,A"), TEST.replace("-05", "-03")):
        act(a, candidate, "evaluate", 409, **batch("Overlap", bad))
    scored = act(a, candidate, "evaluate", **batch("Second", TEST))
    score = scored["models"][0]["score"]
    assert (score["prior"], score["correct"], score["cost"], score["before"]) == (3, 3, 6, 9)
    act(a, scored, "release", 409)
    act(a, scored, "approve", 409, revision="0"*64)
    ok = act(a, scored, "approve")
    with monkeypatch.context() as patch:
        patch.setattr(portfolio.time, "time", lambda: ok["models"][0]["expires"])
        act(a, ok, "release", 409)
    revoked = act(a, ok, "revoke", grant=3)
    act(a, revoked, "release", 409)
    assert "score" not in revoked["models"][0]
    assert not act(a, revoked, "replay", authorized=True)["active"]


def test_automatic_stop_no_retraining_and_reference_revoked(clients):
    a, _ = clients
    live = act(a, approved(a), "release")
    stopped = act(a, live, "monitor", **batch("Later", WATCH))
    assert stopped["report"]["stopped"] and len(stopped["models"]) == 1
    bulk = stopped["report"]["changes"][1]
    assert bulk["signals"] == ["outcome rate"] and bulk["new"]["high"] > 0
    assert act(a, stopped, "try", value=2)["prediction"]["route"] == "Reference"
    revoked = act(a, stopped, "revoke", grant=1)
    assert revoked["report"] is None and revoked["models"][0]["blocked"]
    act(a, revoked, "try", 409, value=2)


def test_opt_out_and_cost_veto(clients, monkeypatch):
    a, _ = clients
    candidate = act(a, start(a), "replay", authorized=True)
    costly = act(a, candidate, "evaluate", **batch("Hard", TEST.replace(",2,1,", ",3,1,")))
    assert "No net savings" in costly["models"][0]["score"]["reasons"][0]
    act(a, costly, "approve", 409)
    monkeypatch.setattr(allows, "allows", lambda key: False)
    act(a, costly, "replay", 409, authorized=True)
    act(a, costly, "revoke", grant=1)


def test_revisions_cannot_inherit_reviews_or_reuse_test_cases(clients, monkeypatch):
    a, _ = clients
    first = approved(a)
    training = act(a, first, "training", **batch("Additional", WATCH))
    act(a, training, "release", 409)
    second = act(a, training, "replay", authorized=True)
    assert len(second["models"]) == 2
    assert not second["models"][-1]["approved"]
    act(a, second, "release", 409)
    act(a, second, "evaluate", 409, **batch("Recycled", TEST))
    with monkeypatch.context() as patch:
        patch.setattr(portfolio, "CODE", "different")
        act(a, second, "evaluate", 409, **batch("Newer", TEST.replace("f,F", "k,K")
                                          .replace("g,G", "l,L").replace("h,H", "m,M")))


def test_quality_veto_revoke_active_and_stale_actions(clients):
    a, _ = clients
    first = act(a, start(a), "replay", authorized=True)
    scored = act(a, first, "evaluate", **batch("Held", TEST.replace("f,F,bulk,2020-01-05,2020-01-07,2,1",
                                                                 "f,F,bulk,2020-01-05,2020-01-07,2,0")))
    assert "Quality" in scored["models"][0]["score"]["reasons"][0]
    act(a, scored, "approve", 409)
    live = act(a, approved(a), "release")
    revoked = act(a, live, "revoke", grant=3)
    assert revoked["models"][0]["blocked"]
    assert not revoked["active"] and "Held" not in str(revoked)
    assert act(a, revoked, "try", value=2)["prediction"]["route"] == "Reference"
    act(a, live, "try", 409, value=2)


@pytest.mark.parametrize("sample,correct,reads", [("theLook", 14, 166), ("Northwind", 10, 212)])
def test_retail_windows_and_cohort_stop(clients, sample, correct, reads):
    from scripts.verify_l12_ui import SAMPLES, examples

    a, _ = clients
    _, purpose, floor, easy, hard = SAMPLES[sample]
    train, test, monitor = [dict(through=d, csv_text=rows, approved=True) for d, rows in examples(sample)]
    task = a.post(URL, json=dict(task="local", name=purpose, accuracy=floor, source="Orders", **train)).json()
    trained = act(a, task, "replay", authorized=True)
    scored = act(a, trained, "evaluate", source="Held", **test)
    score = scored["models"][0]["score"]
    assert score["prior"] == score["correct"] == correct
    assert score["cost"] == reads and score["before"] == 240
    live = act(a, act(a, scored, "approve"), "release")
    assert act(a, live, "try", value=easy)["prediction"]["route"] == "Compact"
    assert act(a, live, "try", value=hard)["prediction"]["route"] == "Fallback"
    stopped = act(a, live, "monitor", source="Observed", **monitor)
    assert stopped["report"]["stopped"] and stopped["report"]["repair"]
    assert act(a, stopped, "try", value=easy)["prediction"]["route"] == "Reference"


def test_monitoring_order_and_visible_history(clients):
    a, _ = clients
    live = act(a, approved(a), "release")
    healthy = WATCH.replace("2,0,1", "2,1,1")
    check = act(a, live, "monitor", **batch("Latest", healthy))
    assert check["active"] == 1
    assert check["checks"] == [dict(version=1, grant=6, source="Latest", through="2020-01-15",
                                    stopped=False, cases=2)]
    other = WATCH.replace("i,I", "k,K").replace("j,J", "l,L")
    act(a, check, "monitor", 409, **batch("Overlapping", other))
    redacted = act(a, check, "revoke", grant=6)
    assert not redacted["checks"] and not redacted["report"]
    act(a, redacted, "monitor", 409, **batch("Old again", other))
    later = other.replace("-10,", "-13,").replace("-12,", "-14,")
    stopped = act(a, redacted, "monitor", **batch("Later", later))
    assert not stopped["active"] and stopped["checks"][0]["stopped"]

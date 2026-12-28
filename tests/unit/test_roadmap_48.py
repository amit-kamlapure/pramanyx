"""Private decision outcome regression. The script also covers the real fixture connection and restarts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from datetime import date
from threading import Barrier, Event
from uuid import uuid4

import duckdb
import pytest

from pramanyx.org.context import reset_user_id, set_user_id
from pramanyx.record import byproducts, claims, decisions as D, outcome_review as review, reviews
from pramanyx.semantic.metrics import MetricDefinition, save_metric
from pramanyx.workspace.context import reset_workspace_id, set_workspace_id


@pytest.fixture
def measured(tmp_path, monkeypatch):
    """Run product SQL against a private DuckDB. No registry credentials or delivery subscriptions."""
    conn = "synthetic-" + uuid4().hex
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(tmp_path / "instance48.json"))
    metric = MetricDefinition(name="net48", label="Net receipts", connection=conn, status="approved", sql="SUM(amount)",
                              tables=["payments"], time_column="payments.posted", time_kind="flow", unit="USD")
    save_metric(metric)
    db = duckdb.connect()
    db.execute("""CREATE TABLE payments AS
        SELECT DATE '2026-04-01' - (i * 30)::INTEGER AS posted, 100::INTEGER AS amount FROM range(1,7) x(i)""")
    db.execute("INSERT INTO payments VALUES ('2026-04-03',120)")

    @contextmanager
    def runner(cid, *, cached=False):
        assert cid == conn and not cached

        def run(sql):
            cursor = db.execute(sql)
            return [d[0] for d in cursor.description], cursor.fetchall(), None

        yield run, "duckdb"

    monkeypatch.setattr("pramanyx.knowledge.period_brief.connection_runner", runner)
    token = set_user_id("reviewer48")
    try:
        decision = D.Decision(question="Keep the offer?", owner="user:reviewer48", chosen="Keep",
                              connection_id=conn, decided_at="2026-04-01", review_on="2026-05-01",
                              source=D.Source(kind="declared", ref=uuid4().hex))
        did = D.book_decision(decision, expectation=D.Expectation(metric=metric.name, low=110, high=130, unit="USD"))
        approved, _ = D.approve_decision(did, by="user:reviewer48")
        first = reviews.review_decision(approved, runner=runner, today=date(2026, 5, 10))
        assert D.outcome_by_id(first).actual == 120

        def reading(start="2026-04-01"):
            rid, why = byproducts.reading_claim(conn, metric.name, start, "2026-05-01", runner=runner)
            assert rid, why
            return rid

        db.execute("INSERT INTO payments VALUES ('2026-04-30',-35)")
        yield D.latest_decision(decision.source), reading, db, metric
    finally:
        reset_user_id(token)
        db.close()


@pytest.fixture
def signed48(monkeypatch):
    # No account or role assignments. Inject a synthetic verified identity at the HTTP boundary.
    from pramanyx.rbac import Permission
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    monkeypatch.setattr("pramanyx.rbac.resolver.has_permission",
                        lambda _, perm: perm in (Permission.RESOURCE_READ, Permission.RESOURCE_WRITE,
                                                Permission.ANALYSIS_RUN))
    monkeypatch.setattr("pramanyx.routers.profiles.allowed_tools", lambda *_: {"catalog", "record"})


def test_private_outcome_evidence_at_read_and_open(signed48, measured, monkeypatch):
    from types import SimpleNamespace

    from fastapi import Depends, FastAPI, Request
    from fastapi.testclient import TestClient

    from pramanyx.metastore import store
    from pramanyx.org.context import current_org_id
    from pramanyx.routers import record
    from pramanyx.security.authz import Principal
    from pramanyx.workspace.catalog_access import bind_catalog_access
    from pramanyx.workspace.store import create_workspace

    d, read, db, metric = measured
    monkeypatch.setattr("pramanyx.db.registry.list_connections",
                        lambda: [{"id": d.connection_id, "conn_type": "duckdb"}])
    workspace = create_workspace("Synthetic 48", [d.connection_id])
    grants = [SimpleNamespace(privilege="catalog_read", principal=p) for p in (d.owner, "user:other48")]
    original = store.list_grants
    monkeypatch.setattr(store, "list_grants", lambda **kw: grants if kw.get("securable") == "workspace:" + workspace.id
                        else original(**kw))
    app = FastAPI(dependencies=[Depends(bind_catalog_access)])
    app.include_router(record.router)

    @app.get("/fixture-inbox")
    def inbox(request: Request):
        from pramanyx.record.outcome_evidence import inbox_reviews
        # Keep the original connection list even during withdrawal. A warm
        # candidate list alone must never entitle its reader to a notice.
        scope = SimpleNamespace(workspace_id=workspace.id, connections={d.connection_id: "Private source"})
        return inbox_reviews(request, scope)

    @app.middleware("http")
    async def identity(request, call_next):
        user = request.headers.get("who", "reviewer48")
        token = set_user_id(user)
        try:
            if user:
                request.state.principal = Principal(user_id=user, org_id=current_org_id())
            return await call_next(request)
        finally:
            reset_user_id(token)

    token = set_workspace_id(workspace.id)
    try:
        initial_path = f"/record/decisions/{d.id}/outcome"
        with TestClient(app) as client:
            shared_reading = read()
            action = initial_path + "/recheck"
            assert client.get(initial_path).json()["can_recheck"]
            assert client.post(action, headers={"who": "other48"}).status_code == 404
            assert client.post(action, headers={"X-Pramanyx-Workspace": "other"}).status_code == 404
            with monkeypatch.context() as denied:
                denied.setattr("pramanyx.db.connection.result_replay_allowed", lambda *_: False)
                assert client.post(action).status_code == 404
            with monkeypatch.context() as lost:
                checks = iter([True, False])
                lost.setattr("pramanyx.db.connection.result_replay_allowed", lambda *_: next(checks))
                assert client.post(action).status_code == 404
            with monkeypatch.context() as readonly:
                readonly.setattr("pramanyx.rbac.resolver.has_permission", lambda _, perm: perm.value == "resource.read")
                assert not client.get(initial_path).json()["can_recheck"]
                assert client.post(action).status_code == 403
            assert D.latest_decision(d.source).id == d.id
            assert not client.get("/fixture-inbox").json()
            response = client.post(action)
            assert response.status_code == 200, response.text
            current = D.latest_decision(d.source)
            corrected = current.outcome
            assert corrected != d.outcome
            assert not claims.get(shared_reading).superseded_by
            assert current.reopened_by != shared_reading
            assert response.json() == {"changed": True, "decision_id": current.id}
            assert client.post(action).status_code == 409
            assert client.post(f"/record/decisions/{current.id}/outcome/recheck").status_code == 409
        key = "outcome_review:" + corrected
        path = f"/record/decisions/{current.id}/outcome"
        with TestClient(app) as client:
            for _ in range(2):
                item, = client.get("/fixture-inbox").json()
                assert item["key"] == key and item["resolve"]["id"] == current.id
                assert item["lane"] == "for_you" and not item["line"] and not item["connection_name"]
                assert d.question not in str(item) and "actual" not in item and "versions" not in item
            for user in ("other48", ""):
                assert not client.get("/fixture-inbox", headers={"who": user}).json()
                assert client.get(path, headers={"who": user}).status_code == 404
                assert client.post(path + "/open", headers={"who": user}).status_code == 404
            assert client.get(path + "?status_only=true").json() == {"review": "pending"}
            assert client.get(path, headers={"X-Pramanyx-Workspace": "other"}).status_code == 404
            response = client.get(path)
            assert response.status_code == 200, response.text
            assert response.headers["cache-control"] == "private, no-store"
            evidence = response.json()
            assert evidence["review"] == "pending" and evidence["baseline"] == 100
            assert [(v["version"], v["actual"], v["against"]) for v in evidence["versions"]] == [
                (1, 120, "inside"), (2, 85, "below")]
            assert evidence["versions"][0]["receipt"] is None
            assert evidence["versions"][1]["receipt"] == claims.get(current.reopened_by).warrants[0].ref
            assert "SELECT" not in response.text and "measurement_scope" not in response.text
            assert not D._ledger().artifact_latest(key)
            grant = grants.pop(0)
            assert not client.get("/fixture-inbox").json()
            assert client.get(path).status_code == client.post(path + "/open").status_code == 404
            assert client.get(path + "?status_only=true").status_code == 404
            assert not D._ledger().artifact_latest(key)
            grants.append(grant)
            with monkeypatch.context() as denied:
                denied.setattr("pramanyx.db.connection.result_replay_allowed", lambda *_: False)
                assert not client.get("/fixture-inbox").json()
                assert client.get(path).status_code == client.post(path + "/open").status_code == 404
                assert not D._ledger().artifact_latest(key)
            for _ in range(2):
                assert client.post(path + "/open").json()["review"] == "opened"
            assert len(D._ledger().artifact_versions(key)) == 1
            assert not client.get("/fixture-inbox").json()
            assert client.get(path).json()["review"] == "opened"
            assert client.get(path + "?status_only=true").json() == {"review": "opened"}
            with review.review_lease(current):
                busy = client.post(f"/record/decisions/{current.id}/stands", json={"why": "Other tab"})
                assert busy.status_code == 422 and "in progress" in busy.json()["detail"]
            assert D.latest_decision(d.source).id == current.id
            assert D.latest_decision(d.source).reopened_by
            closed = D.settle_reopening(current.id, by=d.owner, why="Refund reconciled")
            assert client.post(path + "/open").status_code == 409
            closed_path = f"/record/decisions/{closed.id}/outcome"
            assert client.get(closed_path).json()["review"] == "history"
            assert client.post(closed_path + "/recheck").json() == {"changed": False, "decision_id": closed.id}
            assert not client.get("/fixture-inbox").json()
            db.execute("INSERT INTO payments VALUES ('2026-04-30',5)")
            assert client.post(closed_path + "/recheck").json()["changed"]
            next_path = f"/record/decisions/{D.latest_decision(d.source).id}/outcome"
            assert client.get(next_path).json()["review"] == "pending"
            assert len(client.get(next_path).json()["versions"]) == 3
            assert len(client.get(path).json()["versions"]) == 2
            assert client.post(next_path + "/open").json()["review"] == "opened"
            next_key = "outcome_review:" + D.latest_decision(d.source).outcome
            assert next_key != key and len(D._ledger().artifact_versions(next_key)) == 1
            save_metric(metric.model_copy(update={"version": metric.version + 1}))
            assert client.get(next_path).status_code == client.post(next_path + "/open").status_code == 404
    finally:
        reset_workspace_id(token)


def test_review_rejects_stale_reads_wrong_period_changed_definition_and_duplicate_bookings(measured):
    decision, read, db, metric = measured
    wrong_period = read("2026-04-02")
    with pytest.raises(ValueError, match="review period"):
        review.apply_reading(decision.id, wrong_period)
    old, current = read(), read()
    with pytest.raises(ValueError, match="current measured"):
        review.apply_reading(decision.id, old)
    db.execute("INSERT INTO payments VALUES ('2026-04-30',-1)")
    with pytest.raises(ValueError, match="no longer confirms"):
        review.apply_reading(decision.id, current)
    fresh = read()
    save_metric(metric.model_copy(update={"version": metric.version + 1}))
    with pytest.raises(ValueError, match="scope"):
        review.apply_reading(decision.id, fresh)
    with pytest.raises(ValueError, match="already has"):
        D.book_outcome(D.Outcome(of=decision.id, measured_on="2026-06-01", actual=999))
    assert D.latest_decision(decision.source).id == decision.id


def test_retry_after_outcome_write_finishes_one_reopening(measured, monkeypatch):
    d, read, _, _ = measured
    rid = read()

    def interrupt(*args, **kwargs):
        raise RuntimeError("simulated interruption")

    with monkeypatch.context() as patch:
        patch.setattr(D, "book_decision", interrupt)
        with pytest.raises(RuntimeError, match="interruption"):
            review.apply_reading(d.id, rid)
    assert D.latest_decision(d.source).outcome == d.outcome
    assert review.take_review(d.id) is None
    corrected = review.apply_reading(d.id, rid)
    latest = D.latest_decision(d.source)
    assert corrected == latest.outcome
    assert [o.actual for o in review.versions(latest.id)] == [85, 120]
    assert len(latest.extra["reopened"]) == 1
    with pytest.raises(ValueError, match="changed"):
        D.restate_outcome(d.outcome, extra={"answer": "rejected"})
    assert len(D._ledger().artifact_versions(D.outcome_by_id(corrected).key)) == 2


def test_owner_and_workspace_rechecked_before_internal_receipt(measured):
    d, read, _, _ = measured
    rid = read()
    other = set_user_id("different48")
    try:
        with pytest.raises(ValueError, match="unavailable"):
            review.apply_reading(d.id, rid)
    finally:
        reset_user_id(other)
    corrected = review.apply_reading(d.id, rid)
    latest = D.latest_decision(d.source)
    other = set_user_id("different48")
    try:
        with pytest.raises(ValueError, match="unavailable"):
            review.take_review(latest.id)
    finally:
        reset_user_id(other)
    unknown = set_workspace_id("unavailable-" + uuid4().hex)
    try:
        with pytest.raises(ValueError, match="unavailable"):
            review.take_review(latest.id)
        with pytest.raises(ValueError, match="unavailable"):
            review.versions(latest.id)
    finally:
        reset_workspace_id(unknown)
    key = "outcome_review:" + corrected
    assert not D._ledger().artifact_latest(key)
    assert review.take_review(latest.id) == corrected
    assert review.take_review(latest.id) is None
    receipt, = D._ledger().artifact_versions(key)
    assert receipt["payload"]["reviewer"] == "user:reviewer48"
    assert D.latest_decision(d.source).reopened_by == rid


def test_competing_openers_leave_one_durable_receipt(measured):
    d, read, _, _ = measured
    corrected = review.apply_reading(d.id, read())
    latest = D.latest_decision(d.source)
    together = Barrier(4)

    def opener():
        together.wait(timeout=10)
        try:
            return review.take_review(latest.id)
        except ValueError as busy:
            assert "in progress" in str(busy)
            return None

    with ThreadPoolExecutor(max_workers=4) as threads:
        attempts = [threads.submit(copy_context().run, opener) for _ in range(4)]
        assert [a.result() for a in attempts].count(corrected) == 1
    assert len(D._ledger().artifact_versions("outcome_review:" + corrected)) == 1
    assert review.take_review(latest.id) is None


@pytest.mark.parametrize("expired", [False, True], ids=["live-settlement", "stalled-settlement"])
def test_delayed_settlement_cannot_hide_a_new_refund(measured, monkeypatch, expired):
    d, read, db, _ = measured
    corrected = review.apply_reading(d.id, read())
    opened = D.latest_decision(d.source)
    ledger = D._ledger()
    ready, resume = Event(), Event()
    write = D.book_decision

    def pause_before_commit(decision, **kwargs):
        if decision.extra["reopened"][-1].get("settled_why") == "First tab":
            lease = kwargs.get("claim")
            if expired and lease:
                assert ledger.renew_claim(*lease, lease_s=-1)
            ready.set()
            assert resume.wait(timeout=15)
        return write(decision, **kwargs)

    monkeypatch.setattr(D, "book_decision", pause_before_commit)
    with ThreadPoolExecutor(max_workers=1) as pool:
        slow = pool.submit(copy_context().run, D.settle_reopening, opened.id, by=d.owner, why="First tab")
        try:
            assert ready.wait(timeout=10)
            if expired:
                settled = D.settle_reopening(opened.id, by=d.owner, why="Second tab")
                db.execute("INSERT INTO payments VALUES ('2026-04-30', 5)")
                revised = review.apply_reading(settled.id, read())
                current = D.latest_decision(d.source)
            else:
                with pytest.raises(ValueError, match="in progress"):
                    review.take_review(opened.id)
                with pytest.raises(ValueError, match="in progress"):
                    D.settle_reopening(opened.id, by=d.owner, why="Second tab")
        finally:
            resume.set()
        if expired:
            slow.exception()  # Wait for the stale commit attempt before reading the durable decision.
            latest = D.latest_decision(d.source)
            assert [o.actual for o in review.versions(latest.id)] == [90, 85, 120]
            assert latest.id == current.id
            with pytest.raises(ValueError, match="expired"):
                slow.result()
            assert current.extra["reopened"][-2]["settled_why"] == "Second tab"
            assert review.take_review(current.id) == revised
            assert review.take_review(current.id) is None
        else:
            settled = slow.result()
            assert D.latest_decision(d.source).id == settled.id and not settled.reopened_by
            assert review.take_review(opened.id) is None
    assert not ledger.artifact_latest("outcome_review:" + corrected)


def test_attested_sentence_cannot_replace_the_sql_result(measured):
    d, read, _, _ = measured
    typed = claims.mark_wrong(read(), by=d.owner, corrected="Net receipts were 85.")
    with pytest.raises(ValueError, match="current measured"):
        review.apply_reading(d.id, typed["claim_id"])
    assert D.latest_decision(d.source).outcome == d.outcome


def test_replaying_a_replaced_claim_after_closure_does_not_reopen_it():
    claim, replacement = uuid4().hex, uuid4().hex
    D.book_decision(D.Decision(question="Keep the offer?", relied_on=[claim], review_on="2026-05-01",
                               source=D.Source(kind="declared", ref=uuid4().hex)))
    opened, = D.reopen_for_claim(claim, restated_as=replacement)
    closed = D.settle_reopening(opened.id, by="user:reviewer48", why="Reconciled")
    assert not D.reopen_for_claim(claim, restated_as=replacement)
    assert D.latest_decision(opened.source).id == closed.id
    assert len(D.reopen_for_claim(replacement, restated_as=uuid4().hex)) == 1


def test_new_refund_correction_gets_its_own_review_and_rejects_stale_closure(measured):
    d, read, db, _ = measured
    first = read()
    corrected = review.apply_reading(d.id, first)
    opened = D.latest_decision(d.source)
    assert review.take_review(opened.id) == corrected
    settled = D.settle_reopening(opened.id, by=d.owner, why="Reconciled")
    assert review.apply_reading(settled.id, read()) == corrected
    assert D.latest_decision(d.source).id == settled.id
    db.execute("INSERT INTO payments VALUES ('2026-04-30', 5)")
    revised = review.apply_reading(settled.id, read())
    current = D.latest_decision(d.source)
    assert [o.actual for o in review.versions(current.id)] == [90, 85, 120]
    assert [o.actual for o in review.versions(opened.id)] == [85, 120]
    assert review.apply_reading(d.id, first) == corrected
    with pytest.raises(ValueError, match="changed"):
        D.settle_reopening(opened.id, by=d.owner, why="Older review")
    assert review.take_review(opened.id) is None
    assert review.take_review(current.id) == revised
    assert review.take_review(current.id) is None
    assert D.latest_decision(d.source).id == current.id


def test_owner_recheck_retries_the_exact_interrupted_receipt(measured, monkeypatch):
    from pramanyx.knowledge.period_brief import connection_runner

    d, _, _, _ = measured

    def interrupt(*args, **kwargs):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(D, "book_decision", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            review.recheck(d.id, connection_runner)
    assert D.latest_decision(d.source).id == d.id
    prior = D.outcome_by_id(d.outcome)
    written = D._ledger().artifact_latest(prior.key)
    assert written["id"] != prior.id
    assert review.recheck(d.id, connection_runner)["changed"]
    final = D.latest_decision(d.source)
    assert final.outcome == written["id"]
    assert final.reopened_by == written["payload"]["extra"]["reading"]
    assert len(final.extra["reopened"]) == 1
    assert [o.actual for o in review.versions(final.id)] == [85, 120]


def test_owner_recheck_no_rows_keeps_previous_result(measured):
    from pramanyx.knowledge.period_brief import connection_runner

    d, _, db, _ = measured
    db.execute("DELETE FROM payments WHERE posted >= '2026-04-01'")
    with pytest.raises(ValueError, match="No confirmed reading"):
        review.recheck(d.id, connection_runner)
    assert D.latest_decision(d.source).id == d.id
    assert [o.actual for o in review.versions(d.id)] == [120]

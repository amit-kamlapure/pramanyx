"""Private local sheet and app versions. Only the browser's successful page events are synthetic."""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.apps import edits, test as app_test
from pramanyx.dashboards import sharing, versions
from pramanyx.dashboards.home import Home
from pramanyx.routers import apps, dashboards, sheets
from pramanyx.sheets import projection, service

PAGE = """<html><head></head><body><div data-pramanyx-block="sales">Sales</div>
<script>Pramanyx.query('sales',{object_type:'Sale'}).run()</script></body></html>"""
HOME = Home("sheets", "default", "sales")
BY = "user:private-reviewer"
AUDIENCE = [{"kind": "role", "id": "analyst", "name": "Analyst"}]
APP = "/apps/custom/sales"
QUERY = {"connection_id": HOME.connection_id}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "private-reviewer")
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", str(tmp_path / "system.db"))
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path / "state"))
    projection.reset()
    # Simulate a clean iframe with one successful query. No browser, query execution or network.
    browser = MagicMock()
    page = browser.new_context.return_value.new_page.return_value
    events = [{"type": "pramanyx:query", "status": "done", "name": "sales", "rows": 1}]
    page.evaluate.side_effect = lambda script, *args: 1 if script == "window.__events.length" else events
    page.locator.return_value.screenshot.return_value = b""
    driver = MagicMock()
    driver.sync_playwright.return_value.__enter__.return_value.chromium.launch.return_value = browser
    monkeypatch.setitem(sys.modules, "playwright.sync_api", driver)
    monkeypatch.setattr(app_test, "browser_path", lambda: "synthetic")
    app = FastAPI()
    for router in (apps.router, dashboards.router, sheets.router):
        app.include_router(router)
    with TestClient(app) as http:
        yield http
    projection.reset()


def link(sheet, field="c1"):
    return {"binding": {"sheet": sheet.id, "fields": [field], "settings": {}, "action": ""}}


def keep(client, sheet, app_id="sales", title="Sales"):
    response = client.put(f"/apps/custom/{app_id}", json={
        **QUERY, "title": title, "html": edits.with_edits(PAGE, link(sheet))})
    assert response.status_code == 200, response.text
    assert response.json()["test"]["status"] == "passed"


def test_publish_without_retest_keeps_the_previous_release_until_repaired(client):
    stable = service.create_blank(name="Stable", by=BY)
    trial = service.create_blank(name="Trial", by=BY)
    path = "/dashboards/sales/publish"
    targets = {"to": [{"kind": "role", "id": "viewer"}]}

    def read():
        return sharing.read_shared("sheets", HOME.owner, HOME.cockpit_id, reader="private-reader")["cockpit"]

    keep(client, stable)
    published = client.post(path, params=QUERY, json=targets)
    assert published.status_code == 200 and published.json()["version"] == 2, published.text
    original = read()
    assert original["version"] == 2
    assert client.post(path, params=QUERY, json=targets).json()["status"] == versions.UNCHANGED
    changed = client.post(APP + "/edits", json={**QUERY, "edits": link(trial)})
    assert changed.status_code == 200 and changed.json()["version"] == 3, changed.text
    assert client.delete(f"/sheets/{trial.id}").status_code == 200
    draft = versions.latest(HOME)
    assert draft["app"]["test"]["status"] == "passed"
    reader_before = read()
    assert reader_before["artifact_id"] == original["artifact_id"]

    blocked = client.post(path, params=QUERY, json=targets)
    assert blocked.status_code == 422, blocked.text
    detail = blocked.json()["detail"]
    assert detail["status"] == versions.REFUSED and "Linked sheet unavailable" in detail["sentences"][0]
    assert versions.latest(HOME) == draft and read() == reader_before
    assert [v["version"] for v in versions.history(HOME)] == [3, 2, 1]
    preview = client.get("/dashboards/shared/default/sales", params=QUERY)
    assert preview.status_code == 200, preview.text
    shared = preview.json()["cockpit"]
    assert shared["version"] == 2 and shared["kind"] == "custom_app"
    assert shared["app"]["html"] == original["app"]["html"]

    # Restore uses the earlier verdict. Publishing must check its own link afresh.
    restored = client.post("/dashboards/sales/restore", params=QUERY, json={"version": 2})
    assert restored.json()["version"] == 4 and read() == reader_before
    repaired = client.post(path, params=QUERY, json=targets)
    assert repaired.status_code == 200 and repaired.json()["version"] == 5, repaired.text
    assert read()["version"] == 5 and read()["app"] == original["app"]


def _reader_after_restart(tmp_path, group):
    """A fresh interpreter reads the disposable ledger. Only audience membership is simulated."""
    from pramanyx.kernel.ledger import Ledger

    database = Ledger.default().path.resolve()
    assert database.is_relative_to(tmp_path.resolve())
    env = dict(HOME=str(tmp_path), TMPDIR=str(tmp_path), PRAMANYX_SYSTEM_DB=str(database),
               PRAMANYX_STATE_DIR=str(tmp_path / "state"), PRAMANYX_SKIP_DOTENV="1",
               PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
               PRAMANYX_LLM_MODEL_FETCH="0", PRAMANYX_FALLBACK_BACKENDS="none",
               PRAMANYX_LOCAL_USER="private-reader")
    code = """
import json, sys
def offline(event, args):
    if event in ("socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto"):
        raise PermissionError(event)
sys.addaudithook(offline)
sys.path.insert(0, sys.argv[1])
from pramanyx.dashboards import sharing
sharing.audience_of = lambda _: {"groups": [json.loads(sys.argv[2])], "roles": []}
try:
    result = sharing.read_shared("sheets", "default", "sales", reader="private-reader")["cockpit"]
except sharing.Refused as exc:
    result = {"refused": str(exc)}
print(json.dumps(result))
"""
    output = subprocess.check_output([sys.executable, "-I", "-B", "-c", code,
                                      str(Path(__file__).resolve().parents[2]), json.dumps(group)],
                                     cwd=tmp_path, env=env, text=True, timeout=30)
    return json.loads(output.strip().splitlines()[-1])


@pytest.mark.parametrize("change", ["sheet", "field", "total_source", "unused_source", "unrelated"])
def test_publish_checks_sheet_at_commit(client, tmp_path, monkeypatch, change):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.sheets import combine, model

    group = {"kind": "group", "id": "review41", "name": "Review 41"}
    monkeypatch.setattr(sharing, "audience_of", lambda _: {"groups": [group], "roles": []})
    stable = service.create_blank(name="Stable", by=BY)
    trial = service.create_blank(name="Private trial", by=BY, columns=[{"name": "Code"}, {"name": "Note"}])
    other = service.create_blank(name="Other", by=BY)
    field = "c1"
    if change in {"total_source", "unused_source"}:
        combine.total_keep(trial, field, other.id, "c1", "count", "", name="Count", by=BY)
        if change == "total_source":
            field = model.get(trial.id).column("Count").id

    def publish():
        return client.post("/dashboards/sales/publish", params=QUERY, json={"to": [group]})

    def reader():
        return sharing.read_shared("sheets", HOME.owner, HOME.cockpit_id, reader="private-reader")["cockpit"]

    keep(client, stable)
    assert publish().json()["version"] == 2
    original = reader()
    checked, commit, field_checked, drop = (Event() for _ in range(4))
    ledger = Ledger.default()
    write, remove = ledger.artifact_write, service.remove_column

    def pause_write(kind, key, *args, **kwargs):
        if kind == versions.KIND and key == HOME.key:
            checked.set()
            assert commit.wait(15)
        return write(kind, key, *args, **kwargs)

    def pause_drop(*args, **kwargs):
        # The route already checked bound apps while the draft still pointed at Stable.
        field_checked.set()
        assert drop.wait(15)
        return remove(*args, **kwargs)

    with ThreadPoolExecutor(max_workers=2) as pool, monkeypatch.context() as pause:
        try:
            if change == "field":
                pause.setattr(service, "remove_column", pause_drop)
                pending = pool.submit(client.delete, f"/sheets/{trial.id}/columns/{field}")
                assert field_checked.wait(10)
            draft = client.post(APP + "/edits", json={**QUERY, "edits": link(trial, field)})
            assert draft.status_code == 200 and draft.json()["version"] == 3, draft.text
            saved = versions.latest(HOME)
            before = reader()
            assert before["artifact_id"] == original["artifact_id"]
            pause.setattr(ledger, "artifact_write", pause_write)
            publishing = pool.submit(publish)
            assert checked.wait(10)
            if change == "field":
                drop.set()
                assert pending.result(timeout=10).status_code == 200
                assert model.get(trial.id).column(field) is None
            else:
                target = trial if change == "sheet" else other
                assert client.delete(f"/sheets/{target.id}").status_code == 200
                assert model.get(target.id) is None
        finally:
            drop.set()
            commit.set()
        result = publishing.result(timeout=10)

    if change in {"unrelated", "unused_source"}:
        assert result.status_code == 200 and result.json()["version"] == 4, result.text
        assert reader()["version"] == 4 and reader()["artifact_id"] != original["artifact_id"]
        assert edits.of(reader()["app"]["html"])["binding"] == link(trial)["binding"]
    else:
        assert result.status_code == 422, result.text
        assert result.json()["detail"]["status"] == versions.REFUSED
        assert "changed" in result.json()["detail"]["sentences"][0]
        assert "Private trial" not in result.text and trial.id not in result.text
        assert versions.latest(HOME) == saved
        assert [v["version"] for v in versions.history(HOME)] == [3, 2, 1]
        assert reader() == before
    assert _reader_after_restart(tmp_path, group) == reader()


def _orders_and_total():
    from pramanyx.sheets import combine, model

    orders = service.create_blank(name="Orders", by=BY)
    payments = service.create_blank(name="Private payments", by=BY)
    service.add_row(orders, {"c1": "ORDER-41"}, by=BY)
    service.add_row(payments, {"c1": "ORDER-41"}, by=BY)
    combine.total_keep(orders, "c1", payments.id, "c1", "count", "", name="Count", by=BY)
    orders = model.get(orders.id)
    return orders, payments, orders.column("Count").id


@pytest.mark.parametrize("indirect", [False, True], ids=["linked-sheet", "selected-total"])
def test_open_app_rechecks_published_link_after_removal(client, tmp_path, monkeypatch, indirect):
    from pramanyx.dashboards import home, host

    group = {"kind": "group", "id": "review41", "name": "Review 41"}
    monkeypatch.setattr(sharing, "audience_of", lambda _: {"groups": [group], "roles": []})
    person = home.person_of
    monkeypatch.setattr(home, "person_of", lambda req: "private-reader"
                        if req.url.path.startswith("/dashboards/shared") else person(req))

    def listed_versions():
        result = client.get("/dashboards/shared", params=QUERY)
        assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
        return [item["version"] for item in result.json()["cockpits"]]

    orders, payments, total = _orders_and_total()
    target, field = (payments, total) if indirect else (orders, "c1")
    saved = client.put(APP, json={**QUERY, "title": "Sales", "html": edits.with_edits(PAGE, link(orders, field))})
    assert saved.json()["test"]["status"] == "passed"
    assert versions.publish(HOME, [group], approved_by=BY).version == 2
    original = sharing.read_shared("sheets", HOME.owner, "sales", reader="private-reader")["cockpit"]
    repair = service.create_blank(name="Replacement", by=BY)
    assert client.post(APP + "/edits", json={**QUERY, "edits": link(repair)}).json()["version"] == 3
    assert listed_versions() == [2]
    affected = client.get(f"/sheets/{target.id}/dependents").json()["apps"]

    # A read authorized before removal must not finish with the now broken page.
    started, resume = Event(), Event()
    resolve = host.range_state

    def pause_range(*args, **kwargs):
        result = resolve(*args, **kwargs)
        started.set()
        assert resume.wait(15)
        return result

    path = "/dashboards/shared/default/sales"
    assert client.get(path, params=QUERY).json()["cockpit"]["artifact_id"] == original["artifact_id"]
    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as pause:
        pause.setattr(host, "range_state", pause_range)
        loading = pool.submit(client.get, path, params=QUERY)
        try:
            assert started.wait(10)
            assert client.delete(f"/sheets/{target.id}").status_code == 200
        finally:
            resume.set()
        response = loading.result(timeout=10)
    assert response.status_code == 404
    assert "linked sheet" in response.json()["detail"].lower()
    assert target.id not in response.text and target.name not in response.text and "html" not in response.text
    assert listed_versions() == []
    assert client.get(path, params=QUERY).status_code == 404
    assert "refused" in _reader_after_restart(tmp_path, group)
    assert affected == [{"title": "Sales", "edition": "published"}]
    info = client.get(APP + "/release", params={**QUERY, "version": 3, "compare_version": 2}).json()
    assert info["sheet"]["status"] == "linked"
    assert info["comparison"]["sheet"]["status"] == ("missing_source" if indirect else "unavailable")
    assert versions.published(HOME.key)["artifact_id"] == original["artifact_id"]
    assert versions.publish(HOME, [group], approved_by=BY).version == 4
    assert listed_versions() == [4]
    assert _reader_after_restart(tmp_path, group)["version"] == 4


@pytest.mark.parametrize("indirect", [False, True], ids=["linked-sheet", "selected-total"])
def test_live_rows_discard_results_completed_during_removal(client, monkeypatch, indirect):
    orders, payments, total = _orders_and_total()
    path = f"/sheets/{orders.id}/rows"
    for url in (f"/sheets/{orders.id}", path):
        assert client.get(url).headers["cache-control"] == "private, no-store"
    ready, resume = Event(), Event()
    load = projection.read_rows

    def pause_after_query(*args, **kwargs):
        page = load(*args, **kwargs)
        assert page["rows"] == [[1, "ORDER-41", 1]]
        ready.set()
        assert resume.wait(15)
        return page

    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as pause:
        pause.setattr(projection, "read_rows", pause_after_query)
        loading = pool.submit(client.get, path)
        try:
            assert ready.wait(10)
            target = payments if indirect else orders
            assert client.delete(f"/sheets/{target.id}").status_code == 200
        finally:
            resume.set()
        response = loading.result(timeout=10)
    assert response.status_code in (404, 409) and "ORDER-41" not in response.text
    if indirect:
        page = client.get(path).json()
        assert page["rows"][0][page["columns"].index(total) + 1] is None
    else:
        assert client.get(path).status_code == 404


def test_interrupted_source_removal_clears_projected_total_on_restart(client, monkeypatch):
    orders, payments, total = _orders_and_total()
    assert projection.read_row(orders, 1)[total] == 1

    def interrupt(*_, **__):
        raise RuntimeError("after tombstone")

    with monkeypatch.context() as pause:
        pause.setattr(projection, "drop", interrupt)
        with pytest.raises(RuntimeError, match="after tombstone"):
            service.remove(payments, by=BY)
    stale = client.get(f"/sheets/{orders.id}/rows")
    assert stale.status_code == 409 and "ORDER-41" not in stale.text
    projection.reset()
    assert projection.read_row(orders, 1)[total] is None
    assert projection.check(orders)["same"]
    assert client.get(f"/sheets/{orders.id}/rows").json()["rows"] == [[1, "ORDER-41", None]]


def test_shared_app_checks_the_reader_even_when_the_operator_owns_the_sheet(client, monkeypatch):
    from pramanyx.sheets import model

    group = {"kind": "group", "id": "review41", "name": "Review 41"}
    monkeypatch.setattr(sharing, "audience_of", lambda _: {"groups": [group], "roles": []})
    private = service.create_blank(name="Confidential", by=BY)
    keep(client, private)
    assert versions.publish(HOME, [group], approved_by=BY).version == 2
    assert sharing.shared_with("sheets", "private-reader")
    private.sharing = "chosen"
    model.save(private, by=BY, what="synthetic private sheet")
    assert sharing.shared_with("sheets", "private-reader") == []
    with pytest.raises(sharing.Refused, match="linked sheet") as denied:
        sharing.read_shared("sheets", HOME.owner, "sales", reader="private-reader")
    assert private.name not in str(denied.value)
    assert sharing.read_shared("sheets", HOME.owner, "sales", reader="private-reviewer")["cockpit"]["version"] == 2


def test_source_warning_withholds_other_titles_and_ignores_unselected_total(client, monkeypatch):
    orders, payments, total = _orders_and_total()
    group = {"kind": "group", "id": "review41", "name": "Review 41"}
    monkeypatch.setattr(sharing, "audience_of", lambda _: {"groups": [group], "roles": []})
    keep(client, orders)
    assert versions.publish(HOME, [group], approved_by=BY).version == 2
    other = Home("sheets", "private-peer", "sales")
    assert versions.keep_app(other, {"title": "Sensitive", "html": edits.with_edits(PAGE, link(orders, total))},
                             source="synthetic", approved_by="user:private-peer").kept
    assert client.get(f"/sheets/{payments.id}/dependents").json()["apps"] == [{"withheld": True}]
    assert client.delete(f"/sheets/{payments.id}").status_code == 200
    assert sharing.read_shared("sheets", HOME.owner, "sales", reader="private-reader")["cockpit"]["version"] == 2


def test_broken_link_blocks_audience_change_but_never_unpublish(client):
    sheet = service.create_blank(name="Trial", by=BY)
    keep(client, sheet)
    assert versions.publish(HOME, AUDIENCE, approved_by=BY).version == 2
    assert client.delete(f"/sheets/{sheet.id}").status_code == 200
    changed = versions.publish(HOME, [{"kind": "role", "id": "viewer"}], approved_by=BY)
    assert changed.status == versions.REFUSED
    assert versions.latest(HOME)["published_to"] == AUDIENCE
    assert versions.publish(HOME, [], approved_by=BY).version == 3
    assert versions.latest(HOME)["published_version"] is None
    assert versions.publish(HOME, [], approved_by=BY).status == versions.UNCHANGED
    assert versions.publish(HOME, AUDIENCE, approved_by=BY).status == versions.REFUSED


def test_publish_checks_the_current_actor_without_exposing_private_metadata(client):
    from pramanyx.org.context import reset_actor, set_actor
    from pramanyx.sheets import model

    private = model.Sheet(id=model.new_id(), name="Private plan", table="private_plan",
                          created_by=BY, sharing="chosen",
                          columns=[model.Column(id="c1", name="Private target")])
    model.save(private, what="synthetic", by=BY)
    keep(client, private)
    token = set_actor("private-peer")
    try:
        refused = versions.publish(HOME, AUDIENCE, approved_by="user:private-peer")
    finally:
        reset_actor(token)
    assert refused.status == versions.REFUSED and "access withheld" in refused.sentences[0]
    assert "Private plan" not in str(refused) and "Private target" not in str(refused)
    assert versions.publish(HOME, AUDIENCE, approved_by=BY).version == 2


def test_removed_sheet_fails_retest_and_previous_publication_can_be_restored(client):
    original = service.create_blank(name="Original", by=BY)
    trial = service.create_blank(name="Trial", by=BY)
    keep(client, original)
    assert versions.publish(HOME, AUDIENCE, approved_by=BY).version == 2
    changed = client.post(APP + "/edits", json={**QUERY, "edits": link(trial)})
    assert changed.status_code == 200 and changed.json()["version"] == 3, changed.text
    keep(client, trial, "forecast", "Forecast")
    affected = client.get(f"/sheets/{trial.id}/dependents").json()["apps"]
    assert sorted((a["title"], a["edition"]) for a in affected) == [("Forecast", "draft"), ("Sales", "draft")]
    assert client.delete(f"/sheets/{trial.id}").status_code == 200
    result = client.post(APP + "/test", json=QUERY)
    assert result.status_code == 200, result.text
    verdict = result.json()["test"]
    assert verdict["status"] == "failed", verdict
    assert "sheet" in verdict["findings"][0].lower()
    assert versions.publish(HOME, AUDIENCE, approved_by=BY).status == versions.REFUSED
    read = sharing.read_shared("sheets", HOME.owner, HOME.cockpit_id, reader=HOME.owner)["cockpit"]
    assert read["version"] == 2 and edits.of(read["app"]["html"]) == {**edits.empty(), **link(original)}
    restored = client.post("/dashboards/sales/restore", params=QUERY, json={"version": 2})
    assert restored.status_code == 200, restored.text
    latest = versions.latest(HOME)
    assert (latest["version"], latest["state"], latest["published_version"]) == (5, "draft", 2)
    assert latest["app"] == read["app"]
    assert versions.version(HOME, 4)["app"]["test"]["status"] == "failed"


def test_release_compares_saved_links_and_reports_affected_editions_after_removal(client):
    stable = service.create_blank(name="Stable", by=BY)
    trial = service.create_blank(name="Trial", by=BY)
    keep(client, stable)
    assert versions.publish(HOME, AUDIENCE, approved_by=BY).version == 2
    keep(client, trial)
    keep(client, trial, "forecast", "Forecast")
    # Another owner's title and prompt must not appear, even to the sheet owner.
    other = Home("sheets", "private-peer", "sales")
    assert versions.keep_app(other, {"title": "Secret", "prompt": "Sensitive",
                                     "html": edits.with_edits(PAGE, link(trial))},
                             source="synthetic", approved_by="user:private-peer").kept
    params = {**QUERY, "version": 3, "compare_version": 2}
    path = APP + "/release"
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    info = response.json()
    assert info["owner"] == "private-reviewer" and info["published_version"] == 2
    assert info["sheet"]["name"] == "Trial" and info["sheet"]["fields"] == ["Name"]
    assert info["comparison"]["changes"] == ["Changed sheet"]
    assert info["comparison"]["sheet"]["name"] == "Stable"
    assert client.delete(f"/sheets/{trial.id}").status_code == 200
    after = client.get(path, params=params)
    assert after.json()["comparison"]["sheet"]["status"] == "linked"
    current = after.json()["sheet"]
    assert current["status"] == "unavailable"
    assert {"withheld": True} in current["affected"]
    assert sorted(a["title"] for a in current["affected"] if not a.get("withheld")) == ["Forecast", "Sales"]
    for private in ("private-peer", "Secret", "Sensitive", "Trial", "<html>", "prompt"):
        assert private not in after.text
    assert client.get(path, params={**params, "version": 2}).status_code == 409
    assert client.get(path, params={**params, "compare_version": 1}).status_code == 404
    assert client.get(path, params={**params, "connection_id": "different"}).status_code == 404
    assert versions.latest(HOME)["version"] == 3


def test_rejected_link_edits_leave_the_previous_version_alone(client):
    stable = service.create_blank(name="Stable", by=BY)
    keep(client, stable)
    # A column with the same display name as a stale field ID is not that field.
    trial = service.create_blank(name="Trial", by=BY, columns=[{"name": "c9"}, {"name": "Hidden"}])
    trial = service.update_column(trial, "c2", hidden=True, by=BY)
    for field in ("c9", "c2"):
        response = client.post(APP + "/edits", json={**QUERY, "edits": link(trial, field)})
        assert response.status_code == 422 and "missing or hidden" in response.text
    assert versions.latest(HOME)["version"] == 1


def test_withheld_sheet_is_never_described_or_passed(client):
    from pramanyx.sheets import model

    private = model.Sheet(id=model.new_id(), name="Private plan", table="private_plan",
                          created_by="user:other", sharing="chosen",
                          columns=[model.Column(id="c1", name="Private target")])
    model.save(private, what="synthetic", by=private.created_by)
    result = client.put(APP, json={**QUERY, "title": "Sales", "html": edits.with_edits(PAGE, link(private))})
    assert result.status_code == 200
    assert result.json()["test"]["status"] == "failed"
    response = client.get(APP + "/release", params={**QUERY, "version": 1})
    sheet = response.json()["sheet"]
    assert sheet["status"] == "withheld" and set(sheet) == {"status", "finding"}
    for private_text in ("Private plan", "Private target", "user:other"):
        assert private_text not in response.text and private_text not in result.text


def test_read_failure_never_falls_back_to_success_or_exposes_the_exception(client, monkeypatch):
    from pramanyx.sheets import model

    def offline(*args, **kwargs):
        raise RuntimeError("private traceback")

    trial = service.create_blank(name="Trial", by=BY)
    keep(client, trial)
    monkeypatch.setattr(model, "get", offline)
    blocked = versions.publish(HOME, AUDIENCE, approved_by=BY)
    assert blocked.status == versions.REFUSED and "could not be checked" in blocked.sentences[0]
    assert "private traceback" not in str(blocked) and versions.latest(HOME)["version"] == 1
    verdict = app_test.run("sheets", edits.with_edits(PAGE, link(trial)))
    assert verdict["status"] == "not_tested" and "could not be checked" in verdict["findings"][0]
    assert "private traceback" not in str(verdict)
    assert app_test.run("sheets", PAGE)["status"] == "passed"


def test_a_total_from_a_removed_sheet_fails_only_apps_using_that_field(client):
    from pramanyx.sheets import combine, model

    orders = service.create_blank(name="Orders", by=BY)
    payments = service.create_blank(name="Payments", by=BY)
    combine.total_keep(orders, "c1", payments.id, "c1", "count", "", name="Payments made", by=BY)
    total = model.get(orders.id).column("Payments made")
    html = edits.with_edits(PAGE, link(orders, total.id))
    assert app_test.run("sheets", html)["status"] == "passed"
    assert client.delete(f"/sheets/{payments.id}").status_code == 200
    verdict = app_test.run("sheets", html)
    assert verdict["status"] == "failed" and "removed sheet" in verdict["findings"][0]
    assert app_test.run("sheets", edits.with_edits(PAGE, link(orders)))["status"] == "passed"


def test_a_sheet_editor_can_check_their_link_but_does_not_get_owner_impact(client):
    trial = service.create_blank(name="Trial", by="user:second-reviewer")
    keep(client, trial)
    response = client.get(APP + "/release", params={**QUERY, "version": 1, "owner": "second-reviewer"})
    result = response.json()["sheet"]
    assert result["status"] == "linked" and result["owner"] == "second-reviewer"
    assert "affected" not in result
    assert response.json()["published_version"] is None

"""C5. Check the signed dry-run barrier, preservation, and atomic install."""

from types import SimpleNamespace
from hashlib import sha256
import json
import pytest
from fastapi import HTTPException

from pramanyx.intake import report_package as reports
from pramanyx.intake import portable
from pramanyx.metastore import store
from pramanyx.semantic.portable import PortableDefinition
from tests.unit.test_portable_definition import example, mapping


def inventory():
    return dict(
        format="inventory/1",
        definition=example(),
        principals=["steward", "unrestricted", "western"],
        query=dict(
            id="monthly",
            data_source_id="orders",
            query_text="SELECT MEASURE(net_sales) AS net_sales FROM order_book",
        ),
        dashboard=dict(
            title="Sales",
            dataset_query_id="monthly",
            filter="period",
            metric="net_sales",
            start="2024-02-01",
            end="2024-02-29",
            as_of="2024-03-15",
        ),
    )


def test_edited_and_rehashed_sql_is_not_trusted():
    d, layout, _ = reports.decode(json.dumps(inventory()))
    archive = reports.package(d, layout)
    assert reports.decode(json.dumps(archive)) == (d, layout, [])
    assert "West" in archive["files"]["queries/western.sql"]
    assert "West" not in archive["files"]["queries/unrestricted.sql"]
    name = "queries/western.sql"
    archive["files"][name] = "SELECT 1"
    archive["sha256"][name] = sha256(b"SELECT 1").hexdigest()
    with pytest.raises(HTTPException):
        reports.decode(json.dumps(archive))


@pytest.mark.parametrize(
    "change",
    [
        dict(history=["private note"]),
        dict(credentials="never"),
        dict(token="secret"),
        dict(format="other"),
    ],
)
def test_unrecognized_fields_refused(change):
    with pytest.raises(HTTPException):
        reports.decode(json.dumps(inventory() | change))


def test_dry_run_cannot_apply_incomplete_assets(monkeypatch):
    monkeypatch.setattr(portable, "destination", lambda *a, **k: (None, None))
    doc = inventory()
    doc["query"]["query_text"] = "DROP TABLE orders"
    doc["dashboard"]["dataset_query_id"] = "orphan"
    doc["principals"].append("extra")
    doc["unsupported"] = ["scheduled_delivery", "notebook"]
    body = reports.Transfer(contents=json.dumps(doc))
    result = reports.review(None, "dest", body)
    assert not result["review"]
    assert {r["asset"] for r in result["items"] if r["status"] == "blocked"} == {
        "query",
        "dashboard",
        "principals",
        "scheduled_delivery",
        "notebook",
    }
    assert "DROP" not in json.dumps(result)
    with pytest.raises(HTTPException):
        reports.review(None, "dest", body.model_copy(update={"approval": "a" * 64}))


def test_interrupt_replay_and_local_edit(tmp_path, monkeypatch):
    from pramanyx.ontology import vocabulary
    from pramanyx.semantic import metrics

    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "state.db")
    actor = SimpleNamespace(user_id="reviewer")
    dest = ("test", "private", "dest")

    def destination(*args, admin):
        assert admin
        return dest, actor

    monkeypatch.setattr(portable, "destination", destination)
    monkeypatch.setattr(vocabulary, "synonyms_for", lambda *args: [])
    monkeypatch.setattr(metrics, "list_metrics", lambda **kw: [])
    d = PortableDefinition.model_validate(example())
    b = mapping(d)
    monkeypatch.setattr(
        portable, "live_fields", lambda *a: {"orders": d.sources["orders"].fields}
    )
    monkeypatch.setattr(
        portable, "stamps", lambda *a: {role: str(i) for i, role in enumerate(b.groups)}
    )
    body = reports.Transfer(contents=json.dumps(inventory()), mapping=b)

    def plan(token=""):
        return reports.review(
            None, "dest", body.model_copy(update=dict(approval=token))
        )

    token = plan()["review"]
    assert token and not store.current_definitions(*dest)
    actor.user_id = "another"
    with pytest.raises(HTTPException):
        plan(token)
    actor.user_id = "reviewer"
    with monkeypatch.context() as mp:
        db = store._conn()

        class Fault:
            def execute(self, *args):
                return db.execute(*args)

            def commit(self):
                raise OSError("interrupted before commit")

            def close(self):
                db.rollback()
                db.close()

        real = store.append_definition

        def interrupt(*args, **kw):
            mp.setattr(store, "_conn", Fault)
            return real(*args, **kw)

        mp.setattr(store, "append_definition", interrupt)
        with pytest.raises(OSError):
            plan(token)
    assert not store.current_definitions(*dest)
    assert plan(token)["applied"]
    assert plan(plan()["review"])["status"] == "identical"
    exported = reports.export(None, "dest", d.id)
    assert not any(
        g in json.dumps(exported)
        for g in ["reviewer", "curators", "finance", "regional"]
    )
    assert store.current_definitions(*dest)[d.id]["generation"] == 1
    assert not store.list_grants(org_id=dest[0])
    d.revision += 1
    d.metrics["net_sales"].label = "Local read"
    change = portable.review(None, "dest", d, b, "")
    assert portable.review(None, "dest", d, b, change["review"])["applied"]
    assert not plan()["review"]
    with pytest.raises(HTTPException):
        plan(token)
    last = reports.export(None, "dest", d.id)
    assert "Local read" in last["files"]["definition.json"]
    assert last["files"]["dashboard.json"] == exported["files"]["dashboard.json"]


def test_protected():
    from pramanyx.rbac import Permission
    from pramanyx.rbac.policy import required_permission
    from pramanyx.workspace.catalog_access import _protected

    for method, suffix, permission in [
        ("POST", "migration", Permission.ADMIN_MANAGE_ORG),
        ("GET", "migration/{package}", Permission.ADMIN_MANAGE_ORG),
        ("POST", "statement", Permission.ANALYSIS_RUN),
    ]:
        path = "/intake/portable/{conn_id}/" + suffix
        assert required_permission(method, path) == permission
        assert _protected(method, path)

"""Private schema review with real definitions, receipts and a reversible DuckDB rename."""
from uuid import uuid4

import duckdb
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from pramanyx.briefing import guide
from pramanyx.briefing.models import BriefSubscription
from pramanyx.briefing.store import save_subscription
from pramanyx.cards.models import StoredCard
from pramanyx.cards.store import upsert_card
from pramanyx.connectors.file.local_upload import LocalUploadConnection, evict_base
from pramanyx.control_plane import vending
from pramanyx.dashboards.home import Home
from pramanyx.db.pool import evict_conn
from pramanyx.db.registry import add_connection
from pramanyx.kernel.ledger import Ledger
from pramanyx.kernel.registries import object_policies
from pramanyx.org.context import reset_actor, set_actor
from pramanyx.pipeline import incremental, schema_impact as impact
from pramanyx.savedquery.store import create_saved_query, update_saved_query
from pramanyx.semantic.answer_comparison import attribution
from pramanyx.trust.lineage_edges import column_edges

CHANGE = dict(table="main.orders", field="amount", replacement="net_amount")
SELECT = "SELECT o.amount FROM main.orders AS o"
ME = "private-operator"


@pytest.fixture
def review(tmp_path, monkeypatch, request):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path / "state"))
    # The suite pins the system ledger separately. Export this review's entire
    # audit trail without unrelated automations' criteria from earlier tests.
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", str(tmp_path / "review.db"))
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", ME)
    monkeypatch.setattr(object_policies, "tenancy", lambda: "private-policy")
    monkeypatch.setattr(object_policies, "applies", lambda: True)
    monkeypatch.setattr(object_policies, "apply", lambda conn, sql, dialect: sql)
    if getattr(request, "param", "") == "local_upload":
        monkeypatch.setattr(vending, "STORAGE_ROOT", tmp_path / "uploads")
        conn = add_connection("Private files", "local_upload", "local://")
        path = tmp_path / "orders.csv"
    else:
        path = tmp_path / "private.duckdb"
        with duckdb.connect(str(path)) as db:
            db.execute("CREATE TABLE orders (id INTEGER, amount INTEGER, other INTEGER, placed DATE)")
            db.execute("INSERT INTO orders VALUES (1, 12, 4, DATE '2026-01-01')")
        conn = add_connection("Private review", "duckdb", str(path))
    app = FastAPI()
    app.include_router(incremental.router)
    client = TestClient(app)  # no scheduler lifespan
    url = f"/pipelines/{conn}/schema-impact/"
    token = set_actor(ME)

    def post(action="preview", status=200, **fields):
        response = client.post(url + action, json={**CHANGE, **fields})
        assert response.status_code == status, response.text
        return response.json()

    try:
        yield conn, path, post
    finally:
        evict_conn(conn)
        if path.suffix == ".csv":
            evict_base(conn)
        reset_actor(token)
        client.close()


@pytest.fixture
def ten(review):
    conn, path, post = review

    def query(name, sql, owner=ME):
        return create_saved_query(conn, name, sql, owner=owner)

    query("Totals", "SELECT SUM(amount) FROM main.orders")
    query("Alias", SELECT, "another-owner")
    query("Filter", "SELECT id FROM main.orders WHERE amount > 5")
    query("Unqualified", "SELECT amount FROM orders")
    query("Wildcard", "SELECT * FROM main.orders")
    incremental.create(conn, incremental.PipelineDefinition(
        table="main.orders", name="Snapshot", key="id", measure="amount", mode="snapshot"
    ), incremental.pipeline_scope(conn, None))
    for title, sql, scope, ref in [
        ("Revenue", SELECT, "user", "default"),
        ("Trend", "SELECT id, amount FROM main.orders", "connection", conn),
        ("Hidden card", SELECT, "user", "another-owner"),
    ]:
        upsert_card(StoredCard(connection_id=conn, scope=scope, scope_ref=ref, title=title, kind="chart", sql=sql))
    ledger = Ledger.default()
    for name, extra in [("Saved total", {}), ("Hidden answer", {"answer_owner": "other"})]:
        ledger.artifact_write("chat_answer", uuid4().hex,
                              {"question": name, **attribution(None, None, ""), **extra},
                              conn_id=conn, lineage=column_edges([SELECT], dialect="duckdb"))
    check = guide.Check(id="total", label="Total", sql="SUM(amount)", tables=["main.orders"],
                        time_column="main.orders.placed")
    guide.save(conn, "main", guide.BriefingGuide(checks=[check]), by=ME, publish=True)
    guide.save(conn, "main", guide.BriefingGuide(checks=[]), by=ME)  # unpublished edit
    # No trigger, address, scheduler, heartbeat or network.
    save_subscription(BriefSubscription(conn_id=conn, name="Monday briefing", content="briefing",
                                        period="week", schema_name="main", enabled=True))
    save_subscription(BriefSubscription(conn_id=conn, name="Other schema", content="briefing",
                                        schema_name="archive"))
    query("Unrelated", "SELECT other FROM main.orders /* amount */")
    create_saved_query(conn, "Another dataset", "SELECT amount FROM orders", schema_name="archive")
    create_saved_query(uuid4().hex, "Other connection", SELECT)
    return conn, path, post


def test_ten_dependencies_and_rollback(ten):
    conn, path, post = ten
    report = post()
    expected = {"Totals": "verified", "Alias": "verified", "Filter": "verified",
                "Unqualified": "inferred", "Wildcard": "unknown", "Snapshot": "verified",
                "Revenue": "verified", "Trend": "verified", "Saved total": "verified",
                "Monday briefing": "verified"}
    rows = {row["name"]: row for row in report["consumers"]}
    assert report["present"] and not report["collision"] and not report["acknowledged"]
    assert len(report["consumers"]) == 10
    assert {name: row["level"] for name, row in rows.items()} == expected
    assert rows["Monday briefing"]["kind"] == "Scheduled briefing"
    assert rows["Saved total"]["kind"] == "Saved answer"
    assert rows["Trend"]["owner"] == "unknown"
    assert "another-owner" not in str(report) and SELECT not in str(report)
    for name in ("Alias", "Wildcard", "Trend", "Monday briefing"):
        post("acknowledge", 403, revision=report["revision"], consumer=rows[name]["id"])
    for name in ("Totals", "Revenue", "Saved total", "Unqualified"):
        post("acknowledge", revision=report["revision"], consumer=rows[name]["id"])
    assert sum(bool(r["acknowledged_at"]) for r in post()["consumers"]) == 4
    assert not post()["acknowledged"]
    evict_conn(conn)  # release the application's read-only handle for the fixture writer
    with duckdb.connect(str(path)) as db:
        assert db.execute(SELECT).fetchone() == (12,)
        db.execute("ALTER TABLE orders RENAME COLUMN amount TO net_amount")
    changed = post()
    assert not changed["present"] and changed["collision"]
    assert all(not row["can_acknowledge"] for row in changed["consumers"])
    post("regenerate", 409, revision=changed["revision"])
    evict_conn(conn)
    with duckdb.connect(str(path)) as db:
        db.execute("ALTER TABLE orders RENAME COLUMN net_amount TO amount")
        assert db.execute(SELECT).fetchone() == (12,)
    restored = post()
    assert restored["revision"] != report["revision"]
    assert not any(row["acknowledged_at"] for row in restored["consumers"])
    post("acknowledge", 409, revision=report["revision"], consumer=rows["Totals"]["id"])
    fresh = post("regenerate", revision=restored["revision"])
    assert fresh["revision"] != report["revision"]
    assert {r["name"]: r["level"] for r in fresh["consumers"]} == expected
    assert all(not row["acknowledged_at"] for row in fresh["consumers"])
    post("acknowledge", 409, revision=report["revision"], consumer=rows["Totals"]["id"])


def test_concurrent_schema_previews_preserve_newer_contract(review):
    ledger = Ledger.default()
    key = uuid4().hex
    initial = impact._observe_contract(ledger, key, None, {"amount": "INTEGER"})
    assert impact._observe_contract(ledger, key, None, {"amount": "INTEGER"}) == initial
    changed = impact._observe_contract(ledger, key, initial, {"amount": "DOUBLE"})
    with pytest.raises(HTTPException) as err:
        impact._observe_contract(ledger, key, initial, {"amount": "BIGINT"})
    assert err.value.status_code == 409
    assert ledger.kv_get(impact._OBSERVED, key) == changed
    restored = impact._observe_contract(ledger, key, changed, {"amount": "INTEGER"})
    assert restored != initial


def test_owner_acknowledgement_is_bound_to_definition_and_rename(review):
    conn, _, post = review
    q = create_saved_query(conn, "Owned", SELECT, owner=ME)
    first = post()
    params = dict(consumer=first["consumers"][0]["id"], revision=first["revision"])
    post("acknowledge", 422, owner=ME, **params)
    post("acknowledge", 409, replacement="other", **params)
    assert post("acknowledge", **params)["acknowledged"]
    assert post()["acknowledged"]
    assert not post(replacement="another")["acknowledged"]
    update_saved_query(q.id, sql=SELECT + " WHERE o.id = 1")
    post("acknowledge", 409, **params)
    assert not post()["acknowledged"]
    post(status=422, replacement="AMOUNT")
    post(status=422, field="amount; DROP TABLE orders")
    post(status=404, table="archive.orders")


def test_each_owner_must_acknowledge_their_own_definition(review, monkeypatch):
    conn, _, post = review
    for name in (ME, "colleague"):
        create_saved_query(conn, name, SELECT, owner=name)
    original = post()
    ids = {row["name"]: row["id"] for row in original["consumers"]}
    first = post("acknowledge", revision=original["revision"], consumer=ids[ME])
    assert not first["acknowledged"]
    assert first == post("acknowledge", revision=original["revision"], consumer=ids[ME])
    with monkeypatch.context() as other:
        other.setenv("PRAMANYX_LOCAL_USER", "colleague")
        token = set_actor("colleague")
        try:
            second = post()
            post("acknowledge", 403, revision=second["revision"], consumer=ids[ME])
            assert post("acknowledge", revision=second["revision"], consumer=ids["colleague"])["acknowledged"]
        finally:
            reset_actor(token)
    assert post()["acknowledged"]
    assert not post("regenerate", revision=post()["revision"])["acknowledged"]


def test_unresolved_consumers_and_receipt_confidence(review):
    conn, _, post = review
    save_subscription(BriefSubscription(conn_id=conn, name="Unguided", content="briefing"))
    create_saved_query(conn, "Broken", "SELECT amount FROM main.orders WHERE (", owner=ME)
    for name, lineage in [
        ("Only table", [("input", "table:main.orders", None)]),
        ("Possible", [("column", "column:main.orders.amount", '{"confidence":"possible"}')]),
    ]:
        Ledger.default().artifact_write("chat_answer", uuid4().hex,
                                        {"question": name, **attribution(None, None, "")},
                                        conn_id=conn, lineage=lineage)
    rows = post()["consumers"]
    assert {r["name"]: r["level"] for r in rows} == {
        "Only table": "unknown", "Possible": "inferred", "Unguided": "unknown", "Broken": "unknown"
    }


@pytest.mark.parametrize("review", ["local_upload"], indirect=True)
def test_workspace_upload_replace_and_restore(review):
    conn, path, post = review
    upload = LocalUploadConnection(connection_id=conn)

    def replace(column):
        path.write_text(f"id,{column},other\n1,12,4\n")
        upload.ingest_file(path)

    try:
        replace("amount")
        create_saved_query(conn, "Amount", SELECT, owner=ME)
        create_saved_query(conn, "Unaffected", "SELECT SUM(other) FROM main.orders", owner=ME)
        original = post()
        assert original["present"]
        params = dict(revision=original["revision"], consumer=original["consumers"][0]["id"])
        assert post("acknowledge", **params)["acknowledged"]
        # Ordinary refreshes of the same schema preserve review.
        replace("amount")
        assert post()["acknowledged"]
        replace("net_amount")
        missing = post(replacement=None)
        assert not missing["present"]
        assert [row["name"] for row in missing["consumers"]] == ["Amount"]
        assert not missing["consumers"][0]["can_acknowledge"]
        replace("amount")
        # No explicit regeneration or consumer edit should be needed.
        assert not post()["acknowledged"]
        post("acknowledge", 409, **params)
        current = post()
        assert post("acknowledge", revision=current["revision"], consumer=params["consumer"])["acknowledged"]
        # Even a change and rollback between two previews must be detected.
        replace("net_amount")
        replace("amount")
        evict_conn(conn)
        evict_base(conn)
        assert not post()["acknowledged"]
        create_saved_query(conn, "New query", SELECT, owner=ME)
        post("regenerate", 409, revision=original["revision"])
        restored = post("regenerate", revision=post()["revision"])
        assert restored["present"]
        assert sorted(row["name"] for row in restored["consumers"]) == ["Amount", "New query"]
    finally:
        upload.close()


def test_published_card_subscription_and_unreadable_dashboard(review):
    conn, _, post = review
    card = upsert_card(StoredCard(connection_id=conn, scope="user", scope_ref="default",
                                  title="Chart", kind="chart", sql=SELECT))
    home = Home(conn, "default", "sales")
    spec = {"root": "chart", "elements": {"chart": {"type": "Card", "props": {"card": card.id}}}}
    Ledger.default().artifact_write("cockpit", home.key, {"spec": spec, "published_to": [{"kind": "role", "id": "owner"}]},
                                    conn_id=conn)
    for name in ("sales", "retired"):
        save_subscription(BriefSubscription(conn_id=conn, name=name, dashboard=name,
                                            dashboard_owner="default", content="dashboard"))
    rows = post()["consumers"]
    assert {r["name"]: r["level"] for r in rows} == {"Chart": "verified", "sales": "verified", "retired": "unknown"}


def test_visibility_and_incomplete_answer_history(review, monkeypatch):
    conn, _, post = review
    create_saved_query(conn, "Owned", SELECT, owner=ME)
    Ledger.default().artifact_write("chat_answer", uuid4().hex, {"sql": SELECT, **attribution(None, None, "")},
                                    conn_id=conn)
    monkeypatch.setattr(impact, "_ANSWERS", 0)
    report = post()
    assert report["warnings"]
    assert not post("acknowledge", revision=report["revision"], consumer=report["consumers"][0]["id"])["acknowledged"]
    monkeypatch.setattr(incremental, "source_visible", lambda *args: False)
    post(status=404)
    monkeypatch.setattr(object_policies, "applies", lambda: False)
    post(status=403)


@pytest.mark.parametrize(("sql", "level"), [
    ('SELECT "o"."amount" FROM "main"."orders" AS o', "verified"),
    ("SELECT x.amount FROM main.orders o JOIN main.x x ON x.id=o.id", None),
    ("SELECT amount FROM main.orders o JOIN main.x x ON x.id=o.id", "inferred"),
    ("SELECT amount FROM archive.orders", None),
    ("WITH orders AS (SELECT 1 AS amount) SELECT amount FROM orders", None),
    ("SELECT 'amount' AS amount FROM main.orders -- amount", None),
    ("SELECT id AS amount FROM main.orders ORDER BY amount", None),
    ("SELECT count(*) FROM main.orders", None),
    ("SELECT id FROM main.orders; SELECT amount FROM main.orders", "verified"),
    ("SELECT id FROM main.orders ORDER BY amount", "verified"),
    ("SELECT o.* FROM main.orders o", "unknown"),
])
def test_field_binding(sql, level):
    evidence = impact.sql_evidence(sql, impact.Rename(**CHANGE))
    assert (evidence.level if evidence else None) == level


@pytest.mark.parametrize("review", ["local_upload", "duckdb"], indirect=True)
def test_preview_binds_qualified_tables_to_the_open_database(review):
    conn, path, post = review
    if path.suffix == ".csv":
        path.write_text("id,amount\n1,12\n")
        upload = LocalUploadConnection(connection_id=conn)
        try:
            upload.ingest_file(path)
        finally:
            upload.close()
        catalog = "memory"
    else:
        with duckdb.connect(str(path)) as db:
            catalog = db.execute("SELECT current_database()").fetchone()[0]
    sql = f'SELECT o.amount FROM "{catalog.upper()}".main.orders AS o'
    create_saved_query(conn, "Qualified", sql, owner=ME)
    create_saved_query(conn, "Foreign", "SELECT amount FROM elsewhere.main.orders", owner=ME)
    create_saved_query(conn, "Wildcard", f"SELECT * FROM {catalog}.main.orders", owner=ME)
    upsert_card(StoredCard(connection_id=conn, scope="user", scope_ref="default", kind="chart",
                           title="Qualified chart", sql=sql))
    for title, payload, edges in [
        ("SQL only", {"sql": sql}, []),
        ("Receipt", {}, column_edges([sql], dialect="duckdb")),
        ("Uncertain", {}, [("column", f"column:{catalog}.main.orders.amount", '{"confidence":"possible"}')]),
        ("No confidence", {}, [("column", f"column:{catalog}.main.orders.amount", None)]),
        ("Table only", {}, [("input", f"table:{catalog}.main.orders", None)]),
    ]:
        Ledger.default().artifact_write("chat_answer", uuid4().hex,
                                       {"question": title, **attribution(None, None, ""), **payload},
                                       conn_id=conn, lineage=edges)
    result = post()
    assert {row["name"]: row["level"] for row in result["consumers"]} == {
        "Qualified": "verified", "Qualified chart": "verified", "SQL only": "verified",
        "Receipt": "verified", "Uncertain": "inferred", "No confidence": "unknown",
        "Table only": "unknown", "Wildcard": "unknown",
    }
    assert sql not in str(result)


def test_published_guide_and_unconfirmed_database(review, monkeypatch):
    conn, path, post = review
    with duckdb.connect(str(path)) as db:
        catalog = db.execute("SELECT current_database()").fetchone()[0]
    table = f"{catalog}.main.orders"
    check = guide.Check(id="total", label="Total", sql="SUM(amount)", tables=[table],
                        time_column=f"{table}.placed")
    guide.save(conn, "main", guide.BriefingGuide(checks=[check]), by=ME, publish=True)
    save_subscription(BriefSubscription(conn_id=conn, name="Weekly", content="briefing", schema_name="main"))
    create_saved_query(conn, "Qualified", f"SELECT amount FROM {table}", owner=ME)
    create_saved_query(conn, "Ordinary", SELECT, owner=ME)
    result = post()
    assert {r["name"]: r["level"] for r in result["consumers"]} == {
        "Weekly": "verified", "Qualified": "verified", "Ordinary": "verified",
    }
    period = dict(field="placed", replacement="ordered_on")
    row, = post(**period)["consumers"]
    assert row["level"] == "verified"
    monkeypatch.setattr(impact, "_current_database", lambda db: None)
    uncertain = post()
    assert {r["name"]: r["level"] for r in uncertain["consumers"]} == {
        "Weekly": "unknown", "Qualified": "unknown", "Ordinary": "verified",
    }
    assert not any(r["can_acknowledge"] for r in uncertain["consumers"] if r["level"] == "unknown")
    row, = post(**period)["consumers"]
    assert row["level"] == "unknown"


def test_attached_catalog_with_the_same_schema_and_table():
    with duckdb.connect(":memory:") as db:
        db.execute("ATTACH ':memory:' AS elsewhere")
        db.execute("CREATE TABLE memory.main.orders AS SELECT 1 AS id, 12 AS amount")
        db.execute("CREATE TABLE elsewhere.main.orders AS SELECT 1 AS id, 99 AS amount")
        catalog = db.execute("SELECT current_database()").fetchone()[0]
        for alias, total, level in [("a", 12, "verified"), ("b", 99, None)]:
            sql = f"SELECT {alias}.amount FROM memory.main.orders a JOIN elsewhere.main.orders b USING (id)"
            assert db.execute(sql).fetchall() == [(total,)]
            evidence = impact.sql_evidence(sql, impact.Rename(**CHANGE), database=catalog)
            assert (evidence.level if evidence else None) == level


def test_catalog_case_folding_matches_duckdb():
    with duckdb.connect(":memory:") as db:
        for catalog, total in [("Café", 12), ("CAFÉ", 99)]:
            db.execute(f"""ATTACH ':memory:' AS "{catalog}" """)
            db.execute(f'CREATE TABLE "{catalog}".main.orders AS SELECT {total} AS amount')
        db.execute('USE "Café"')
        current = db.execute("SELECT current_database()").fetchone()[0]
        for catalog, total, level in [("CAFé", 12, "verified"), ("CAFÉ", 99, None)]:
            sql = f'SELECT amount FROM "{catalog}".main.orders'
            assert db.execute(sql).fetchall() == [(total,)]
            evidence = impact.sql_evidence(sql, impact.Rename(**CHANGE), database=current)
            assert (evidence.level if evidence else None) == level


@pytest.mark.parametrize(("rows", "error"), [
    ([], None), ([[None]], None), ([[""]], None), ([["live"], ["other"]], None), ([["live"]], "failed"),
])
def test_unconfirmed_catalog_metadata_cannot_verify_a_table(rows, error):
    from types import SimpleNamespace

    def read(label, sql, limit, *, internal):
        assert label == "__metadata__" and sql == "SELECT current_database()" and limit == 2 and internal
        return SimpleNamespace(rows=rows, error=error)

    assert impact._current_database(SimpleNamespace(execute_bounded=read)) is None


@pytest.mark.parametrize(("sql", "database", "level"), [
    ('SELECT "Live"."main"."orders"."amount" FROM "live"."main"."orders"', "live", "verified"),
    ('SELECT o.amount FROM "live.db".main.orders o', "live.db", "verified"),
    ("WITH q AS (SELECT amount FROM live.main.orders) SELECT * FROM q", "live", "verified"),
    ("SELECT amount FROM other.main.orders", "live", None),
    ("SELECT amount FROM live.archive.orders", "live", None),
    ('SELECT amount FROM "main.orders"', "live", None),
    ("SELECT a.amount FROM live.main.orders a JOIN other.main.orders b ON a.id=b.id", "live", "verified"),
    ("SELECT b.amount FROM live.main.orders a JOIN other.main.orders b ON a.id=b.id", "live", None),
    ("SELECT amount FROM live.main.orders a JOIN other.main.orders b ON a.id=b.id", "live", "inferred"),
    ("SELECT a.* FROM live.main.orders a", "live", "unknown"),
    ("SELECT amount FROM live.main.orders", None, "unknown"),
    ("SELECT amount FROM live..orders", "live", "unknown"),
    ("SELECT a.amount FROM live.main.orders a JOIN other.main.orders A ON TRUE", "live", "unknown"),
    ("SELECT id FROM live.main.orders a JOIN other.main.orders b USING (amount)", None, "unknown"),
    ("SELECT other.main.orders.amount FROM live.main.orders", "live", "unknown"),
    ("SELECT amount FROM live.main.orders o(amount, id)", "live", "unknown"),
    ("SELECT amount FROM live.main.orders()", "live", None),
    ("SELECT amount FROM parent.live.main.orders", "live", "unknown"),
])
def test_catalog_field_binding(sql, database, level):
    evidence = impact.sql_evidence(sql, impact.Rename(**CHANGE), database=database)
    assert (evidence.level if evidence else None) == level


def test_appointed_schedule_owner_and_current_approval_bind_review(review, monkeypatch):
    from pramanyx.briefing import approval
    from pramanyx.notifications.models import ActionTrigger
    from pramanyx.notifications.store import save_trigger

    conn, _, post = review
    check = guide.Check(id="total", label="Total", sql="SUM(amount)", tables=["main.orders"],
                        time_column="main.orders.placed")
    guide.save(conn, "main", guide.BriefingGuide(checks=[check]), by="guide-writer", publish=True)
    marker = "private-schedule-target"
    trigger = save_trigger(ActionTrigger(id=uuid4().hex, name=marker, type="webhook",
                                         url=f"https://{marker}.invalid"))
    sub = save_subscription(BriefSubscription(conn_id=conn, name="Monday", content="briefing",
                                              schema_name="main", trigger_id=trigger.id), created_by="creator")
    assert post()["consumers"][0]["owner"] == "unknown"
    assigned = approval.assign_owner(sub.id, ME, principal=None)
    pending = post()
    item, = pending["consumers"]
    assert item["owner"] == "you" and not item["can_acknowledge"]
    post("acknowledge", 403, revision=pending["revision"], consumer=item["id"])
    scope = approval.approval_status(assigned)["scope"]
    assert scope
    approved = approval.approve_schedule(sub.id, principal=None, expected_scope=scope)
    ready = post()
    assert ready["consumers"][0]["can_acknowledge"] and not ready["acknowledged"]
    params = dict(revision=ready["revision"], consumer=item["id"])
    confirmed = post("acknowledge", **params)
    assert confirmed["acknowledged"]
    approved.last_status = "ok"
    approved.delivered += 1
    save_subscription(approved)
    assert post() == confirmed
    for hidden in (marker, "guide-writer", "creator", scope, ME):
        assert hidden not in str(confirmed)
    with monkeypatch.context() as other:
        other.setenv("PRAMANYX_LOCAL_USER", "creator")
        actor = set_actor("creator")
        try:
            colleague = post()
            assert colleague["consumers"][0]["owner"] == "other" and colleague["acknowledged"]
            post("acknowledge", 403, revision=colleague["revision"], consumer=item["id"])
        finally:
            reset_actor(actor)
    trigger.url = "https://replacement.invalid"
    save_trigger(trigger)
    changed = post()
    assert changed["revision"] != ready["revision"] and not changed["acknowledged"]
    assert not changed["consumers"][0]["can_acknowledge"]
    post("acknowledge", 409, **params)
    approval.approve_schedule(sub.id, principal=None, expected_scope=approval.approval_status(approved)["scope"])
    renewed = post()
    assert renewed["consumers"][0]["can_acknowledge"] and not renewed["acknowledged"]
    assert post("acknowledge", revision=renewed["revision"], consumer=item["id"])["acknowledged"]
    approval.assign_owner(sub.id, ME, principal=None)
    reset = post()
    assert not reset["acknowledged"] and not reset["consumers"][0]["can_acknowledge"]


def test_dashboard_subscription_binds_subscriber_and_published_version(review):
    conn, _, post = review
    card = upsert_card(StoredCard(connection_id=conn, scope="user", scope_ref="default",
                                  title="Chart", kind="chart", sql=SELECT))
    home = Home(conn, "default", "sales")
    spec = {"root": "chart", "elements": {"chart": {"type": "Card", "props": {"card": card.id}}}}

    def publish(title):
        Ledger.default().artifact_write("cockpit", home.key, {
            "spec": dict(spec, title=title), "published_to": [{"kind": "role", "id": "owner"}],
            "publication_owner": "publisher"}, conn_id=conn)

    publish("Original")
    save_subscription(BriefSubscription(conn_id=conn, name="Export", content="dashboard",
                                        dashboard="sales", dashboard_owner="default",
                                        scheduled_by=ME, reader="user:default"))
    report = post()
    row, = [r for r in report["consumers"] if r["kind"] == "Subscription"]
    assert row["owner"] == "you" and row["can_acknowledge"]
    params = dict(revision=report["revision"], consumer=row["id"])
    confirmed = post("acknowledge", **params)
    assert any(r["acknowledged_at"] for r in confirmed["consumers"])
    publish("New publication")
    post("acknowledge", 409, **params)
    assert not any(r["acknowledged_at"] for r in post()["consumers"])


def test_visible_publisher_placements_without_private_card_details(review):
    conn, _, post = review
    publisher = "someone-else"
    card = upsert_card(StoredCard(connection_id=conn, scope="user", scope_ref=publisher,
                                  title="Private card title", kind="chart", sql=SELECT))
    other = upsert_card(StoredCard(connection_id=conn, scope="user", scope_ref=publisher,
                                   title="Unrelated", kind="chart", sql="SELECT id FROM main.orders"))
    for name, placed in [("Active", card), ("Different", other)]:
        spec = {"root": "chart", "elements": {"chart": {"type": "Card", "props": {"card": placed.id}}}}
        Ledger.default().artifact_write("cockpit", Home(conn, publisher, name).key,
            {"spec": spec, "published_to": [{"kind": "role", "id": "owner"}]}, conn_id=conn)
        save_subscription(BriefSubscription(conn_id=conn, name=name, content="dashboard",
                                            dashboard=name, dashboard_owner=publisher,
                                            reader="user:default", scheduled_by=ME))
    result = post()
    assert {c["name"]: c["level"] for c in result["consumers"]} == {"Active": "verified", "Different": "unknown"}
    for private in (publisher, card.title, card.id, SELECT):
        assert private not in str(result)


def test_workspace_guide_tracks_enabled_period_field_and_review(review):
    from pramanyx.briefing import approval
    from pramanyx.workspace.context import workspace_scope
    from pramanyx.workspace.store import create_workspace

    conn, _, post = review
    workspace = create_workspace("Impact", [conn])
    with workspace_scope(workspace.id):
        check = guide.Check(id="weekly", label="Weekly", sql="SUM(amount)", tables=["main.orders"],
                            time_column="main.orders.placed")
        guide.save(conn, None, guide.BriefingGuide(checks=[check]), by=ME, publish=True)
        sub = save_subscription(BriefSubscription(conn_id=conn, name="Weekly", content="briefing",
                                                  workspace_wide=True, workspace_id=workspace.id))
        assigned = approval.assign_owner(sub.id, ME, principal=None)
        approval.approve_schedule(sub.id, principal=None, expected_scope=approval.approval_status(assigned)["scope"])
        change = dict(field="placed", replacement="ordered_on")
        result = post(**change)
        row, = result["consumers"]
        assert row["level"] == "verified" and row["can_acknowledge"]
        assert post("acknowledge", revision=result["revision"], consumer=row["id"], **change)["acknowledged"]
        guide.save(conn, None, guide.BriefingGuide(checks=[]), by=ME, publish=True)
        updated = post(**change)
        assert not updated["acknowledged"] and updated["consumers"][0]["level"] == "unknown"


def test_unresolved_is_advisory_and_exception_is_private_to_a_revision(ten, monkeypatch):
    from pramanyx.govern import actions

    conn, _, post = ten
    emitted = []
    original = actions.audit

    def observe(*args, **kwargs):
        emitted.append((args, kwargs))
        original(*args, **kwargs)

    monkeypatch.setattr(actions, "audit", observe)
    first = post()
    revision = first["revision"]
    assert first["unresolved"] and not first["warning_log_failed"]
    assert not first["can_record_exception"]
    assert emitted[-1][0][2] == "unresolved"
    post("exception", 403, revision=revision)
    monkeypatch.setattr(impact, "_administrator", lambda request: True)
    assert post()["can_record_exception"]
    recorded = post("exception", revision=revision)
    assert recorded["exception_at"] and not recorded["can_record_exception"]
    assert recorded["unresolved"] and not recorded["acknowledged"]
    assert recorded["consumers"] == first["consumers"]
    assert post("exception", revision=revision)["exception_at"] == recorded["exception_at"]
    assert sum(a[2] == "exception_recorded" for a, _ in emitted) == 1
    from pramanyx.govern import audit_categories

    events = [e for e in audit_categories.feed(category="action_decision") if "schema.impact" in e.summary]
    assert [e.summary.split()[0] for e in events].count("exception_recorded") == 1
    assert any(e.summary.startswith("unresolved ") for e in events)
    for fmt in ("jsonl", "csv"):
        export = "".join(audit_categories.export_rows(fmt=fmt, category="action_decision"))
        assert all(event.summary in export for event in events)
        for private in ("Monday briefing", "orders", "amount", "Alias", conn):
            assert private not in str(emitted) and private not in export
    refreshed = post("regenerate", revision=revision)
    assert not refreshed["exception_at"] and refreshed["revision"] != revision
    post("exception", 409, revision=revision)


def test_failed_impact_logging_preserves_warning_but_cannot_record_exception(ten, monkeypatch):
    from pramanyx.govern import actions

    def offline(*args, **kwargs):
        raise OSError("private audit unavailable")

    _, _, post = ten
    monkeypatch.setattr(impact, "_administrator", lambda request: True)
    monkeypatch.setattr(actions, "audit", offline)
    report = post()
    assert report["unresolved"] and report["warning_log_failed"]
    post("exception", 503, revision=report["revision"])
    assert not post()["exception_at"]


def test_verified_impact_does_not_offer_an_exception(review, monkeypatch):
    conn, _, post = review
    create_saved_query(conn, "Single exact match", SELECT, owner=ME)
    monkeypatch.setattr(impact, "_administrator", lambda request: True)
    report = post()
    assert not report["unresolved"] and not report["can_record_exception"]
    post("exception", 409, revision=report["revision"])

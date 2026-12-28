"""C6 in signed Chrome. Run python scripts/verify_retail_case.py <fresh-output>.

Use a disposable build, HOME and output under /private/tmp, with the isolated
web UI on localhost:3001, PRAMANYX_SKIP_DOTENV=1 and PRAMANYX_DISABLE_SCHEDULERS=1.
Only the fixture owner writes DuckDB. All case work goes through the UI.
"""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

import duckdb
import httpx
from playwright.sync_api import expect, sync_playwright

from benchmark_retail import DDL
from retail_setup import setup_retail
from verify_catalog_paths import sign_in
from verify_incremental_ui import ORIGIN, local_signing_keys, service
from verify_portable import GROUPS, button, open_reports
from verify_reader_scope import PORT

API = f"http://localhost:{PORT}"
SCRATCH = Path("/private/tmp")
MEMBERS = {
    "owner": GROUPS["steward"],
    "finance": GROUPS["unrestricted"],
    "colleague": GROUPS["unrestricted"],
    "regional": GROUPS["western"],
    "unauthorized": None,
}
RENAMED = {
    "order_id": "sale_key",
    "order_date": "sold_on",
    "region": "territory",
    "status": "sale_state",
    "order_cents": "sale_minor",
    "refund_date": "credited_on",
    "refund_cents": "credit_minor",
}
BEFORE, DAY = "2024-02-28", "2024-02-29"
FINDING = "Completed sales fell by $30.00. No refunds were posted. One cancelled order was excluded."
DECISION = "Hold the February close until Finance reconciles late credits."
NOTE = "Reviewed the late credit against the original completed sales."
TITLE = "A decision outcome changed"

# Same catalog grants, row policies and restricted fields as verify_report_move.
# Run product imports only in the new installation with its own state directory.
SEED = """
import json, sys
from pathlib import Path
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.metastore.store import add_grant
from pramanyx.ontology.models import EntityProperty, OntologyEntity, OntologyGraph, RowPolicy, Sensitivity
from pramanyx.ontology.store import save_ontology
from pramanyx.org.context import set_org_id
from pramanyx.rbac import groups
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace

register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
members, table, fields, types, private = json.load(sys.stdin)
for group in set(members.values()) - {None}:
    groups.upsert_group("default", group, group.title())
for role, group in members.items():
    email = role + "@example.invalid"
    assign_role("default", email, "owner" if role == "owner" else "analyst")
    add_grant("user:" + email, "workspace:default", privilege="catalog_read",
              source="explicit", org_id="default")
    if group:
        groups.add_member("default", group, "user:" + email)

path = Path("retail.duckdb").resolve()
assert path.is_file()
cid = add_connection("Retail orders", "duckdb", str(path), meta={"schema_name": "main"})
entity = OntologyEntity(
    id="Order", display_name="Order", identity_key=fields["order_id"],
    grain_verified=True, source_tables=[table],
    properties={n: EntityProperty(name=n, data_type=t) for n, t in types.items()},
    row_policies=[
        RowPolicy(group="finance"),
        RowPolicy(group="regional", conditions=[{"path": fields["region"], "op": "=", "value": "West"}]),
    ],
    sensitive={
        fields["order_id"]: Sensitivity(level="confidential", visible_to=["finance", "regional"]),
        private: Sensitivity(level="confidential", visible_to=["restricted"]),
    },
)
save_ontology(cid, "main", "retail", OntologyGraph(
    connection_id=cid, schema_name="main", schema_fingerprint="retail", entities={"Order": entity}))
print(cid)
"""


def seed(root, renamed):
    shutil.copytree(
        "pramanyx",
        root / "pramanyx",
        ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.duckdb*", ".env*"),
    )
    (root / "data").mkdir()
    # The isolated service runs from the package alone. Include the same
    # resource as the wheel, without depending on the source UI directory.
    template = root / "pramanyx" / "record" / "portableExample.json"
    shutil.copyfile("web/lib/portableExample.json", template)
    example = json.loads(template.read_bytes())
    logical = example["sources"]["orders"]["fields"]
    assert example["id"] == "order_book" and logical.keys() == RENAMED.keys()
    fields = RENAMED if renamed else {k: k for k in logical}
    table, private = (
        ("sales_journal", "staff_memo") if renamed else ("orders", "private_note")
    )
    ddl = re.sub(r"\w+", lambda m: fields.get(m[0], m[0]), DDL)
    with duckdb.connect(str(root / "retail.duckdb")) as db:
        db.execute(f"CREATE TABLE {table} {ddl}")
        db.executemany(
            f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("E1", BEFORE, "East", "completed", 10000, None, 0),
                ("W1", BEFORE, "West", "completed", 5000, None, 0),
                ("E2", DAY, "East", "completed", 7000, None, 0),
                ("W2", DAY, "West", "completed", 5000, None, 0),
                ("X2", DAY, "East", "cancelled", 99900, None, 0),
            ],
        )
        db.execute(
            f"ALTER TABLE {table} ADD COLUMN {private} VARCHAR DEFAULT 'do-not-copy'"
        )
        types = {n: t for n, t, *_ in db.execute(f"DESCRIBE {table}").fetchall()}
    env = dict(
        PATH=os.environ["PATH"],
        HOME=str(root),
        PRAMANYX_SKIP_DOTENV="1",
        PRAMANYX_DISABLE_SCHEDULERS="1",
        PRAMANYX_STATE_DIR=str(root / "data"),
        PRAMANYX_REQUIRE_IDENTITY="1",
        PRAMANYX_DEPLOYMENT_ORG="default",
        PRAMANYX_EMBED_BACKEND="disabled",
    )
    cid = (
        subprocess.check_output(
            [sys.executable, "-c", SEED],
            cwd=root,
            env=env,
            text=True,
            input=json.dumps([MEMBERS, table, fields, types, private]),
        )
        .strip()
        .splitlines()[-1]
    )
    mapping = dict(
        schema_name="main",
        tables={"orders": dict(table=table, columns=fields)},
        groups=GROUPS,
    )
    return cid, mapping


def post_credit(root, mapping):
    # Backfill an earlier order. Only the posting day should change.
    orders = mapping["tables"]["orders"]
    c = orders["columns"]
    path = root / "retail.duckdb"
    assert path.is_file() and not path.is_symlink()
    with duckdb.connect(str(path)) as db:
        changed = db.execute(
            f"""UPDATE {orders["table"]}
                SET {c["refund_date"]} = ?, {c["refund_cents"]} = 3000
                WHERE {c["order_id"]} = 'E1' AND {c["refund_date"]} IS NULL
                RETURNING {c["refund_cents"]}""",
            [DAY],
        ).fetchall()
        assert changed == [(3000,)]


def metric(page, cid, day, cents, *, cancelled=0, refunded=0):
    panel = open_reports(page, cid)
    card = panel.get_by_test_id("portable-metric")
    expect(card).to_contain_text("Net sales", timeout=15000)
    for label in ("From", "Through"):
        field = card.get_by_label(label, exact=True)
        field.fill(day)
        expect(field).to_have_value(day)
    with page.expect_response(
        lambda r: r.url == f"{API}/query/portable/{cid}" and r.request.method == "POST"
    ) as run:
        button(card, "Run metric").click()
    reply = run.value
    assert reply.ok, reply.status
    body = reply.request.post_data_json
    assert body["id"] == "order_book" and body["start"] == body["end"] == day
    result = reply.json()
    (row,) = result["rows"]
    values = dict(zip(result["columns"], row, strict=True))
    assert int(values["net_sales"]) == cents
    assert int(values["gross_sales"]) == cents + refunded
    assert int(values["posted_refunds"]) == refunded
    assert int(values["cancelled_orders"]) == cancelled
    receipt = result["receipt_id"]
    assert receipt
    expect(card.get_by_test_id("metric-value")).to_have_text(f"${cents / 100:,.2f}")
    expect(card).to_contain_text(receipt)


def case_view(page, reply, *, denied=False):
    case = page.get_by_test_id("retail-case")
    if denied:
        assert reply.status in (403, 404), (reply.request.method, reply.status)
        assert not {"events", "history", "decision", "incident"} & reply.json().keys()
        expect(case).to_have_count(0)
        expect(
            page.get_by_test_id("retail-case-page").get_by_role("alert")
        ).to_be_visible()
        for text in (DECISION, FINDING, NOTE, "$150.00", "$120.00", "$90.00"):
            expect(page.locator("body")).not_to_contain_text(text)
        return
    assert reply.ok, (reply.request.method, reply.status, reply.json().get("detail"))
    assert "no-store" in reply.headers["cache-control"]
    data = reply.json()
    assert data["case"].startswith("retail_") and data["incident"]
    expect(case).to_be_visible()
    for attr, key in (
        ("case", "case"),
        ("incident", "incident"),
        ("revision", "version"),
    ):
        expect(case).to_have_attribute("data-" + attr, str(data[key]))
    expect(case).to_have_attribute("aria-busy", "false")
    expect(case).to_contain_text(f"{BEFORE} to {BEFORE} · $150.00")
    expect(case).to_contain_text(f"{DAY} to {DAY} · $120.00")
    return data


def act(page, cid, label, field=None, text=None, *, denied=False):
    start = label == "Explain decline"
    scope = page.get_by_test_id("portable-metric" if start else "retail-case")
    version = 0 if start else int(scope.get_attribute("data-revision"))
    if not start:
        case_id = scope.get_attribute("data-case")
        incident = scope.get_attribute("data-incident")
    if field:
        scope.get_by_label(field, exact=True).fill(text)
    with page.expect_response(
        lambda r: (
            r.url == f"{API}/query/portable/{cid}/cases" and r.request.method == "POST"
        )
    ) as event:
        button(scope, label).click()
    view = case_view(page, event.value, denied=denied)
    if not denied:
        assert view["version"] == version + 1
        if not start:
            assert view["case"] == case_id and view["incident"] == incident
    print(label, event.value.status, flush=True)
    return view


def visit(page, cid, initial, *, link=None, denied=False):
    key = initial["case"]
    with page.expect_response(
        lambda r: (
            r.url == f"{API}/query/portable/{cid}/cases/{key}"
            and r.request.method == "GET"
        ),
        timeout=45000,
    ) as event:
        if link is None:
            page.goto(
                f"{ORIGIN}/?tab=record&layer=decisions&conn={cid}&workspace_id=default&id={key}",
                wait_until="commit",
                timeout=55000,
            )
        else:
            link.click()
    view = case_view(page, event.value, denied=denied)
    if not denied:
        for name in ("case", "incident", "period", "definition"):
            assert view[name] == initial[name]
        assert view["events"][0] == initial["events"][0]
        expect(page.get_by_test_id("retail-case")).to_contain_text(FINDING)
    return view


def private_to_starter(page, view, decision):
    assert not {"decision", "history", "pending"} & view.keys()
    case = page.get_by_test_id("retail-case")
    for text in (decision, DECISION, NOTE, "$90.00"):
        assert text not in json.dumps(view)
        expect(case).not_to_contain_text(text)
    for label in ("Record as decision owner", "Recheck outcome", "Mark reviewed"):
        expect(button(case, label)).to_have_count(0)


def inbox(page, cid, pending=None):
    with page.expect_response(
        lambda r: (
            r.url.split("?")[0] == API + "/needs-you" and r.request.method == "GET"
        ),
        timeout=45000,
    ) as event:
        page.goto(
            f"{ORIGIN}/?tab=inbox&lane=for_you&workspace_id=default&conn={cid}",
            wait_until="commit",
            timeout=55000,
        )
    reply = event.value
    assert reply.ok and "no-store" in reply.headers["cache-control"]
    data = reply.json()
    assert "Retail reviews unavailable." not in data["said"]
    rows = [r for lane in data["lanes"] for r in lane.get("rows", [])]
    items = [r for r in rows if r["source"] == "outcome_review"]
    assert not any(r["source"] == "decision_reopened" for r in rows)
    expect(page.get_by_test_id("needs-you")).to_be_visible(timeout=15000)
    link = page.get_by_role("link", name=TITLE, exact=False)
    count = int(pending is not None)
    assert len(items) == count, (len(items), count)
    expect(link).to_have_count(count)
    if pending is None:
        return
    (item,) = items
    assert item["lane"] == "for_you" and item["title"] == TITLE and not item["line"]
    assert item["resolve"]["id"] == pending["case"] and not item["read"]
    assert item["connection_id"] == cid and item["key"].startswith("outcome_review:")
    assert not {"actual", "values", "history", "versions"} & item.keys()
    expect(link).to_be_visible()
    for text in (DECISION, FINDING, "$"):
        assert text not in json.dumps(item)
        expect(link).not_to_contain_text(text)
    assert parse_qs(urlsplit(link.get_attribute("href")).query) == {
        "tab": ["record"],
        "layer": ["decisions"],
        "workspace_id": ["default"],
        "conn": [cid],
        "id": [pending["case"]],
    }
    return item["key"], link


def revoke(admin, cid):
    admin.goto(f"{ORIGIN}/?tab=settings&layer=access&conn={cid}", timeout=55000)
    groups = admin.locator("#access-groups")
    groups.get_by_role("button", name=re.compile(r"^Finance\b")).click()
    remove = button(groups, "Remove user:finance@example.invalid")
    with admin.expect_response(
        lambda r: (
            r.url.split("?")[0] == API + "/groups/finance/members"
            and r.request.method == "DELETE"
        )
    ) as event:
        remove.click()
    assert event.value.ok and event.value.json()["removed"]
    expect(remove).to_have_count(0)
    expect(button(groups, "Remove user:colleague@example.invalid")).to_be_visible()


def start(pages, cid, mapping, out):
    panel = setup_retail(pages["owner"], cid, mapping, confirm=True)
    expect(panel).to_contain_text("Report installed")
    pages["owner"].screenshot(path=out / "setup.png")
    regional = pages["regional"]
    metric(regional, cid, DAY, 5000)
    regional.screenshot(path=out / "west.png")
    panel = open_reports(pages["unauthorized"], cid)
    expect(panel).to_contain_text("No definitions available", timeout=15000)
    expect(button(panel, "Explain decline")).to_have_count(0)

    starter, peer = pages["finance"], pages["colleague"]
    metric(starter, cid, BEFORE, 15000)
    metric(starter, cid, DAY, 12000, cancelled=1)
    initial = act(starter, cid, "Explain decline")
    case = starter.get_by_test_id("retail-case")
    (head,) = initial["events"]
    assert head["baseline"]["start"] == head["baseline"]["end"] == BEFORE
    assert head["period"]["start"] == head["period"]["end"] == DAY
    assert head["period"]["id"] == "order_book"
    assert head["incident"]["id"] == initial["incident"]
    for key, cents in (("prior", 15000), ("current", 12000)):
        reading = head[key]
        assert reading["values"] == dict(
            net_sales=cents,
            gross_sales=cents,
            posted_refunds=0,
            completed_orders=2,
        )
        assert reading["receipt"]
        expect(case).to_contain_text("SQL receipt " + reading["receipt"])
    assert head["prior"]["receipt"] != head["current"]["receipt"]
    case.get_by_text("Approved definition and evidence", exact=True).click()
    expect(case.locator("details")).to_contain_text(initial["definition"]["meaning"])
    expect(case.locator("details")).to_contain_text("Cancelled orders excluded")
    case.screenshot(path=out / "evidence.png")

    act(starter, cid, "Record finding", "Finding", FINDING)
    expect(case).to_contain_text(FINDING)
    owned = act(starter, cid, "Record as decision owner", "Decision", DECISION)
    expect(case).to_contain_text(DECISION)
    assert owned["history"][0]["actor"] == "finance@example.invalid"
    act(starter, cid, "Offer handoff", "Handoff to", "colleague@example.invalid")
    offered = visit(peer, cid, initial)
    assert offered["canAccept"] and not offered["canControl"]
    private_to_starter(peer, offered, owned["decision"])
    accepted = act(peer, cid, "Accept handoff")
    assert accepted["canControl"] and not accepted["canAccept"]
    assert accepted["controller"] == "colleague@example.invalid"
    assert accepted["incident"] == initial["incident"]
    private_to_starter(peer, accepted, owned["decision"])
    peer.screenshot(path=out / "handoff.png")
    saved = visit(starter, cid, initial)
    assert saved["events"] == accepted["events"] and not saved["canControl"]
    assert (
        saved["decision"] == owned["decision"] and saved["history"] == owned["history"]
    )
    expect(case).to_contain_text(DECISION)
    expect(button(case, "Recheck outcome")).to_be_visible()
    inbox(starter, cid)
    return saved


def finish(pages, cid, saved, out):
    starter, peer = pages["finance"], pages["colleague"]
    # The correction already exists at source. Merely opening the case must
    # preserve the old reading and must not schedule or perform another read.
    inbox(starter, cid)
    assert visit(starter, cid, saved) == saved
    case = starter.get_by_test_id("retail-case")
    expect(case).to_contain_text(DECISION)
    expect(case).not_to_contain_text("$90.00")
    starter.screenshot(path=out / "restart.png")

    corrected = act(starter, cid, "Recheck outcome")
    assert corrected["pending"] and corrected["history"][:-1] == saved["history"]
    change = corrected["history"][-1]
    assert change["kind"] == "Correction"
    assert change["current"]["values"] == dict(
        net_sales=9000,
        gross_sales=12000,
        posted_refunds=3000,
        completed_orders=2,
    )
    expect(case).to_contain_text("Corrected net sales · $90.00")
    expect(case).to_contain_text("$30.00 posted refunds")
    expect(case).to_contain_text("SQL receipt " + change["current"]["receipt"])
    case.screenshot(path=out / "correction.png")
    key, _ = inbox(starter, cid, corrected)
    assert key == f"outcome_review:{saved['decision']}_{change['revision']}"
    assert visit(starter, cid, saved) == corrected
    repeated = act(starter, cid, "Recheck outcome")
    assert repeated["pending"] and repeated["history"][:-1] == corrected["history"]
    check = repeated["history"][-1]
    assert check["kind"] == "Outcome checked"
    assert check["current"]["values"] == change["current"]["values"]
    expect(case).to_contain_text("Unchanged net sales · $90.00")
    head = saved["events"][0]
    receipts = [
        r["receipt"]
        for r in (head["prior"], head["current"], change["current"], check["current"])
    ]
    assert all(receipts) and len(set(receipts)) == 4

    for role in ("colleague", "regional", "unauthorized", "owner"):
        print("Checking private access", role, flush=True)
        page = pages[role]
        inbox(page, cid)
        if role == "colleague":
            shared = visit(peer, cid, saved)
            assert shared["canControl"] and shared["events"] == saved["events"]
            private_to_starter(peer, shared, saved["decision"])
        else:
            visit(page, cid, saved, denied=True)
        page.screenshot(path=out / (role + ".png"))

    same_key, link = inbox(starter, cid, repeated)
    assert same_key == key
    starter.screenshot(path=out / "inbox.png")
    # Keep the old notification open while the administrator removes access.
    # The link must not resolve or mark the correction reviewed until restored.
    from verify_governance_ui import member

    revoke(pages["owner"], cid)
    visit(starter, cid, saved, link=link, denied=True)
    inbox(starter, cid)
    starter.screenshot(path=out / "pending-revoked.png")
    shared = visit(peer, cid, saved)
    private_to_starter(peer, shared, saved["decision"])
    member(pages["owner"], "finance@example.invalid", True)
    restored_key, link = inbox(starter, cid, repeated)
    assert restored_key == key
    assert visit(starter, cid, saved, link=link) == repeated
    print(
        "Pending correction withheld on revocation, same unread link after regrant",
        flush=True,
    )
    expect(button(case, "Mark reviewed")).to_be_disabled()
    reviewed = act(starter, cid, "Mark reviewed", "Review note", NOTE)
    assert not reviewed["pending"] and reviewed["history"][:-1] == repeated["history"]
    assert reviewed["history"][-1]["text"] == NOTE
    assert (
        reviewed["events"] == saved["events"]
        and reviewed["decision"] == saved["decision"]
    )
    expect(case).to_contain_text(NOTE)
    expect(button(case, "Mark reviewed")).to_have_count(0)
    inbox(starter, cid)
    metric(starter, cid, BEFORE, 15000)
    metric(starter, cid, DAY, 9000, cancelled=1, refunded=3000)
    assert visit(starter, cid, saved) == reviewed
    expect(case).to_contain_text("Corrected net sales · $90.00")
    expect(case).to_contain_text(NOTE)
    case.screenshot(path=out / "reviewed.png")

    # Try the still-open control first, then the old deep link and the Inbox.
    revoke(pages["owner"], cid)
    act(starter, cid, "Recheck outcome", denied=True)
    visit(starter, cid, saved, denied=True)
    starter.screenshot(path=out / "revoked.png")
    inbox(starter, cid)
    shared = visit(peer, cid, saved)
    assert shared["version"] == reviewed["version"] and shared["canControl"]
    private_to_starter(peer, shared, saved["decision"])
    return dict(
        case=reviewed["case"],
        incident=reviewed["incident"],
        decision=reviewed["decision"],
        revision=reviewed["version"],
        receipts=receipts,
        review_key=key,
        readings=[
            r["values"]
            for r in (
                head["prior"],
                head["current"],
                change["current"],
                check["current"],
            )
        ],
    )


def installation(browser, root, out, renamed):
    out.mkdir(mode=0o700)
    cid, mapping = seed(root, renamed)
    key = secrets.token_urlsafe(32)
    pages = {}
    with local_signing_keys(root) as (issuer, credential):
        try:
            with service(root, PORT, issuer=issuer, scim_token=key):
                for role in MEMBERS:
                    who = role + "@example.invalid"
                    httpx.post(
                        f"http://127.0.0.1:{PORT}/scim/v2/Users",
                        trust_env=False,
                        headers={"Authorization": "Bearer " + key},
                        json={"userName": who, "active": True},
                    ).raise_for_status()
                    # Issue the local token after the provisioning timestamp.
                    time.sleep(1.1)
                    pages[role] = sign_in(
                        browser,
                        ORIGIN,
                        API,
                        credential,
                        who,
                        [ORIGIN + "/", API + "/"],
                    )
                saved = start(pages, cid, mapping, out)
            print("Restarting", out.name, saved["case"], flush=True)
            with service(root, PORT, issuer=issuer, scim_token=key, disable_pool=True):
                post_credit(root, mapping)
                result = finish(pages, cid, saved, out)
        finally:
            for page in pages.values():
                page.context.close()
    result.update(connection=cid, mapping=mapping)
    (out / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        out.name,
        "passed: $150.00 → $120.00 → $90.00, one private review, access revoked",
        flush=True,
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    source = Path(__file__).resolve().parents[1]
    if (
        not __debug__
        or out.exists()
        or args.output.is_symlink()
        or os.environ.get("PRAMANYX_DISABLE_SCHEDULERS") != "1"
        or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1"
        or Path.cwd() != source
        or (source / "pramanyx").is_symlink()
        or not all(
            p.is_relative_to(SCRATCH) for p in (source, Path.home().resolve(), out)
        )
    ):
        parser.error(
            "Use an isolated checkout, HOME and fresh output under /private/tmp with assertions enabled and schedulers and dotenv disabled."
        )
    out.mkdir(mode=0o700)
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        try:
            for name in ("original", "renamed"):
                with tempfile.TemporaryDirectory(
                    dir=SCRATCH, prefix="retail-case-"
                ) as tmp:
                    print("Starting", name, flush=True)
                    results.append(
                        installation(browser, Path(tmp), out / name, name == "renamed")
                    )
        finally:
            browser.close()
    first, second = results
    assert (
        first["case"] != second["case"] and first["connection"] != second["connection"]
    )
    assert first["readings"] == second["readings"]
    print("Both signed Chrome journeys passed", out, flush=True)


if __name__ == "__main__":
    main()

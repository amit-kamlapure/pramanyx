"""#48 signed Decisions check, from a clean /private/tmp source copy only.

Parent: use an isolated home and loopback-only Chrome environment. Start the private
web build on localhost:3048 with NEXT_PUBLIC_API_URL=http://127.0.0.1:18448.
Run .venv/bin/python -B scripts/verify_outcome_review.py /private/tmp/NEW-OUTPUT
or pass --web-port 3001 --api-port 18381 for the private reader-scope build.
The harness starts and restarts the disposable API and supplies ephemeral sign-ins.
--fixture-only runs just the offline synthetic measurements without Chrome or HTTP.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import date
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

OWNER = "reviewer48@example.invalid"
PEER = "peer48@example.invalid"
QUESTION = "Keep the April offer?"
REASON = "Refund reconciled. Keep the offer under observation."
TMP = Path("/private/tmp")


def environment():
    root = Path.cwd().resolve()
    if (not root.is_relative_to(TMP) or not root.name.startswith("reader-scope-")
            or Path.home().resolve() != root or Path(__file__).resolve().parent != root
            or Path(os.environ["PRAMANYX_STATE_DIR"]).resolve() != root / "data"
            or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1"
            or os.environ.get("PRAMANYX_REQUIRE_IDENTITY") != "1" or not __debug__):
        raise RuntimeError("Use only the private reader-scope installation.")
    # Both synthetic readers have the same editor defaults. No owner bootstrap
    # or role assignments. The review owner differs only by the recorded identity.
    os.environ.update(PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
                      PRAMANYX_RBAC_AUTO_BOOTSTRAP="0", PRAMANYX_RBAC_DEFAULT_ROLE="analyst",
                      PRAMANYX_POOL_DISABLED="1", PRAMANYX_AUTOSEED="0", PRAMANYX_LLM_MODEL_FETCH="0",
                      PRAMANYX_FALLBACK_BACKENDS="none", PRAMANYX_METRICS_PATH=str(root / "data/metrics48.json"),
                      PRAMANYX_FIXTURE_DB=str(root / "data/returns.duckdb"), TMPDIR=str(root))
    issuer = urlsplit(os.environ.get("PRAMANYX_OIDC_ISSUER", ""))
    if issuer.netloc and (issuer.scheme != "https" or issuer.hostname != "127.0.0.1" or not issuer.port):
        raise RuntimeError("Only the temporary issuer is permitted.")

    def local(event, args):
        if event == "socket.getaddrinfo" and args[0] not in (None, "localhost", "127.0.0.1", "::1"):
            raise PermissionError("External DNS disabled")
        if event == "socket.connect" and (not issuer.port or args[1] != ("127.0.0.1", issuer.port)):
            raise PermissionError("Delivery and external connections disabled")

    sys.addaudithook(local)


def fixture(action):
    """Only seed offline. Online checks must share the serving process and WAL."""
    if not os.getenv("PRAMANYX_OIDC_ISSUER"):
        environment()
    import duckdb
    from verify_roadmap_48 import END, METRIC, START, warehouse

    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.evals.schedule_access import acting
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.knowledge.period_brief import connection_runner
    from pramanyx.metastore import store
    from pramanyx.record import (
        byproducts,
        claims,
        decisions,
        outcome_review,
        reviews,
        subscriptions,
    )
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    from pramanyx.workspace.store import ensure_default_workspace

    register_agent_plugins()
    who = "user:" + OWNER
    runner = partial(connection_runner, cached=False)
    with acting(("default", "default", who, "")):
        ledger = Ledger.default()
        assert not subscriptions.list_subscriptions(active_only=True)
        if action in ("seed", "seed_ui"):
            assert not Path(os.environ["PRAMANYX_FIXTURE_DB"]).exists()
            assert warehouse("book") == 120
            ensure_default_workspace()
            save_metric(MetricDefinition(name=METRIC, label="Net receipts", connection="fixture", status="approved",
                                         sql="SUM(amount)", tables=["movements"], time_column="movements.posted",
                                         time_kind="flow", unit="USD"))
            did = byproducts.declare_decision(
                question=QUESTION, owner=who, decided_by=who, chosen="Keep", options=["Keep", "Stop"],
                decided_at=START, review_on=END, connection_id="fixture",
                expectation={"metric": METRIC, "low": 110, "high": 130, "unit": "USD", "settles_on": END})
            approved, changed = decisions.approve_decision(did, by=who, where="synthetic fixture")
            assert changed
            first = reviews.review_decision(approved, runner=runner, today=date(2026, 5, 10))
            assert decisions.outcome_by_id(first).actual == 120
            assert warehouse("refund") == 85
        elif action == "adjust":
            prior, = decisions.list_decisions(conn_id="fixture")
            assert not prior.reopened_by and prior.extra["reopened"][-1]["settled_why"] == REASON
            with duckdb.connect(os.environ["PRAMANYX_FIXTURE_DB"]) as db:
                db.execute("INSERT INTO movements VALUES ('2026-04-30', 5)")
            assert warehouse("check") == 90
        elif action in ("revoke", "restore"):
            change = store.revoke_grant if action == "revoke" else store.add_grant
            assert change(who, "workspace:default", "catalog_read", org_id="default")
        elif action != "inspect":
            raise ValueError(action)

        if action == "seed":
            before, = decisions.list_decisions(conn_id="fixture")
            reading, why = byproducts.reading_claim("fixture", METRIC, START, END, runner=runner)
            assert reading, why
            outcome_review.apply_reading(before.id, reading)
        current, = decisions.list_decisions(conn_id="fixture")
        assert current.owner == who and current.question == QUESTION
        series = list(reversed(outcome_review.versions(current.id)))
        values = [o.actual for o in series]
        assert values in ([120], [120, 85], [120, 85, 90]) and all(o.baseline == 100 for o in series)
        assert all(o.verdict == "cannot_tell" and o.effect.value is None for o in series[1:])
        receipts = [None]
        openings = []
        for outcome in series[1:]:
            reading = claims.get(outcome.extra["reading"])
            receipt, = [w.ref for w in reading.warrants if w.kind == "run"]
            receipts.append(receipt)
            opened = ledger.artifact_versions("outcome_review:" + outcome.id)
            assert len(opened) <= 1
            if opened:
                assert opened[0]["payload"]["reviewer"] == who
                assert opened[0]["payload"]["outcome"] == outcome.id
            openings.append(len(opened))
        assert not ledger.events(kind="ledger.delivered")
        return {"id": current.id, "values": values, "outcomes": [o.id for o in series], "receipts": receipts, "opened": openings}


if __name__ == "fixture_app" and os.environ.get("PRAMANYX_OIDC_ISSUER"):
    environment()
    from threading import Thread

    from pramanyx.api import app as app  # noqa: PLC0414 - ASGI entry point

    # Only available in the temporary test copy. No HTTP control endpoint.
    def control_fixture():
        command = Path("request48")
        while True:
            time.sleep(0.04)
            if not command.exists():
                continue
            action = command.read_text()
            command.unlink()
            try:
                assert action in ("inspect", "adjust", "revoke", "restore")
                result = fixture(action)
            except Exception as exc:  # noqa: BLE001 - report fixture errors to the test process
                result = {"error": repr(exc)}
            Path("result48.tmp").write_text(json.dumps(result))
            Path("result48.tmp").replace("result48")

    Thread(target=control_fixture, daemon=True).start()


def live(root, action):
    request = root / "request48"
    response = root / "result48"
    assert not request.exists() and not response.exists()
    (root / "request48.tmp").write_text(action)
    (root / "request48.tmp").replace(request)
    deadline = time.monotonic() + 30
    while not response.exists():
        if time.monotonic() > deadline:
            raise TimeoutError(action)
        time.sleep(0.04)
    result = json.loads(response.read_text())
    response.unlink()
    assert "error" not in result, result
    return result


def worker(root, action):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "TMPDIR": str(root), "PRAMANYX_SKIP_DOTENV": "1",
               "PRAMANYX_STATE_DIR": str(root / "data"), "PRAMANYX_REQUIRE_IDENTITY": "1",
               "PRAMANYX_DEPLOYMENT_ORG": "default", "PRAMANYX_SCIM_REQUIRED": "1"}
    code = "import fixture_app,json,sys; print(json.dumps(fixture_app.fixture(sys.argv[1])))"
    result = subprocess.check_output([sys.executable, "-B", "-c", code, action], cwd=root, env=env, text=True)
    return json.loads(result.strip().splitlines()[-1])


def check_response(reply, status, state=None):
    assert reply.status == status, (reply.request.method, reply.url, reply.status)
    assert "no-store" in reply.headers.get("cache-control", "")
    if status == 404:
        # Chrome can discard an unconsumed fetch body on denial. Verify the
        # status and absence of the comparison in the DOM. Route tests cover
        # the denial payload without repeating a potentially mutating action.
        return None
    body = reply.json()
    assert body["review"] == state
    assert "SELECT " not in reply.text() and "measurement_scope" not in reply.text()
    return body


def verify(output, web_port, api_port):
    import verify_incremental_ui as ui
    import verify_reader_scope as lab
    from playwright.sync_api import expect

    lab.PORT = api_port
    lab.ORIGIN = ui.ORIGIN = f"http://localhost:{web_port}"
    root = None

    def control(directory, *_):
        nonlocal root
        root = directory.resolve()

    def response(page, info, suffix="", method="GET"):
        path = f"/record/decisions/{info['id']}/outcome" + suffix
        return page.expect_response(lambda r: r.request.method == method and urlsplit(r.url).port == api_port
                                    and r.url.endswith(path), timeout=35000)

    def inbox(page, info, *, pending=False, capture=None):
        with page.expect_response(lambda r: urlsplit(r.url).port == api_port and
                                  urlsplit(r.url).path == "/needs-you", timeout=45000) as reply:
            page.goto(f"{lab.ORIGIN}/?tab=inbox&lane=for_you&workspace_id=default&conn=fixture",
                      wait_until="commit", timeout=55000)
        assert reply.value.status == 200, reply.value.status
        assert "no-store" in reply.value.headers.get("cache-control", "")
        view = reply.value.json()
        rows = [r for lane in view["lanes"] for r in lane.get("rows", [])]
        assert all(r["source"] != "decision_reopened" for r in rows)
        items = [r for r in rows if r["source"] == "outcome_review"]
        link = page.get_by_role("link", name="A decision outcome changed", exact=False)
        if not pending:
            assert not items
            expect(link).to_have_count(0)
            return
        assert len(items) == 1, (len(items), view["said"])
        item, = items
        assert item["lane"] == "for_you" and item["key"] == "outcome_review:" + info["outcomes"][-1]
        assert item["resolve"]["id"] == info["id"] and not item["read"]
        assert item["title"] == "A decision outcome changed" and not item["line"]
        assert QUESTION not in str(item) and "actual" not in item and "versions" not in item
        expect(link).to_be_visible()
        if capture:
            page.screenshot(path=capture)
            with response(page, info, "?status_only=true") as badge:
                link.click()
            assert check_response(badge.value, 200, "pending") == {"review": "pending"}
            expect(page.get_by_text("New outcome review for you", exact=True)).to_be_visible()
        print("PASS one private Inbox link for current outcome", flush=True)

    def visit(page, info, state):
        url = f"{lab.ORIGIN}/?tab=record&layer=decisions&workspace_id=default&conn=fixture&id={info['id']}"
        status = 200 if state else 404
        with response(page, info, "?status_only=true") as badge:
            page.goto(url, wait_until="commit", timeout=55000)
        summary = check_response(badge.value, status, state)
        if state:
            assert summary == {"review": state}
        notice = page.get_by_text("New outcome review for you", exact=True)
        if state == "pending":
            expect(notice).to_be_visible()
        else:
            expect(notice).to_have_count(0)
        with response(page, info) as comparison:
            page.get_by_role("button", name="Review evidence", exact=True).click()
        data = check_response(comparison.value, status, state)
        dialog = page.get_by_role("dialog", name="Review evidence")
        expect(dialog).to_contain_text(QUESTION)
        pane = dialog.get_by_role("region", name="Outcome comparison")
        if not state:
            expect(dialog).to_contain_text("Outcome comparison unavailable")
            expect(pane).to_have_count(0)
            return dialog
        assert [v["id"] for v in data["versions"]] == info["outcomes"]
        assert [v["receipt"] for v in data["versions"]] == info["receipts"]
        expect(dialog).to_contain_text("110 to 130 USD")
        for text in ("2026-04-01 → 2026-04-30", "Original baseline · 100 USD", OWNER,
                     "Review due 2026-05-01", "does not establish what caused it"):
            expect(pane).to_contain_text(text)
        rows = pane.get_by_role("listitem")
        expect(rows).to_have_count(len(info["values"]))
        for i, actual in enumerate(info["values"]):
            row = rows.nth(i)
            expect(row).to_contain_text(f"v{i + 1} · Measured {data['versions'][i]['measured_on']}")
            expect(row).to_contain_text(f"{actual:g} USD · {'below' if i else 'inside'} target")
            if i:
                expect(row.get_by_role("link")).to_have_attribute("href", "/receipt/" + info["receipts"][i])
            else:
                expect(row).to_contain_text("No separate measurement receipt")
        expect(pane.get_by_role("button", name="Open outcome review")).to_have_count(int(state == "pending"))
        if state == "opened":
            expect(pane).to_contain_text("Review opened.")
        return dialog

    def acknowledge(page, info, *, revoked=False):
        with response(page, info, "/open", "POST") as opening:
            page.get_by_role("button", name="Open outcome review", exact=True).click()
        check_response(opening.value, 404 if revoked else 200, "opened")
        dialog = page.get_by_role("dialog", name="Review evidence")
        expect(dialog).to_contain_text("Outcome comparison unavailable" if revoked else "Review opened.")
        if revoked:
            expect(dialog.get_by_role("region", name="Outcome comparison")).to_have_count(0)

    def recheck(page, info, out, *, changed):
        url = f"{lab.ORIGIN}/?tab=record&layer=decisions&workspace_id=default&conn=fixture&id={info['id']}"
        page.goto(url, wait_until="commit", timeout=55000)
        with response(page, info) as prior:
            page.get_by_role("button", name="Review evidence", exact=True).click()
        assert check_response(prior.value, 200, "history")["can_recheck"]
        dialog = page.get_by_role("dialog", name="Review evidence")
        button = dialog.get_by_role("button", name="Recheck outcome", exact=True)
        expect(button).to_be_visible()
        dialog.screenshot(path=out / ("before-change.png" if changed else "before-confirmation.png"))
        with response(page, info, "/recheck", "POST") as result:
            button.click()
        assert result.value.status == 200, (result.value.status, result.value.text())
        assert "no-store" in result.value.headers["cache-control"]
        latest = live(root, "inspect")
        assert result.value.json() == {"changed": changed, "decision_id": latest["id"]}
        if changed:
            assert latest["outcomes"][:-1] == info["outcomes"]
            link = dialog.get_by_role("link", name="Review the updated decision")
            with response(page, latest, "?status_only=true") as badge:
                link.click()
            assert check_response(badge.value, 200, "pending") == {"review": "pending"}
            expect(page.get_by_text("New outcome review for you", exact=True)).to_be_visible()
        else:
            assert latest == info
            expect(dialog).to_contain_text("The source confirms the recorded total.")
        print("PASS owner recheck", info["values"], "to", latest["values"], flush=True)
        return latest

    def check(page, _, actor, __, out):
        info = live(root, "inspect")
        if actor == "peer48":
            inbox(page, info)
            visit(page, info, None).screenshot(path=out / "peer-denied.png")
            return
        if out.name == "initial":
            assert info["values"] == [120]
            inbox(page, info)
            info = recheck(page, info, out, changed=True)
            assert info["opened"] == [0] and info["values"] == [120, 85]
            inbox(page, info, pending=True)
            inbox(page, info, pending=True, capture=out / "inbox.png")
            visit(page, info, "pending").screenshot(path=out / "comparison.png")
            other = page.context.new_page()
            try:
                visit(other, info, "pending")
                assert live(root, "inspect")["opened"] == [0]
                acknowledge(page, info)
                acknowledge(other, info)
            finally:
                other.close()
            assert live(root, "inspect")["opened"] == [1]
            inbox(page, info)
            visit(page, info, "opened").screenshot(path=out / "opened.png")
            return

        assert info["opened"] == [1] and info["values"] == [120, 85]
        inbox(page, info)
        visit(page, info, "opened").screenshot(path=out / "retained.png")
        page.keyboard.press("Escape")
        page.get_by_label("Why it still stands", exact=True).fill(REASON)
        with page.expect_response(lambda r: r.request.method == "POST" and
                                  r.url.endswith(f"/record/decisions/{info['id']}/stands")) as settled:
            page.get_by_role("button", name="It still stands", exact=True).click()
        assert settled.value.status == 201 and not settled.value.json()["reopened_by"]
        expect(page.get_by_text(REASON, exact=False).first).to_be_visible()
        settled_info = live(root, "inspect")
        recheck(page, settled_info, out, changed=False)
        assert live(root, "adjust") == settled_info
        revised = recheck(page, settled_info, out, changed=True)
        assert revised["outcomes"][:-1] == info["outcomes"] and revised["opened"] == [1, 0]
        inbox(page, revised, pending=True, capture=out / "inbox.png")
        visit(page, revised, "pending").screenshot(path=out / "second-correction.png")
        live(root, "revoke")
        try:
            acknowledge(page, revised, revoked=True)
            # The account now has no workspace. The shell must deny entry
            # before it would even ask for a private Inbox projection.
            page.goto(f"{lab.ORIGIN}/?tab=inbox&workspace_id=default", wait_until="commit", timeout=55000)
            expect(page.get_by_text("Workspace access needed", exact=True)).to_be_visible(timeout=25000)
            expect(page.get_by_text("A decision outcome changed", exact=True)).to_have_count(0)
            page.screenshot(path=out / "workspace-denied.png")
            assert live(root, "inspect")["opened"] == [1, 0]
        finally:
            live(root, "restore")
        visit(page, revised, "pending")
        acknowledge(page, revised)
        assert live(root, "inspect")["opened"] == [1, 1]
        inbox(page, revised)
        visit(page, revised, "opened").screenshot(path=out / "two-openings.png")
        print("One private opening per correction. No ledger delivery events.", flush=True)

    lab.verify_signed(output, "scripts/verify_roadmap_48.py", "import fixture_app; fixture_app.fixture('seed_ui'); print('fixture')",
                      {"reviewer48": None, "peer48": None}, check, fixture_app=__file__, fixture_control=control)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--web-port", type=int, default=3048)
    parser.add_argument("--api-port", type=int, default=18448)
    parser.add_argument("--fixture-only", action="store_true")
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1]
    if (not __debug__ or Path.cwd() != source or not source.is_relative_to(TMP)
            or not Path.home().resolve().is_relative_to(TMP) or (source / "pramanyx").is_symlink()):
        parser.error("Run from a private /private/tmp copy with an isolated HOME and assertions enabled.")
    tempfile.tempdir = str(TMP)
    if args.fixture_only:
        import shutil
        with tempfile.TemporaryDirectory(prefix="reader-scope-") as temp:
            root = Path(temp)
            (root / "data").mkdir()
            shutil.copytree("pramanyx", root / "pramanyx", ignore=shutil.ignore_patterns(".*", "__pycache__", "*.db*", "*.duckdb*"))
            shutil.copyfile(__file__, root / "fixture_app.py")
            shutil.copy("scripts/verify_roadmap_48.py", root)
            seeded = worker(root, "seed")
            assert seeded["values"] == [120, 85] and seeded["opened"] == [0]
            assert worker(root, "inspect") == seeded
            print("Offline fixture only. 120 → 85, pending across process restart.")
        return
    ports = {args.web_port, args.api_port}
    reader_scope_pair = (args.web_port, args.api_port) == (3001, 18381)
    if ports & {3001, 18381} and not reader_scope_pair:
        parser.error("Use --web-port 3001 and --api-port 18381 together for the private reader-scope build.")
    if len(ports) != 2 or ports & {3000, 8000} or not all(1024 < port < 65536 for port in ports):
        parser.error("Choose two distinct private ports.")
    if not args.output or not args.output.resolve().is_relative_to(TMP) or args.output.exists():
        parser.error("Choose a new private output directory under /private/tmp.")
    verify(args.output.resolve(), args.web_port, args.api_port)


if __name__ == "__main__":
    main()

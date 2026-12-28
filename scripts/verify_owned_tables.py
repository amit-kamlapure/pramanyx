"""C3 signed Chrome rehearsal for personal, local Iceberg and Delta test tables.

    python scripts/verify_owned_tables.py <output> <fresh-root> <lake-python-path>

Use a disposable checkout and HOME under /private/tmp with the isolated UI on
localhost:3001, PRAMANYX_SKIP_DOTENV=1 and PRAMANYX_DISABLE_SCHEDULERS=1.
Both directories must be new. Keep the root in place for independent Trino reads.
"""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

from verify_catalog_paths import ANALYST, OWNER, SEED, read, response_for, sign_in
from verify_incremental_ui import ORIGIN, local_signing_keys, service
from verify_reader_scope import PORT
from verify_schema_impact import button

API = f"http://localhost:{PORT}"
SCRATCH = Path("/private/tmp")
FORMATS = ("iceberg", "delta")
LABEL = "C3 DuckDB"
ORIGINAL = [{"id": 1, "amount": 10}, {"id": 2, "amount": 20}]
EXTRA = [{"id": 3, "amount": 25}]
APPENDED = ORIGINAL + EXTRA
CORRECTED = APPENDED[1:]


def seed(root, python):
    # C2 provisions both users and gives the analyst catalog read access.
    # Its DuckDB contains a different orders table, which must stay untouched.
    shutil.copytree(
        "pramanyx",
        root / "pramanyx",
        ignore=shutil.ignore_patterns("__pycache__", ".env*", "*.db*", "*.sqlite*", "*.duckdb*"),
    )
    (root / "data").mkdir()
    (root / "owned_app.py").write_text(
        "import os\n"
        f"os.environ['PRAMANYX_LAKE_PYTHON'] = {str(python)!r}\n"
        "from pramanyx.api import app\n"
    )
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
    output = subprocess.check_output(
        [sys.executable, "-c", "import sys\n" + SEED, OWNER, ANALYST, LABEL],
        cwd=root, env=env, text=True,
    )
    return output.strip().splitlines()[-1]


def visit(page, cid):
    page.goto(f"{ORIGIN}/pipelines?view=tables&workspace_id=default&conn={cid}")
    expect(page.get_by_role("combobox", name="Connection", exact=True)).to_contain_text(LABEL)


def endpoint(cid, fmt):
    return f"{API}/pipelines/{cid}/owned/{fmt}/orders"


def click(page, url, label, method="GET"):
    with response_for(page, url, method) as event:
        button(page, label).click()
    reply = event.value
    assert reply.ok, (label, reply.status, reply.text()[:500])
    return reply


def visible_rows(page, rows):
    total = sum(row["amount"] for row in rows)
    expect(page.get_by_text(f"Total {total}", exact=True)).to_be_visible()
    table = page.get_by_role("table", name="Table rows", exact=True)
    expect(table).to_be_visible()
    expect(table.get_by_role("cell")).to_have_text(
        [str(value) for row in rows for value in (row["id"], row["amount"])]
    )


def visible_history(page, history):
    table = page.get_by_role("table", name="Operation history", exact=True)
    expect(table).to_be_visible()
    entries = table.locator("tbody tr")
    expect(entries).to_have_count(len(history))
    for index, item in enumerate(history):
        row = entries.nth(index)
        version = item["version"]
        label = "Current · " if index == len(history) - 1 else "Read version "
        cells = row.get_by_role("cell")
        expect(cells.nth(0)).to_have_text(label + version)
        expect(cells.nth(1)).to_have_text(item["action"])
        expect(cells.nth(2)).to_have_text(str(item["total"]))
        expect(cells.nth(3)).to_have_text(item["actor"])
        expect(cells.nth(4)).not_to_be_empty()
        expect(cells.nth(5)).to_have_text(item["operation"])
        expect(cells.nth(5)).to_be_visible()


def check_view(view, fmt, rows):
    assert view["format"] == fmt and view["table"] == "orders", view
    assert view["state"] == ("ready" if rows else "empty"), view["reason"]
    assert not view.get("pending") and view["rows"] == rows, view
    if rows:
        assert view["identity"] and isinstance(view["version"], str) and view["version"]
    else:
        assert view["version"] == "" and view["history"] == []


def unchanged(view, saved):
    check_view(view, saved["format"], saved["rows"])
    for key in ("version", "identity", "history"):
        assert view[key] == saved[key], (key, view, saved)


def open_table(page, cid, fmt, saved=None):
    visit(page, cid)
    select = page.get_by_role("combobox", name="Format", exact=True)
    if fmt == "delta":
        select.click()
        page.get_by_role("option", name="Delta", exact=True).click()
    expect(select).to_contain_text(fmt.title())
    page.get_by_label("Table name", exact=True).fill("orders")
    view = click(page, endpoint(cid, fmt), "Open table").json()
    if saved is None:
        check_view(view, fmt, [])
        expect(button(page, "Create table")).to_be_visible()
    else:
        unchanged(view, saved)
        visible_rows(page, saved["rows"])
        visible_history(page, saved["history"])
    return view


def write(page, url, before, label, action, rows, *, restore="", retry=None):
    response = click(page, url, label, "POST")
    command = response.request.post_data_json
    operation = command["operation"]
    assert str(UUID(operation)) == operation
    assert command == dict(
        operation=operation, action=action, expected=before["version"],
        rows={"create": ORIGINAL, "append": EXTRA}.get(action, []),
        remove=[1] if action == "correct" else [], restore=restore,
    ), command
    if retry is not None:
        assert command == retry, (command, retry)
    view = response.json()
    if view.get("pending"):
        assert view["pending"] == operation and view["version"] == before["version"]
        assert view["history"] == before["history"]
        expect(page.get_by_text(f"Pending operation ID {operation}", exact=True)).to_be_visible()
        recovered = click(page, url, "Recover operation", "POST")
        assert recovered.request.post_data_json == dict(
            operation=operation, action="recover", expected=before["version"],
            rows=[], remove=[], restore="",
        )
        view = recovered.json()
    check_view(view, before["format"], rows)
    if before["identity"]:
        assert view["identity"] == before["identity"]
    history = view["history"]
    assert history[:-1] == before["history"]
    assert len({item["operation"] for item in history}) == len(history)
    assert len({item["version"] for item in history}) == len(history)
    last = history[-1]
    assert last["operation"] == operation and last["action"] == action, last
    assert last["actor"] == OWNER and last["at"] and last["version"] == view["version"], last
    assert last["total"] == sum(row["amount"] for row in rows), last
    expect(page.get_by_text(f"Operation ID {operation}", exact=True)).to_be_visible()
    visible_rows(page, rows)
    visible_history(page, history)
    print(view["format"], action, view["version"], operation, last["total"], flush=True)
    return view


def interrupt_append(page, url, out):
    # Interrupt only the outgoing browser submission. The UI must retain the
    # exact proposal and operation ID. No fake responses or writer fault hooks.
    def interrupt(route):
        if route.request.method == "POST":
            route.abort("connectionreset")
        else:
            route.fallback()

    page.route(url, interrupt)
    try:
        with page.expect_request(lambda r: r.method == "POST" and r.url == url) as event:
            button(page, "Append rows").click()
        pending = event.value.post_data_json
        expect(button(page, "Retry operation")).to_be_enabled()
        expect(page.get_by_text(f"Operation ID {pending['operation']}", exact=True)).to_be_visible()
        page.screenshot(path=out / "interrupted.png")
        return pending
    finally:
        page.unroute(url, interrupt)


def probe(page, url, status, body=None):
    # Keep even deliberately invalid requests inside the signed Chrome session.
    actual, data = page.evaluate(
        """async ([url, body]) => {
            const options = {cache: "no-store", headers: {"X-Pramanyx-Workspace": "default"}};
            if (body) {
                options.method = "POST";
                options.headers["Content-Type"] = "application/json";
                options.body = JSON.stringify(body);
            }
            const response = await fetch(url, options);
            return [response.status, await response.json()];
        }""", [url, body],
    )
    allowed = status if isinstance(status, tuple) else (status,)
    assert actual in allowed, (url, body, actual, data)
    if actual != 200:
        assert not {"rows", "history", "identity", "pending"} & data.keys(), data
    return data


def refusals(owner, analyst, url, saved, append):
    version = saved["version"]
    original = saved["history"][0]["version"]
    proposal = dict(append, expected=version, rows=[{"id": 4, "amount": 5}])
    checks = {}

    def reject(name, status, **fields):
        body = {**proposal, "operation": str(uuid4()), **fields}
        probe(owner, url, status, body)
        checks[name] = status

    reject("duplicate key", 409, rows=EXTRA)
    reject("stale version", 409, expected=original)
    reject("schema mismatch", 422, rows=[{"id": 4, "amount": 5, "currency": "USD"}])
    reject("reused operation with different rows", 409, operation=append["operation"])
    reject("overlapping correction", 422, action="correct", rows=EXTRA, remove=[3])
    reject("missing key", 409, action="correct", rows=[], remove=[1])
    probe(analyst, url, 403)
    probe(analyst, url + "?version=" + original, 403)
    probe(analyst, url, 403, dict(proposal, operation=str(uuid4())))
    checks.update(analyst_read=403, analyst_history=403, analyst_write=403)
    unchanged(probe(owner, url, 200), saved)
    return checks


def start(owner, analyst, cid, fmt, out):
    out.mkdir(mode=0o700)
    url = endpoint(cid, fmt)
    empty = open_table(owner, cid, fmt)
    field = owner.get_by_label("Rows", exact=True)
    field.fill("1,10\n2,20")
    created = write(owner, url, empty, "Create table", "create", ORIGINAL)
    owner.screenshot(path=out / "created.png")
    field.fill("3,25")
    proposal = interrupt_append(owner, url, out)
    appended = write(owner, url, created, "Retry operation", "append", APPENDED, retry=proposal)
    # Re-submit the committed UUID as if the acknowledgement had gone missing.
    unchanged(probe(owner, url, 200, proposal), appended)
    owner.screenshot(path=out / "appended.png")
    field.fill("")
    owner.get_by_label("Remove IDs", exact=True).fill("1")
    corrected = write(owner, url, appended, "Correct rows", "correct", CORRECTED)
    owner.screenshot(path=out / "corrected.png")
    checks = refusals(owner, analyst, url, corrected, proposal)
    return corrected, checks


def finish(owner, cid, fmt, saved, out):
    url = endpoint(cid, fmt)
    current = open_table(owner, cid, fmt, saved)
    owner.screenshot(path=out / "restarted.png")
    for index, rows, name in [(0, ORIGINAL, "original"), (2, CORRECTED, "corrected")]:
        version = saved["history"][index]["version"]
        preview = click(owner, f"{url}?version={version}", f"Read version {version}").json()
        check_view(preview, fmt, rows)
        assert preview["identity"] == saved["identity"] and preview["version"] == version
        assert preview["history"] == current["history"]
        expect(owner.get_by_text(f"Historical version {version}", exact=False)).to_be_visible()
        visible_rows(owner, rows)
        expect(button(owner, "Restore version")).to_be_enabled()
        owner.screenshot(path=out / f"preview-{name}.png")
        current = write(owner, url, current, "Restore version", "restore", rows, restore=version)
        owner.screenshot(path=out / f"restored-{name}.png")
    unchanged(probe(owner, url, 200), current)
    return current


def snapshot(root, final):
    """Check the complete native trees and every intent/receipt, including pending ones."""
    data = root / "data"
    base = data / "owned-tables"
    files = {}
    for path in sorted(base.rglob("*")):
        assert not path.is_symlink(), path
        if path.is_file():
            stat = path.stat()
            files[str(path.relative_to(base))] = (
                stat.st_ino, stat.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest()
            )
    assert any("/_delta_log/" in name for name in files)
    assert any(name.endswith(".metadata.json") for name in files)
    journal = data / "incremental_pipelines.db"
    with closing(sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True)) as db:
        steps = db.execute(
            "SELECT target, seq, operation, receipt, intent, owner FROM owned_table_steps "
            "ORDER BY target, seq"
        ).fetchall()
    expected = [
        (fmt + ":orders", seq, entry["operation"], entry["version"])
        for fmt in sorted(FORMATS)
        for seq, entry in enumerate(final[fmt]["history"], 1)
    ]
    assert len(steps) == len(expected) == 10, len(steps)
    actual = [
        (target, seq, op, json.loads(receipt)["version"])
        for target, seq, op, receipt, *_ in steps
    ]
    assert actual == expected, (actual, expected)
    return files, steps


def native_paths(base, final):
    """Match the receipts to native commits, using the published Iceberg pointer."""
    (catalog,) = base.glob("*/catalog.db")
    with closing(sqlite3.connect(catalog.as_uri() + "?mode=ro", uri=True)) as db:
        ((location,),) = db.execute(
            "SELECT metadata_location FROM iceberg_tables WHERE table_name='orders'"
        ).fetchall()
    uri = urlsplit(location)
    assert uri.scheme == "file" and not uri.netloc
    pointer = Path(unquote(uri.path)).resolve(strict=True)
    assert pointer.is_relative_to(catalog.parent) and pointer.parent.name == "metadata"
    iceberg = json.loads(pointer.read_bytes())
    assert iceberg["table-uuid"] == final["iceberg"]["identity"]
    assert str(iceberg["current-snapshot-id"]) == final["iceberg"]["version"]
    snapshots = [
        (str(s["snapshot-id"]), s["summary"]["pramanyx.operation-id"])
        for s in iceberg["snapshots"]
    ]
    (log,) = base.glob("*/orders/_delta_log")
    transactions = []
    for path in sorted(log.glob("*.json")):
        actions = [json.loads(line) for line in path.read_text().splitlines()]
        (info,) = [a["commitInfo"] for a in actions if "commitInfo" in a]
        transactions.append((str(int(path.stem)), info["pramanyxOperationId"]))
    for fmt, commits in (("iceberg", snapshots), ("delta", transactions)):
        expected = [(r["version"], r["operation"]) for r in final[fmt]["history"]]
        assert commits == expected, (fmt, commits, expected)
    return {"iceberg": pointer.parent.parent, "delta": log.parent}


def revoke(root, owner, cid, final, key, out):
    # The first 401 clears the editor and reloads sibling tabs. Send both
    # proposals through the same page's authenticated fetch and verify that
    # Chrome still presented the original cookie on each denied request.
    me = read(owner, API, "/rbac/me")
    assert me["signed_in"] and me["user_id"] == OWNER and "admin.manage_org" in me["permissions"]
    (session,) = [c["value"] for c in owner.context.cookies(API) if c["name"] == "pramanyx_session"]
    assert session
    before = snapshot(root, final)
    with httpx.Client(
        base_url=f"http://127.0.0.1:{PORT}/scim/v2/",
        headers={"Authorization": "Bearer " + key}, trust_env=False,
    ) as scim:
        found = scim.get("Users", params={"filter": f'userName eq "{OWNER}"'}).raise_for_status().json()
        (user,) = found["Resources"]
        assert found["totalResults"] == 1 and user["userName"] == OWNER and user["active"] is True
        uid = str(UUID(user["id"]))
        disabled = scim.patch(
            "Users/" + uid,
            json={"Operations": [{"op": "replace", "path": "active", "value": False}]},
        ).raise_for_status().json()
        assert disabled["id"] == uid and disabled["userName"] == OWNER and disabled["active"] is False

    denied = {}
    for fmt in FORMATS:
        url = endpoint(cid, fmt)
        body = dict(
            action="append", expected=final[fmt]["version"], operation=str(uuid4()),
            rows=[{"id": 4, "amount": 5}], remove=[], restore="",
        )
        with response_for(owner, url, "POST") as event:
            probe(owner, url, (401, 403), body)
        reply = event.value
        cookies = reply.request.header_value("cookie") or ""
        assert f"pramanyx_session={session}" in cookies.split("; "), fmt
        assert snapshot(root, final) == before, f"Storage changed after revoked {fmt} append"
        denied[fmt] = dict(status=reply.status, operation=body["operation"])
    if any(result["status"] == 401 for result in denied.values()):
        expect(owner.get_by_role("table", name="Operation history")).to_have_count(0)
        expect(owner.get_by_role("table", name="Table rows")).to_have_count(0)
        owner.screenshot(path=out / "revoked.png")
    print("Revoked owner denied for both formats. Native files and ten receipts unchanged.", flush=True)
    return denied, before


def installation(browser, root, out, python):
    cid = seed(root, python)
    # Credentials issued in the same whole second as provisioning are refused.
    earliest_login = int(time.time()) + 1
    source = root / "orders.duckdb"
    original = source.read_bytes()
    key = secrets.token_urlsafe(32)
    pages = {}
    saved, checks, final = {}, {}, {}
    with local_signing_keys(root) as (issuer, credential):
        def api():
            return service(root, PORT, issuer=issuer, scim_token=key, app="owned_app:app")

        try:
            with api():
                time.sleep(max(0, earliest_login - time.time()))
                for who, role in [(OWNER, "owner"), (ANALYST, "analyst")]:
                    page = pages[who] = sign_in(
                        browser, ORIGIN, API, credential, who, [ORIGIN + "/", API + "/"]
                    )
                    me = read(page, API, "/rbac/me")
                    assert role in me["roles"]
                    assert ("admin.manage_org" in me["permissions"]) == (who == OWNER)
                owner, analyst = pages[OWNER], pages[ANALYST]
                visit(analyst, cid)
                expect(analyst.get_by_role("alert").filter(
                    has_text="Owned tables require a signed-in admin."
                )).to_be_visible()
                expect(button(analyst, "Owned tables")).to_have_count(0)
                expect(analyst.get_by_label("Table name", exact=True)).to_have_count(0)
                analyst.screenshot(path=out / "analyst-denied.png")
                for fmt in FORMATS:
                    saved[fmt], checks[fmt] = start(owner, analyst, cid, fmt, out / fmt)
                for page in pages.values():
                    page.goto("about:blank")

            print("Restarting the disposable API", flush=True)
            with api():
                for fmt in FORMATS:
                    final[fmt] = finish(owner, cid, fmt, saved[fmt], out / fmt)
                assert final["iceberg"]["identity"] != final["delta"]["identity"]
                denied, before = revoke(root, owner, cid, final, key, out)
        finally:
            for page in pages.values():
                page.context.close()

    assert snapshot(root, final) == before, "Storage changed during API shutdown"
    assert source.read_bytes() == original and not (root / "orders.duckdb.wal").exists()
    base = root / "data" / "owned-tables"
    paths = native_paths(base, final)
    for fmt, directory in paths.items():
        final[fmt]["path"] = str(directory)
        print(fmt, directory, flush=True)
    layout_ok = all(
        len((rel := paths[kind].relative_to(base).parts)[0]) == 64
        and all(c in "0123456789abcdef" for c in rel[0])
        and rel[1:] == tail
        for kind, tail in {"iceberg": ("retail","orders"), "delta": ("orders",)}.items()
    )
    report = dict(
        chrome=browser.version, connection=cid, root=str(root), tables=final,
        refused=checks, revoked=denied, unchanged_native_files=len(before[0]),
        unchanged_journal_steps=len(before[1]), duckdb_unchanged=True, layout_ok=layout_ok,
    )
    (out / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    assert layout_ok, ("Expected a private root per format and the Iceberg retail namespace", paths)
    print("Both tables retained at 45 for Trino", root, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("lake_python", type=Path)
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1]
    out, root = args.output.resolve(), args.root.resolve()
    # Preserve the venv executable path even when it links to the base interpreter.
    python = args.lake_python.absolute()
    if (
        not __debug__
        or os.environ.get("PRAMANYX_DISABLE_SCHEDULERS") != "1"
        or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1"
        or Path.cwd() != source
        or (source / "pramanyx").is_symlink()
        or not all(p.is_relative_to(SCRATCH) for p in (source, Path.home().resolve(), out, root))
        or out == root or out.exists() or root.exists()
        or args.output.is_symlink() or args.root.is_symlink()
        or not python.is_file() or not os.access(python, os.X_OK)
    ):
        parser.error(
            "Use an isolated checkout, HOME and two fresh directories under /private/tmp, "
            "an executable lake Python, assertions enabled and schedulers and dotenv disabled."
        )
    root.mkdir(mode=0o700)
    out.mkdir(mode=0o700)
    print("Retaining disposable root", root, flush=True)
    expect.set_options(timeout=30000)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel="chrome", headless=True,
            args=["--disable-background-networking", "--no-proxy-server",
                  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"],
        )
        try:
            installation(browser, root, out, python)
        finally:
            browser.close()


if __name__ == "__main__":
    main()

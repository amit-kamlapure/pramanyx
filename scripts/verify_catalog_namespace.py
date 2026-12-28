"""Private #17/18 HTTP verification. Run from an isolated copy with scratch HOME and state.

Each API process uses a pre-bound ephemeral loopback socket and the same disposable
stores. The separate stdlib consumer discovers the catalog before any native reads.
Only the initial fixture process imports product stores. No web server required.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet

from verify_incremental_ui import local_signing_keys

ROOT = Path(__file__).resolve().parents[1]
PEOPLE = {role: role + "@namespace.invalid" for role in ("owner", "analyst", "viewer")}
BEFORE, AFTER = "Local sales", "Retail ledger"
SQL = "SELECT SUM(o.amount) AS revenue FROM main.orders AS o"
UC = "/api/2.1/unity-catalog/catalogs"

# Direct store access only for disposable provisioning, before the first API boot.
SEED = """
import json, sys, duckdb
from pathlib import Path
from pramanyx.db.registry import add_connection
from pramanyx.identity import provisioning
from pramanyx.metastore.models import catalog_securable
from pramanyx.metastore.store import add_grant
from pramanyx.rbac import groups, store
from pramanyx.workspace.store import ensure_default_workspace, create_workspace

people, label = json.load(sys.stdin)
ensure_default_workspace()
for role, user in people.items():
    store.assign_role("default", user, role)
    provisioning.save("default", {"email": user, "active": True})
path = Path("orders.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("CREATE TABLE orders AS SELECT * FROM (VALUES (1, 13), (2, 29)) AS t(id, amount)")
cid = add_connection(label, "duckdb", str(path))
groups.upsert_group("default", "retail", "Retail")
groups.add_member("default", "retail", "user:" + people["analyst"])
add_grant("group:retail", catalog_securable(cid), privilege="view")
# Workspace read authority is independent of the catalog's two attachment paths.
for principal in ("group:retail", "user:" + people["viewer"]):
    add_grant(principal, "workspace:default", privilege="catalog_read", source="explicit", org_id="default")
# Same live catalog, no workspace read grant for either reader.
create_workspace("Separate", workspace_id="separate", connection_ids=[cid])
"""

# Block other services, including local embedders. Fail if the guard did not load.
GUARD = """
import os, sys
from urllib.parse import urlsplit
issuer = urlsplit(os.environ["PRAMANYX_OIDC_ISSUER"])
assert issuer.hostname == "127.0.0.1" and issuer.port
def offline(event, args):
    if event == "socket.getaddrinfo" and args[0] not in ("127.0.0.1", None):
        raise PermissionError("Not loopback")
    if event == "socket.sendto" or (event == "socket.connect" and args[1] != ("127.0.0.1", issuer.port)):
        raise PermissionError("Only the isolated signing issuer is allowed")
sys.addaudithook(offline)
sys.catalog_guard = True
"""
CHECK = "import sys; assert sys.catalog_guard; "


@contextmanager
def api(root, env):
    # Reserve the actual port through startup. Never attach to an existing service.
    with closing(socket.socket()) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        assert port not in (3001, 18381)
        listener.listen()
        fd = listener.fileno()
        with (root / "api.log").open("w") as log:
            command = [sys.executable, "-c", CHECK + "import uvicorn; uvicorn.main()",
                       "pramanyx.api:app", "--fd", str(fd), "--no-access-log",
                       "--timeout-graceful-shutdown", "5"]
            proc = subprocess.Popen(command, pass_fds=(fd,), cwd=root, stdout=log, stderr=log,
                                    env=dict(env, PRAMANYX_PORT=str(port)))
            try:
                for _ in range(900):
                    if proc.poll() is not None:
                        raise RuntimeError("Isolated API exited before startup")
                    if "Application startup complete" in (root / "api.log").read_text():
                        break
                    time.sleep(0.1)
                else:
                    raise TimeoutError("API startup")
                print("API ready", port, flush=True)
                yield port
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                        raise
    print("API stopped", port, flush=True)


def consume(port, credential, role, label, *, catalog=None, visible=True, receipt=None):
    case = dict(port=port, user=PEOPLE[role], token=credential(PEOPLE[role]), workspace="default",
                label=label, catalog=catalog, visible=visible, check_scope=role != "owner",
                receipt=receipt)
    raw = subprocess.check_output(
        [sys.executable, "-I", "-S", str(ROOT / "scripts/catalog_namespace_consumer.py")],
        input=json.dumps(case), text=True, timeout=120,
        env={k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR")})
    return json.loads(raw)


def call(client, method, path, expected=200, **kwargs):
    response = client.request(method, path, **kwargs)
    assert response.status_code == expected, (method, path.split("?")[0], response.status_code, expected)
    return response.json()


@contextmanager
def login(port, token, role):
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=45,
                      headers={"X-Pramanyx-Workspace": "default"}) as client:
        assert client.get(UC).status_code in (401, 403)
        who = call(client, "POST", "/auth/session", headers={"Authorization": "Bearer " + token(PEOPLE[role])})
        assert who["signed_in"] and who["user_id"] == PEOPLE[role] and client.cookies
        yield client


def explain(client, role, cid, label, member, granted):
    path = f"/metastore/catalogs/{cid}/access"
    owner = role == "owner"
    if not owner and not (member or granted):
        call(client, "GET", path, 404)
        return
    response = client.get(path)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    access = response.json()
    assert access["actor"] == PEOPLE[role] and role in access["roles"]
    assert access["manage"] == access["rename"] == owner and not access["unavailable"]
    assert access["external_name"] == access["id"] == cid and access["label"] == label
    assert access["engine"] == "duckdb" and access["source_identity"] == "Saved connection"
    assert ".duckdb" not in response.text and "/private/" not in response.text
    assert ("group:retail" in str(access["holdings"])) == (role == "analyst")
    current, = [p for p in access["paths"] if p["current"]]
    assert current["id"] == "default" and (owner or len(access["paths"]) == 1)
    assert (current["member"], current["granted"], current["visible"]) == (member, granted, member or granted)


def run_saved(client, cid, query_id):
    saved = call(client, "GET", "/saved-queries/" + query_id)
    assert saved["sql"] == SQL and saved["connection_id"] == cid
    run = call(client, "POST", "/query/run", json={"conn_id": cid, "sql": saved["sql"], "format": "typed"})
    assert not run.get("error") and int(run["rows"][0][0]) == 42
    return run["receipt_id"]


def lineage(client, cid, rid):
    receipt = call(client, "GET", "/receipt/" + rid)
    assert receipt["id"] == rid and receipt["connection"]["id"] == cid
    columns = receipt["columns"]
    assert any(c["table"] == "main.orders" and c["column"] == "amount" for c in columns["columns"])
    sources = call(client, "GET", "/receipt/" + rid + "/sources")
    assert sources["connection_id"] == cid and sources["receipt_id"] == rid
    # Trace is resolved live. Check the original receipt ID even when no graph exists.
    assert call(client, "GET", "/receipt/" + rid + "/trace")["receipt_id"] == rid
    return columns, sources


@contextmanager
def signed_api(root, env, token):
    with api(root, env) as port, ExitStack() as stack:
        yield (port, *(stack.enter_context(login(port, token, role)) for role in ("owner", "analyst", "viewer")))


def verify(root, env, token):
    grant = "/metastore/workspaces/default/grants"

    def check(session, stage, member, granted, label=AFTER):
        port, admin, editor, viewer = session
        visible = member or granted
        for role, client in (("owner", admin), ("analyst", editor), ("viewer", viewer)):
            detached_reader = not visible and role != "owner"
            result = consume(port, token, role, label, catalog=cid, visible=visible,
                             receipt=rid if detached_reader else None)
            if visible:
                assert result == anchor
            else:
                assert result == {"visible": False, "reads": 6, "opaque_receipt_reads": 3 if detached_reader else 0}
            explain(client, role, cid, label, member, granted)
            connections = call(client, "GET", "/connections")
            assert any(c["id"] == cid for c in connections) == visible
            tree = call(client, "GET", "/catalog/tree")
            assert any(e["conn_id"] == cid for s in tree["sections"] for e in s["entries"]) == visible
        ws = call(admin, "GET", "/workspaces/default")
        assert (cid in ws["connection_ids"]) == member
        assert (cid in ws["accessible_connection_ids"]) == visible
        assert (cid in call(admin, "GET", grant)["catalogs"]) == granted
        queries = call(editor, "GET", "/saved-queries", params={"connection_id": cid})
        assert any(q["id"] == qid for q in queries) == visible
        if visible:
            assert lineage(editor, cid, rid) == original
            run_saved(editor, cid, qid)
        else:
            call(editor, "GET", "/saved-queries/" + qid, 404)
            call(editor, "POST", "/query/run", 404, json={"conn_id": cid, "sql": SQL})
            print("Analyst and viewer each received three opaque receipt 404s", flush=True)
        print(stage, "member", member, "grant", granted, "visible", visible,
              "3 roles x 6 reads, both readers refused missing, conflicting and ungranted scope", flush=True)

    with signed_api(root, env, token) as session:
        port, admin, editor, _ = session
        anchor = consume(port, token, "analyst", BEFORE)
        cid = anchor["catalog"]
        label_path = f"/metastore/catalogs/{cid}/label"
        rename = dict(label=AFTER, expected=BEFORE)
        print("Discovered stable catalog and main.orders via six reads")
        call(editor, "PUT", label_path, 403, json=rename)
        call(editor, "POST", grant, 403, json={"catalog_id": cid})
        call(admin, "POST", UC, 405, json={})
        saved = call(editor, "POST", "/saved-queries", 201, json={
            "name": "Revenue", "sql": SQL, "connection_id": cid, "schema_name": "main"})
        qid = saved["id"]
        rid = run_saved(editor, cid, qid)
        original = lineage(editor, cid, rid)
        print("Saved query returned 42. Original receipt traces main.orders.amount.")

        check(session, "original", True, False, BEFORE)
        other = call(admin, "GET", "/workspaces/separate", headers={"X-Pramanyx-Workspace": "separate"})
        assert cid in other["accessible_connection_ids"]
        call(admin, "POST", grant, json={"catalog_id": cid})
        check(session, "both", True, True, BEFORE)
        call(admin, "PUT", label_path, json=rename)
        call(admin, "PUT", label_path, 409, json=rename)
        check(session, "renamed", True, True)
    with signed_api(root, env, token) as session:
        _, admin, _, _ = session
        check(session, "restart 1", True, True)
        call(admin, "DELETE", grant + "/" + cid)
        check(session, "membership only", True, False)
        call(admin, "POST", grant, json={"catalog_id": cid})
        ids = call(admin, "GET", "/workspaces/default")["connection_ids"]
        call(admin, "PUT", "/workspaces/default", json={"connection_ids": [c for c in ids if c != cid]})
        check(session, "explicit grant only", False, True)
    with signed_api(root, env, token) as session:
        _, admin, _, _ = session
        check(session, "restart 2", False, True)
        call(admin, "DELETE", grant + "/" + cid)
        check(session, "detached", False, False)
    with signed_api(root, env, token) as session:
        _, admin, _, _ = session
        check(session, "restart 3", False, False)


def main():
    if not __debug__ or not str(ROOT).startswith("/private/tmp/px-17-18.") or Path.cwd() != ROOT:
        raise SystemExit("Use an isolated /private/tmp/px-17-18.XXXXXX checkout and enabled assertions.")
    assert all(Path(os.environ[k]).resolve().is_relative_to(ROOT) for k in ("HOME", "TMPDIR", "PRAMANYX_STATE_DIR"))
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        root = Path(tmp)
        shutil.copytree(ROOT / "pramanyx", root / "pramanyx", ignore=shutil.ignore_patterns(
            "__pycache__", ".env*", "*.db*", "*.duckdb*", "*.sqlite*"))
        (root / "data").mkdir()
        (root / "sitecustomize.py").write_text(GUARD)
        with local_signing_keys(root) as (issuer, token):
            assert urlsplit(issuer).hostname == "127.0.0.1"
            env = dict(PATH=os.environ["PATH"], HOME=tmp, TMPDIR=tmp, PYTHONPATH=tmp,
                       PRAMANYX_SKIP_DOTENV="1", PRAMANYX_STATE_DIR=str(root / "data"),
                       PRAMANYX_REQUIRE_IDENTITY="1", PRAMANYX_DISABLE_SCHEDULERS="1",
                       PRAMANYX_EMBED_BACKEND="disabled", PRAMANYX_DEPLOYMENT_ORG="default",
                       PRAMANYX_SCIM_TOKEN=secrets.token_urlsafe(40), PRAMANYX_SECRET_KEY=Fernet.generate_key().decode(),
                       PRAMANYX_OIDC_ISSUER=issuer, PRAMANYX_OIDC_AUDIENCE="pipeline-ui",
                       PRAMANYX_OIDC_ORG_CLAIM="tenant", SSL_CERT_FILE=str(root / "issuer.pem"),
                       REQUESTS_CA_BUNDLE=str(root / "issuer.pem"))
            subprocess.run([sys.executable, "-c", CHECK + SEED], input=json.dumps([PEOPLE, BEFORE]),
                           text=True, env=env, cwd=root, check=True)
            verify(root, env, token)
    print("Finished private namespace checks. All services stopped.")


if __name__ == "__main__":
    main()

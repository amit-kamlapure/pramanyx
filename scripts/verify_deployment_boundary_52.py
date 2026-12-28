"""#52 offline rehearsal. Run with source/.venv Python -I -B, no arguments.

Only synthetic identities. No server, ASGI lifespan, provider, AWS or installed state.
The parent owns disposable roots and emits an allowlisted summary. Workers get
fixture material over pipes only. Use the OS sandbox in the evidence recipe too.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

SAFE = {"PRAMANYX_SKIP_DOTENV": "1", "PRAMANYX_DISABLE_SCHEDULERS": "1",
            "PRAMANYX_EMBED_BACKEND": "disabled"}
ORGS = {"north52": 152, "south52": 252}
OWNER = "owner@example.invalid"
READER = "reader@example.invalid"
USERS = "/scim/v2/Users"
ME = "/rbac/me"
ROSTER = "/rbac/assignments"


def offline(event, args):
    if event in {"socket.bind", "socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.sendmsg"}:
        raise PermissionError("Offline rehearsal only")


def installation(root):
    source = Path(__file__).resolve().parents[1]
    for item in [*source.joinpath("pramanyx").rglob("*.py"), source / "deploy/api_entry.py", Path(__file__).resolve()]:
        if item.is_symlink() or not item.resolve().is_relative_to(source):
            raise ValueError("Regular source files required")
        target = root / item.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, target)
    for name in ("home", "tmp"):
        (root / name).mkdir()


def run(root, phase, org, **inputs):
    env = dict(SAFE, PATH=os.defpath, HOME=str(root / "home"), TMPDIR=str(root / "tmp"),
               PRAMANYX_BACKUPS_FREE_FLOOR_GB="1",
               PRAMANYX_STATE_DIR=str(root / ("media" if phase == "stage" else "data")))
    code = ("import sys, json; sys.path.insert(0, '.'); "
            "from scripts.verify_deployment_boundary_52 import worker; "
            "print(json.dumps(worker(*json.load(sys.stdin))))")
    child = subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd=root, env=env,
                           text=True, input=json.dumps([phase, org, inputs]), stdout=subprocess.PIPE,
                           check=True, timeout=100)
    return json.loads(child.stdout)


def upload(org, *, seed=False):
    from pramanyx.connectors.file.local_upload import LocalUploadConnection
    from pramanyx.control_plane import migrate_uploads_to_org_layout, vend_storage

    migrate_uploads_to_org_layout()
    path = vend_storage("workspace").resolve("main", "orders.csv")
    assert path.resolve() == Path.cwd() / "data" / "uploads" / org / "workspace/main/orders.csv"
    with closing(LocalUploadConnection(connection_id="workspace")) as db:
        if seed:
            csv = Path.cwd() / "orders.csv"
            csv.write_text(f"amount\n{ORGS[org]}\n")
            db.ingest_file(csv, "orders", schema="main")
        assert path.is_file()
        result = db.execute("query_workbench", "select sum(amount) from main.orders")
        assert not result.error and result.rows == [[str(ORGS[org])]], result.error
        return int(result.rows[0][0])


def capture():
    from pramanyx.cloud import archive
    from pramanyx.db import recovery, serving

    assert not archive.remote()
    serving.claim()
    try:
        point = recovery.run("backup", "", "")
        assert point["status"] == "taken", point.get("problem")
        manifest_sha256 = point["digest"]
        result = recovery.run("verify", point["name"], manifest_sha256)
        assert result["status"] == "passed", result.get("problem")
        exported = archive.export(manifest_sha256)
        assert result["checked"] == exported["entries"] > 0
        return {"archive": exported["key"], "verified": result["checked"]}
    finally:
        serving.release()


def stage(org, info):
    from cryptography.fernet import InvalidToken

    from pramanyx.cloud import archive
    from pramanyx.db import recovery

    root = Path.cwd() / "data"
    assert not root.exists() and not archive.remote()
    key = info["point"]["archive"]
    assert [item["key"] for item in archive.inventory()] == [key]
    with patch.dict(os.environ, PRAMANYX_SECRET_KEY=info["other_key"]):
        try:
            archive.restore(key, root)
        except InvalidToken:
            assert not root.exists()
        else:
            raise AssertionError("Other installation key accepted")
    backup, manifest = archive.restore(key, root)
    assert recovery._manifest(backup)[1] + ".pax" == key
    assert {"system.db", "rbac.db", ".cloud-organization",
            f"uploads/{org}/workspace/main/orders.csv"} <= manifest["sources"].keys()
    return backup.name


def apply_point(info):
    from pramanyx.db import backups, recovery
    from pramanyx.db.paths import state_dir

    root = state_dir()
    assert {p.name for p in root.iterdir()} == {"backups"}
    backup = backups.resolve(info["name"])
    manifest, manifest_sha256 = recovery._manifest(backup)
    assert manifest_sha256 + ".pax" == info["point"]["archive"]

    def confirm(plan):
        return (plan["backup"] == backup.name and set(plan["restored"]) == manifest["sources"].keys()
                and not plan["set_aside"] and not plan["kept"] and not plan["warnings"])

    outcome = backups.restore(backup.name, confirm=confirm)
    assert outcome.status == "restored", (outcome.reason, outcome.problems)
    for rel, entry in manifest["sources"].items():
        recovery._check_copy(root / rel, entry)
    assert len(outcome.restored) == info["point"]["verified"]
    return len(outcome.restored)


def check_bindings(other):
    from pramanyx.cloud import boundary

    def refused(reason):
        try:
            boundary.bind()
        except RuntimeError as exc:
            assert str(exc) == reason + " belongs to a different deployment."
        else:
            raise AssertionError("Changed deployment accepted")

    with patch.dict(os.environ, PRAMANYX_DEPLOYMENT_ORG=other):
        refused("Volume")
        # Empty synthetic volume with the original scratch ledger still selected.
        with patch.dict(os.environ, PRAMANYX_STATE_DIR=str(Path.cwd() / "blank")):
            refused("Database")
    boundary.bind()


def journal(org, deleted):
    from pramanyx.kernel.ledger import Ledger

    ledger = Ledger.default()
    assert len(ledger.events(kind="cloud.owner_initialized", org_id=org)) == 1
    events = ledger.events(kind="directory.scim")
    assert all(e["org_id"] == org and "@example.invalid" not in str(e["payload"]) for e in events)
    actions = [e["payload"]["action"] for e in reversed(events)]
    assert actions == ["created", "created"] + (["suspended", "reactivated", "deleted"] if deleted else [])
    return actions


def next_second():
    # SCIM cutoff includes the whole second. Do not weaken it or fake the clock.
    time.sleep(1.05)


def exercise(org, other, info, onboard):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec
    from fastapi.testclient import TestClient

    from pramanyx.api import app
    from pramanyx.security import oidc, sessions

    origin, callback = oidc.hosted_urls()
    signing = ec.generate_private_key(ec.SECP256R1())
    metadata = {"authorization_endpoint": oidc.issuer() + "/login", "token_endpoint": oidc.issuer() + "/token"}
    report = {}

    def signed(email=READER, **changes):
        now = int(time.time())
        claims = {"iss": oidc.issuer(), "aud": oidc.audience(), "sub": "id-" + email, "tenant": org,
                      "email": email, "email_verified": True, "iat": now, "exp": now + 600}
        return jwt.encode(claims | changes, signing, algorithm="ES256")

    def bearer(token):
        return {"Authorization": "Bearer " + token}

    def cookie(value):
        return {"Cookie": sessions.COOKIE + "=" + value}

    def request(label, method, path, status, **kwargs):
        response = client.request(method, path, **kwargs)
        report[label] = response.status_code
        assert response.status_code == status, (label, response.status_code)
        return response

    def login(email):
        # The provider is synthetic. The login, PKCE state, code exchange, JWT
        # verification, subject binding, callback and session are product code.
        login_response = client.get("/auth/oidc/login")
        assert login_response.status_code == 303
        params = parse_qs(urlsplit(login_response.headers["location"]).query)
        assert params["redirect_uri"] == [callback] and params["code_challenge_method"] == ["S256"]
        exchange = Mock(status_code=200)
        exchange.json.return_value = {"id_token": signed(email, nonce=params["nonce"][0])}
        with patch("requests.post", return_value=exchange) as provider:
            response = client.get("/auth/oidc/callback", params={"state": params["state"][0], "code": "fixture"})
            assert provider.call_count == 1 and provider.call_args.args[0] == metadata["token_endpoint"]
        assert response.status_code == 303 and response.headers["location"] == origin + "/"
        value = response.cookies[sessions.COOKIE]
        client.cookies.clear()
        return cookie(value)

    connector = bearer(info["token"])
    # No context-manager entry for TestClient. ASGI lifespan would start services.
    with closing(TestClient(app, base_url=origin, follow_redirects=False)) as client, \
            patch.object(oidc, "discovery", return_value=metadata), \
            patch.object(oidc, "_signing_key", return_value=signing.public_key()):
        if onboard:
            request("anonymous", "GET", ME, 401)
            request("unprovisioned", "GET", ME, 401, headers=bearer(signed()))
            for label, user in (("owner", OWNER), ("reader", READER)):
                created = request(label + "_created", "POST", USERS, 201, headers=connector,
                                  json={"userName": user, "active": True, "displayName": label})
                assert created.json()["active"]
            uid = created.json()["id"]
            next_second()
            request("wrong_tenant", "GET", ME, 401, headers=bearer(signed(tenant=other)))
            request("unverified", "GET", ME, 401, headers=bearer(signed(email_verified=False)))
            owner = login(OWNER)
            first, second = login(READER), login(READER)
            assert first != second
            assert request("owner", "GET", ME, 200, headers=owner).json()["roles"] == ["owner"]
            reader = request("reader", "GET", ME, 200, headers=first).json()
            assert reader["roles"] == ["viewer"] and reader["org_id"] == org and reader["user_id"] == READER
            request("reader_roster", "GET", ROSTER, 403, headers=first)
            request("owner_roster", "GET", ROSTER, 200, headers=owner)
            request("cookie_only_scim", "GET", USERS, 401, headers=owner)
            request("grant", "POST", ROSTER, 201, headers=owner, json={"role": "analyst", "user_id": READER})
            assert "analyst" in request("new_role", "GET", ME, 200, headers=second).json()["roles"]
            request("subject_changed", "GET", ME, 401, headers=bearer(signed(sub="different")))
            total = upload(org, seed=True)
            journal(org, False)
            from pramanyx.security import delegation
            delegated, _ = delegation.mint(OWNER, org)
            assert sessions.resolve_delegation(delegated).user_id == OWNER
            return {"report": report, "total": total, "point": capture(), "uid": uid, "owner": owner,
                        "cookies": [first, second], "delegated": delegated}

        own, peer = info["own"], info["peer"]
        path = USERS + "/" + own["uid"]
        owner = own["owner"]
        request("retired_scim", "GET", USERS, 401, headers=bearer(info["retired"]))
        request("replacement_scim", "GET", path, 200, headers=connector)
        request("peer_scim", "GET", USERS, 401, headers=bearer(info["peer_token"]))
        request("peer_resource", "GET", USERS + "/" + peer["uid"], 404, headers=connector)
        request("peer_cookie", "GET", ME, 401, headers=peer["cookies"][0])
        for i, header in enumerate(own["cookies"]):
            request(f"live_cookie_{i}", "GET", ME, 200, headers=header)
        token = bearer(signed())
        request("live_bearer", "GET", ME, 200, headers=token)
        for active, action in [(False, "suspended"), (True, "reactivated")]:
            body = {"Operations": [{"op": "replace", "path": "active", "value": active}]}
            changed = request(action, "PATCH", path, 200, headers=connector, json=body)
            assert changed.json()["active"] is active
            for i, header in enumerate([*own["cookies"], token]):
                request(f"{action}_stale_{i}", "GET", ME, 401, headers=header)
        next_second()
        fresh = login(READER)
        assert "analyst" in request("fresh_role_retained", "GET", ME, 200, headers=fresh).json()["roles"]
        fresh_token = bearer(signed())
        request("fresh_bearer", "GET", ME, 200, headers=fresh_token)
        request("deleted", "DELETE", path, 204, headers=connector)
        request("deleted_resource", "GET", path, 404, headers=connector)
        request("deleted_cookie", "GET", ME, 401, headers=fresh)
        request("deleted_bearer", "GET", ME, 401, headers=fresh_token)
        grants = request("retained_grants", "GET", ROSTER, 200, headers=owner).json()
        assert any(g["user_id"] == READER and g["role"] == "analyst" for g in grants)
        removed = request("remove_grant", "DELETE", ROSTER, 200, headers=owner,
                          params={"role": "analyst", "user_id": READER})
        assert removed.json()["removed"]
        from pramanyx.cloud import recovery_gate
        return {"report": report, "events": journal(org, True), "point": capture(), "fresh": fresh,
                    "reference": recovery_gate.inventory(org)}


def review(org, info):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec
    from fastapi.testclient import TestClient

    from deploy.api_entry import _initialize_installation
    from pramanyx.api import app
    from pramanyx.cloud import recovery_gate as gate
    from pramanyx.identity import provisioning
    from pramanyx.rbac import store
    from pramanyx.security import oidc

    try:
        _initialize_installation(org, OWNER)
    except RuntimeError as exc:
        assert str(exc) == gate.BLOCKED
    else:
        raise AssertionError("Startup accepted an unreviewed restore")
    with closing(TestClient(app, base_url=os.environ["PRAMANYX_WEB_URL"])) as client:
        assert client.get(ME, headers=info["owner"]).status_code == 503
    journal(org, info["deleted"])
    record = gate._read(gate.state_dir())
    assert record["status"] == "pending"
    expected = {"current_access": info["reference"], "generation": record["generation"], "reviewer": OWNER}
    signing = ec.generate_private_key(ec.SECP256R1())
    next_second()

    def signed(email=OWNER, **changes):
        now = int(time.time())
        claims = {"iss": oidc.issuer(), "aud": oidc.audience(), "sub": "id-" + email, "tenant": org,
                      "email": email, "email_verified": True, "iat": now, "exp": now + 600}
        return jwt.encode(claims | changes, signing, algorithm="ES256")

    def refused(plan, token, message):
        try:
            gate.approve(plan, token)
        except PermissionError as exc:
            assert message in str(exc), str(exc)
        else:
            raise AssertionError("Invalid approval accepted")
        assert gate._read(gate.state_dir()) == record

    with patch.object(oidc, "_signing_key", return_value=signing.public_key()):
        refused(expected, signed(iat=record["started"]), "Sign in again")
        refused(dict(expected, generation="wrong"), signed(), "pending")
        with patch.dict(os.environ, PRAMANYX_STATE_VOLUME_ID="vol-fefefefe"):
            refused(expected, signed(), "pending")
        if not info["deleted"]:
            refused(dict(expected, reviewer=READER), signed(READER), "administrator")
            refused(expected, signed(), "Current access differs")
            provisioning.save(org, {"email": READER, "active": False},
                              previous=provisioning.lookup(org, info["uid"]), delete=True)
            refused(expected, signed(), "Current access differs")
            assert store.revoke_role(org, READER, "analyst")
        gate.approve(expected, signed())
        refused_again = gate._read(gate.state_dir())
        assert refused_again["status"] == "approved"
        try:
            gate.approve(expected, signed())
        except PermissionError:
            pass
        else:
            raise AssertionError("Approval replayed")
    return {"quarantined_http": 503, "grant_corrected": not info["deleted"]}


def reopen(org, info):
    from fastapi.testclient import TestClient

    from pramanyx.api import app
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.rbac import store
    from pramanyx.security import delegation, sessions
    from pramanyx.security.authz import Principal

    assert not store.roles_for_user(org, READER)
    assert len(Ledger.default().events(kind="cloud.recovery_review", org_id=org)) == 1
    assert delegation.resolve(info["delegated"]) is None
    assert sessions.resolve_delegation(info["delegated"]) is None
    assert sessions.resolve_delegation(delegation.mint(OWNER, org)[0]).user_id == OWNER
    evidence = {"total": upload(org), "old_delegation_denied": True}
    assert evidence["total"] == ORGS[org]
    with closing(TestClient(app, base_url=os.environ["PRAMANYX_WEB_URL"])) as client:
        def access(value):
            response = client.get(ME, headers={"Cookie": sessions.COOKIE + "=" + value})
            if response.status_code == 200:
                assert response.json()["org_id"] == org and response.json()["user_id"] == OWNER
            return response.status_code

        evidence["owner_http"] = access(info["owner"])
        evidence["reader_http"] = [access(value) for value in info["cookies"]]
        assert evidence["owner_http"] == 401 and evidence["reader_http"] == [401] * 3
        evidence["fresh_owner_http"] = access(sessions.mint(Principal(user_id=OWNER, org_id=org))[0])
        assert evidence["fresh_owner_http"] == 200
    return evidence


def worker(phase, org, info):
    sys.addaudithook(offline)
    logging.disable(logging.CRITICAL)
    origin = f"https://{org}.invalid"
    other = next(name for name in ORGS if name != org)
    os.environ.update(
        PRAMANYX_STATE_VOLUME_ID=info.get("volume", f"vol-{ORGS[org]:017x}"),
        PRAMANYX_HOSTED="1", PRAMANYX_REQUIRE_IDENTITY="1", PRAMANYX_IDENTITY_FROM_PROXY="0",
        PRAMANYX_SCIM_REQUIRED="1", PRAMANYX_SCIM_TOKEN=info["token"], PRAMANYX_SECRET_KEY=info["key"],
        PRAMANYX_DEPLOYMENT_ORG=org, PRAMANYX_RBAC_AUTO_BOOTSTRAP="0", PRAMANYX_RBAC_DEFAULT_ROLE="viewer",
        PRAMANYX_OIDC_ISSUER=f"https://id.{org}.invalid", PRAMANYX_OIDC_AUDIENCE=org + "-client",
        PRAMANYX_OIDC_ORG_CLAIM="tenant", PRAMANYX_WEB_URL=origin, PRAMANYX_CORS_ORIGINS=origin,
        PRAMANYX_OIDC_REDIRECT_URI=origin + "/backend/auth/oidc/callback")
    if phase == "stage":
        return stage(org, info)
    if phase == "apply":
        return apply_point(info)

    from deploy.api_entry import _initialize_installation
    from pramanyx.security import authz

    authz.check_deployment_org()
    if phase == "snapshot":
        from pramanyx.cloud import recovery_gate
        from fastapi.testclient import TestClient

        from pramanyx.api import app
        try:
            _initialize_installation(org, OWNER)
        except RuntimeError as exc:
            assert str(exc) == recovery_gate.BLOCKED
        else:
            raise AssertionError("Unreviewed volume replacement accepted")
        with closing(TestClient(app, base_url=origin)) as client:
            assert client.get(ME, headers=info["owner"]).status_code == 503
        recovery_gate.quarantine_snapshot()
        return {"before_quarantine_http": 503, **review(org, info)}
    if phase == "review":
        return review(org, info)
    _initialize_installation(org, OWNER)
    if phase == "reopen":
        return reopen(org, info)
    if phase == "onboard":
        check_bindings(other)
    return exercise(org, other, info, phase == "onboard")


def session(header):
    return header["Cookie"].split("=", 1)[1]


def rehearse(lab):
    from cryptography.fernet import Fernet

    configs = {org: {"key": Fernet.generate_key().decode(), "token": secrets.token_urlsafe(36)} for org in ORGS}
    before, after, results = {}, {}, {}
    for org in ORGS:
        installation(lab / org)
        before[org] = run(lab / org, "onboard", org, **configs[org])
        snapshot = lab / (org + "-snapshot")
        installation(snapshot)
        shutil.copytree(lab / org / "data", snapshot / "data")
    for org in ORGS:
        other = next(name for name in ORGS if name != org)
        cfg = configs[org]
        retired, cfg["token"] = cfg["token"], secrets.token_urlsafe(36)
        after[org] = run(lab / org, "offboard", org, **cfg, own=before[org], peer=before[other],
                         retired=retired, peer_token=configs[other]["token"])
    for org, cfg in configs.items():
        other = next(name for name in ORGS if name != org)
        first, last = before[org], after[org]
        restored = {}
        for period, point in (("before", first["point"]), ("after", last["point"])):
            root = lab / (org + "-" + period)
            installation(root)
            archive, = (lab / org / "data/recovery").glob("*/" + point["archive"])
            dest = root / "media/recovery" / archive.parent.name / archive.name
            dest.parent.mkdir(parents=True)
            shutil.copyfile(archive, dest)
            name = run(root, "stage", org, **cfg, other_key=configs[other]["key"], point=point)
            count = run(root, "apply", org, **cfg, point=point, name=name)
            checked = run(root, "review", org, **cfg, uid=first["uid"], owner=first["owner"],
                          deleted=period == "after", reference=last["reference"])
            reopened = run(root, "reopen", org, **cfg, delegated=first["delegated"],
                           owner=session(first["owner"]),
                           cookies=[session(h) for h in [*first["cookies"], last["fresh"]]])
            restored[period] = dict(**point, restored=count, other_key_rejected=True, **checked, **reopened)
        # The raw copy still contains a reader who was subsequently offboarded.
        snapshot = lab / (org + "-snapshot")
        volume = f"vol-{ORGS[org]+1:017x}"
        checked = run(snapshot, "snapshot", org, **cfg, owner=first["owner"], uid=first["uid"],
                      volume=volume, deleted=False, reference=last["reference"])
        reopened = run(snapshot, "reopen", org, **cfg, volume=volume, delegated=first["delegated"],
                       owner=session(first["owner"]),
                       cookies=[session(h) for h in [*first["cookies"], last["fresh"]]])
        restored["volume_copy"] = {**checked, **reopened}
        results[org] = {"changed_org_refused": ["volume", "database"], "upload_total": first["total"],
                            "onboarding_http": first["report"], "offboarding_http": last["report"],
                            "directory_events": last["events"], "recovery": restored}
    return results


if __name__ == "__main__":
    if len(sys.argv) != 1 or not __debug__ or any(os.getenv(k) != v for k, v in SAFE.items()):
        raise SystemExit("Use the isolated #52 recipe with no arguments and assertions enabled.")
    os.umask(0o077)
    sys.addaudithook(offline)
    with tempfile.TemporaryDirectory(prefix="private52-") as folder:
        summary = rehearse(Path(folder))
    print(json.dumps({"utc": datetime.now(UTC).isoformat(), "scope": "offline synthetic only",
                          "gate_complete": False, "organizations": summary}, indent=2))

"""Offline readiness checks for item 24. See Roadmap-evidence/phase-5/24.md."""

import asyncio
import json
import logging
import os
import sqlite3
import sys
import time
from contextlib import AsyncExitStack, closing
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ISSUER = "https://issuer.invalid"
BASE = "/catalog/fabric"
OWNER = "owner@example.invalid"
COLLEAGUE = "colleague@example.invalid"
OTHER = "reader@example.invalid"


def isolate():
    if not (
        ROOT.parent == Path("/private/tmp") and ROOT.name.startswith("px-fabric-24.")
        and ROOT == Path.cwd() and sys.flags.isolated and sys.flags.dont_write_bytecode
        and not sys.flags.optimize and (ROOT / ".venv").is_symlink()
        and Path(sys.prefix) == ROOT / ".venv"
        and all(os.getenv(var) == str(p) and p.resolve() == p and p.is_dir() and not any(p.iterdir())
                for var, p in (("HOME", ROOT / "home"), ("TMPDIR", ROOT / "tmp"),
                               ("PRAMANYX_STATE_DIR", ROOT / "data")))
    ):
        raise SystemExit("Use a fresh scratch copy as described in phase-5/24.md")

    def offline(event, args):
        if event in {"socket.bind", "socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.sendmsg"}:
            raise RuntimeError("Network disabled for the Fabric rehearsal")

    sys.addaudithook(offline)
    os.environ.clear()
    os.environ.update(
        HOME=str(ROOT / "home"), TMPDIR=str(ROOT / "tmp"), PATH="/usr/bin:/bin",
        PRAMANYX_HOME=str(ROOT / "home"), PRAMANYX_STATE_DIR=str(ROOT / "data"),
        PRAMANYX_SKIP_DOTENV="1", PRAMANYX_DISABLE_SCHEDULERS="1",
        PRAMANYX_EMBED_BACKEND="disabled", PRAMANYX_LLM_MODEL_FETCH="0",
        PRAMANYX_LOCAL_USER="private-fabric", PRAMANYX_RBAC_AUTO_BOOTSTRAP="0",
        PRAMANYX_REQUIRE_IDENTITY="1", PRAMANYX_OIDC_ISSUER=ISSUER,
        PRAMANYX_OIDC_AUDIENCE="fabric", PRAMANYX_OIDC_ORG_CLAIM="org",
    )
    from cryptography.fernet import Fernet

    os.environ["PRAMANYX_SECRET_KEY"] = Fernet.generate_key().decode()
    logging.basicConfig(level=logging.ERROR)
    sys.path.insert(0, str(ROOT))


@dataclass(frozen=True)
class Site:
    org: str
    ws: str
    conn: str
    path: Path

    def usage(self):
        from pramanyx.metastore.models import USAGE, catalog_securable, workspace_principal

        return workspace_principal(self.ws), catalog_securable(self.conn), USAGE

    def set_value(self, value):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE payments SET state=? WHERE id='1'", (value,))


def seed(org, users):
    from pramanyx.db.registry import add_connection
    from pramanyx.metastore import store
    from pramanyx.org.context import using_org
    from pramanyx.rbac.store import assign_role
    from pramanyx.workspace.store import create_workspace

    path = ROOT / "data" / (org + ".sqlite")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE payments(id TEXT PRIMARY KEY, state TEXT)")
        db.execute("INSERT INTO payments VALUES ('1', ?)", (org + "-initial",))
    with using_org(org):
        conn = add_connection("Payments", "sqlite", str(path))
        # Use only an explicit catalog grant. Membership would be an independent way in.
        ws = create_workspace("Review", connection_ids=[]).id
        site = Site(org, ws, conn, path)
        store.add_grant(*site.usage())
        for user in users:
            assign_role(org, user, "analyst")
            store.add_grant("user:" + user, "workspace:" + ws, "catalog_read")
    return site


async def login(stack, app, key, site, user):
    import httpx
    import jwt

    client = await stack.enter_async_context(httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://fabric.invalid", trust_env=False))
    now = int(time.time())
    token = jwt.encode(dict(iss=ISSUER, aud="fabric", org=site.org, email=user, sub=user,
                            iat=now, exp=now + 300), key, algorithm="RS256")
    (await client.post("/auth/session", headers={"Authorization": "Bearer " + token})).raise_for_status()
    me = (await client.get("/rbac/me")).raise_for_status().json()
    assert (me["org_id"], me["user_id"]) == (site.org, user)
    client.headers["X-Pramanyx-Workspace"] = site.ws
    return client


async def change(client, review, op, **fields):
    path = BASE + "/reviews/" + review["id"]
    response = await client.post(path, json=dict(op=op, revision=review["revision"], **fields))
    assert response.status_code == 200, (op, response.status_code, response.text[:160])
    return response.json()


async def create(client, site, expected=None):
    new = await change(client, dict(id="new", revision=0), "create", name=site.org + " case")
    view = await change(client, new, "observe", conn_id=site.conn, table="main.payments",
                        key="id", external_id="1", column="state", field="Payment status")
    assert view["facts"][0]["value"] == (expected or site.org + "-initial")
    return view


def clock_tick(due):
    """Advance the worker's scheduling clock only. Receipt timestamps stay on UTC."""
    from pramanyx.pipeline import fabric_refresh, runner

    clock = SimpleNamespace(time=lambda: due + 1)
    with patch.object(runner, "time", clock), patch.object(fabric_refresh, "time", clock):
        fabric_refresh.tick()


def job(view):
    from pramanyx.pipeline import fabric
    from pramanyx.secretvault import is_encrypted

    with fabric.journal() as db:
        row, = db.execute("SELECT owner,config,due FROM fabric_refresh WHERE object_id=?",
                          (view["id"],)).fetchall()
        owner, config, due = row
        assert (is_encrypted(config) if due is not None else config == "")
    return owner


async def exercise(author, colleague, external, site, other, reads):
    from pramanyx.metastore import store
    from pramanyx.pipeline import fabric, fabric_refresh as refresh
    from pramanyx.secretvault import is_encrypted
    from pramanyx.util.time import now_iso_z

    review = await create(author, site)
    peer = await create(colleague, site)
    control = await create(external, other)
    path = BASE + "/reviews/" + review["id"]
    token = review["facts"][0]["token"]
    for client, private_view in ((colleague, peer), (external, control)):
        assert (await client.get(path)).status_code == 404
        index = (await client.get(BASE)).raise_for_status().json()
        assert [item["id"] for item in index["items"]] == [private_view["id"]]
    print("Three signed readers opened their own reviews. Same-workspace and other-org copied IDs returned 404.")

    async def current():
        response = (await author.get(path)).raise_for_status()
        assert "no-store" in response.headers["cache-control"]
        return response.json()

    view = await change(author, review, "start_refresh", record=token)
    owner = job(view)

    def status():
        return refresh.status(owner, review["id"])[token]

    site.set_value("auto-24")
    refresh.tick()
    view = await current()
    assert status()["succeeded"] and view["facts"][0]["value"] == "auto-24", status()
    old = status()
    stopped = await change(author, view, "stop_refresh", record=token)
    assert not status()["enabled"] and status()["succeeded"] == old["succeeded"]
    assert job(stopped) == owner
    count = len(reads)
    site.set_value("manual-24")
    clock_tick(old["due"])
    assert (await current())["facts"][0]["value"] == "auto-24" and len(reads) == count
    manual = await change(author, stopped, "refresh", record=token, conn_id=site.conn)
    assert manual["facts"][0]["value"] == "manual-24" and len(reads) == count + 1
    assert status()["succeeded"] == old["succeeded"] and not status()["enabled"]
    print("Stop held the next poll. Authorized manual refresh still read the new value.")

    restarted = await change(author, manual, "start_refresh", record=token)
    assert status()["generation"] > old["generation"]
    site.set_value("paid-24")
    refresh.tick()
    assert status()["succeeded"] and status()["enabled"], status()
    changed = await current()
    assert changed["revision"] == restarted["revision"] + 1
    assert changed["timeline"][-1]["automatic"] and changed["facts"][0]["value"] == "paid-24"
    prior = (await author.get(path, params={"through": 2})).raise_for_status().json()
    assert prior["facts"][0]["value"] == site.org + "-initial"
    clock_tick(status()["due"])
    success = status()
    assert success["enabled"] and success["repeats"] == 1 and success["succeeded"]
    # Preserve a single response in caller memory as a stand-in for an already retained copy.
    response = (await author.get(path)).raise_for_status()
    copy = bytes(response.content)
    last_get = now_iso_z()
    assert response.json()["revision"] == changed["revision"]
    assert reads[-1][0] == site.conn and reads[-1][1] <= success["succeeded"] <= last_get
    before = len(reads)
    grant = ("user:" + OWNER, "workspace:" + site.ws, "catalog_read")
    assert store.revoke_grant(*grant, org_id=site.org)
    revoked = now_iso_z()
    site.set_value("after-reader-removal-24")
    print("Last completed source read", reads[-1][1], "last verified", success["succeeded"])
    print("Last allowed review GET completed", last_get, "fixture grant removed", revoked)

    async def denied(revision):
        results = [await author.get(path), await author.get(path, params={"through": 2}),
                   await author.post(path, json=dict(op="refresh", revision=revision,
                                                    record=token, conn_id=site.conn))]
        values = (site.org + "-initial", "paid-24", "settled-24", "after-reader-removal-24", "withheld-24")
        assert all(r.status_code in (403, 404) and not any(value in r.text for value in values)
                   for r in results), [r.status_code for r in results]
        return [r.status_code for r in results]

    codes = await denied(changed["revision"])
    clock_tick(success["due"])
    post = status()
    events = fabric.history(owner, review["id"])
    assert await denied(len(events)) == codes
    published = any(e.get("value") == "after-reader-removal-24" and e.get("automatic") for e in events)
    print("Reader grant removed. Current, historical, manual HTTP", codes, "new field reads", len(reads) - before,
          "automatic receipt", published, "still enabled", post["enabled"], "last verified", post["succeeded"])
    assert len(reads) == before and not published and not post["enabled"]
    assert post["succeeded"] == success["succeeded"] and post["checked"] >= revoked
    assert post["error"] and post["due"] is None and job(changed) == owner
    assert len(events) == changed["revision"]
    store.add_grant(*grant, org_id=site.org)
    clock_tick(success["due"] + 300)
    restored = await current()
    assert restored["facts"][0]["value"] == "paid-24" and status() == post and len(reads) == before
    print("Reader grant restored. No new value or automatic restart.")

    site.set_value("settled-24")
    await change(author, restored, "start_refresh", record=token)
    assert status()["generation"] > post["generation"]
    refresh.tick()
    changed = await current()
    assert changed["facts"][0]["value"] == "settled-24"
    success = status()
    assert success["enabled"] and success["succeeded"]
    before = len(reads)
    assert store.revoke_grant(*site.usage(), org_id=site.org)
    revoked = now_iso_z()
    print("Catalog test last read", reads[-1][1], "last verified", success["succeeded"], "removed", revoked)
    site.set_value("withheld-24")
    codes = await denied(changed["revision"])
    clock_tick(success["due"])
    failed = status()
    assert not failed["enabled"] and failed["due"] is None and failed["error"], failed
    assert failed["succeeded"] == success["succeeded"] and failed["checked"] >= revoked
    assert job(changed) == owner and await denied(changed["revision"]) == codes
    clock_tick(success["due"] + 300)
    assert len(reads) == before and status() == failed
    assert "withheld-24" not in str(fabric.history(owner, review["id"]))
    print("Current, historical and manual after revocation", codes, "failed check", failed["checked"],
          "new field reads", len(reads) - before)
    other.set_value("independent-24")
    refreshed = await change(external, control, "refresh", record=control["facts"][0]["token"],
                             conn_id=other.conn)
    assert refreshed["facts"][0]["value"] == "independent-24"
    assert len(reads) == before + 1 and reads[-1][0] == other.conn
    before = len(reads)

    store.add_grant(*site.usage(), org_id=site.org)
    clock_tick(success["due"] + 600)
    retained = await current()
    assert retained["facts"][0]["value"] == "settled-24" and not status()["enabled"]
    assert len(reads) == before
    active = await change(author, retained, "start_refresh", record=token)
    due = status()["due"]
    assert await change(author, active, "withdraw") == {"withdrawn": True}
    assert not status()["enabled"] and job(active) == owner
    clock_tick(due + 300)
    for params in ({}, {"through": 2}):
        assert (await author.get(path, params=params)).status_code == 410
    assert review["id"] not in (await author.get(BASE)).raise_for_status().text
    assert len(reads) == before and json.loads(copy)["facts"][0]["value"] == "paid-24"
    history = fabric.history(owner, review["id"])
    assert history[-1]["kind"] == "Withdrawn" and any(e.get("value") == "paid-24" for e in history)
    assert "withheld-24" not in str(history)
    with fabric.journal() as db:
        rows = db.execute("SELECT event FROM fabric_events WHERE owner=? AND object_id=?",
                          (owner, review["id"])).fetchall()
        assert len(rows) == len(history) and all(is_encrypted(row[0]) for row in rows)
    print("Restored access showed the prior value without restarting. Withdrawal returned 410.")
    print("Retained", len(rows), "sealed receipts and the earlier in-memory response.")


async def revocation_windows(author, site, reads):
    """Remove a real fixture grant at progressively later points in the same field job."""
    from pramanyx.metastore import store
    from pramanyx.pipeline import fabric, fabric_refresh as refresh
    from pramanyx.routers import fabric as routes

    grant = ("user:" + OWNER, "workspace:" + site.ws, "catalog_read")
    site.set_value("baseline")
    review = await create(author, site, expected="baseline")
    token = review["facts"][0]["token"]

    def revoke():
        assert store.revoke_grant(*grant, org_id=site.org)

    def restore():
        store.add_grant(*grant, org_id=site.org)

    for phase in ("between polls", "before SQL", "after SQL", "before publish", "staged receipt", "unchanged publish"):
        active = await change(author, review, "start_refresh", record=token)
        owner = job(active)
        site.set_value("baseline" if phase == "unchanged publish" else "unpublished")
        count = len(reads)
        reached = []

        def interrupt(*args, **kwargs):
            reached.append(phase)
            if phase in ("before publish", "unchanged publish"):
                revoke()
                return original(*args, **kwargs)
            result = original(*args, **kwargs)
            revoke()
            return result

        if phase == "between polls":
            revoke()
            restore()
            refresh.tick()
        else:
            module, name = {
                "before SQL": (routes, "visible_columns"),
                "after SQL": (routes, "read_source"),
                "before publish": (refresh, "_publish"),
                "staged receipt": (fabric, "insert"),
                "unchanged publish": (refresh, "_publish"),
            }[phase]
            original = getattr(module, name)
            with patch.object(module, name, interrupt):
                refresh.tick()
            assert reached == [phase]
            restore()
        stopped = refresh.status(owner, review["id"])[token]
        assert not stopped["enabled"] and stopped["error"] and job(active) == owner
        assert stopped["succeeded"] is None and stopped["repeats"] == 0
        clock_tick(time.time() + 600)
        assert len(reads) - count == (0 if phase in ("between polls", "before SQL") else 1)
        assert len(fabric.history(owner, review["id"])) == active["revision"]
        review = (await author.get(BASE + "/reviews/" + review["id"])).raise_for_status().json()
        assert review["facts"][0]["value"] == "baseline"
        assert review["background"][token] == stopped
        print(phase, "field reads", len(reads) - count, "no publication, verification or restart")
    await change(author, review, "withdraw")


def mirror_check():
    """Exercise the sync transaction separately, with generated pages and a simulated grant."""
    from pramanyx.connectors.api.base_sync import ScopedApiSync
    from pramanyx.pipeline import fabric_mirrors as mirrors

    grant = SimpleNamespace(active=True, pages=0, revoke_at_stage=False)

    class SyntheticMirror(ScopedApiSync):
        provider = "Synthetic"
        allowed_objects = ("payments",)

        def _fetch_page(self, obj, after=None, since=None, limit=None):
            assert obj == "payments" and after is None and since is None
            grant.pages += 1
            value = "candidate" if grant.revoke_at_stage else "prior"
            return [{"id": "1", "state": value}], None

        def _load_records(self, *args):
            super()._load_records(*args)
            if grant.revoke_at_stage:
                grant.active = False

    def guard():
        if not grant.active:
            raise PermissionError("Synthetic mirror grant removed")

    def sync(db):
        return mirrors._sync(db, "payments", guard, ("id", "state"))

    with closing(SyntheticMirror(connection_id="mirror24")) as db:
        assert db._db_path.resolve().is_relative_to(ROOT / "data")
        verified = sync(db)
        grant.revoke_at_stage = True
        for phase in ("during staging", "before next fetch"):
            try:
                sync(db)
            except PermissionError as exc:
                assert not grant.active and str(exc) == "Synthetic mirror grant removed"
            else:
                raise AssertionError(f"Mirror did not stop {phase}")
            assert grant.pages == 2
    # Internal storage inspection, never a reader API or proof of a right to keep the data.
    with closing(SyntheticMirror(connection_id="mirror24")) as db:
        state = db.sync_status()["last_sync_per_object"]["payments"]
        assert state["last_sync"] == verified.isoformat() and state["failed_at"]
        assert mirrors.checkpoint(db, "payments") is None
        assert db._duckdb.execute("SELECT state FROM payments").fetchall() == [("prior",)]
    print("Mirror lost simulated access during staging. Old row retained, checkpoint invalid, no third fetch.")


async def main():
    from cryptography.hazmat.primitives.asymmetric import rsa
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.api import app
    from pramanyx.pipeline import fabric_refresh
    from pramanyx.routers import fabric as routes
    from pramanyx.security import oidc
    from pramanyx.util.time import now_iso_z

    register_agent_plugins()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    site = seed("alpha24", [OWNER, COLLEAGUE])
    other = seed("bravo24", [OTHER])
    reads = []
    read = routes.read_source

    def counted(db, conn, *args, **kwargs):
        reads.append((conn, None))
        rows = read(db, conn, *args, **kwargs)
        reads[-1] = (conn, now_iso_z())
        return rows

    async with AsyncExitStack() as stack:
        stack.enter_context(patch.object(oidc, "_signing_key", lambda token: key.public_key()))
        stack.enter_context(patch.object(routes, "read_source", counted))
        # No scheduler runs. Only opt-in availability is simulated, as in test_fabric_refresh.
        stack.enter_context(patch.object(fabric_refresh, "available", lambda: True))
        author = await login(stack, app, key, site, OWNER)
        colleague = await login(stack, app, key, site, COLLEAGUE)
        external = await login(stack, app, key, other, OTHER)
        await exercise(author, colleague, external, site, other, reads)
        await revocation_windows(author, site, reads)
    mirror_check()


if __name__ == "__main__":
    isolate()
    asyncio.run(main())

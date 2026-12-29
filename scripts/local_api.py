"""Start only the signed, loopback-only local pilot API from a managed root."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import shutil
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import local_doctor
import local_upgrade


def settings(root, issuer):
    return dict(
        PRAMANYX_SKIP_DOTENV="1",
        PRAMANYX_DISABLE_SCHEDULERS="1",
        PRAMANYX_REQUIRE_IDENTITY="1",
        PRAMANYX_EMBED_BACKEND="disabled",
        PRAMANYX_CORS_ORIGINS="http://localhost:3001",
        PRAMANYX_PORT="18381",
        PRAMANYX_DEPLOYMENT_ORG="default",
        PRAMANYX_OIDC_ORG_CLAIM="tenant",
        PRAMANYX_OIDC_AUDIENCE="pipeline-ui",
        PRAMANYX_STATE_DIR=str(root / "data"),
        PRAMANYX_OIDC_ISSUER=issuer,
        SSL_CERT_FILE=str(root / "issuer.pem"),
    )


def check_payload(release, pin):
    manifest = release / "release-manifest.json"
    data = manifest.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin:
        raise ValueError("Wrong manifest")
    files = json.loads(data)["files"]
    actual = {k for k, v in local_upgrade.tree(release, hashes=False).items() if v}
    if actual != set(files) | {manifest.name}:
        raise ValueError("Release file list changed")
    for name, item in files.items():
        if hashlib.sha256((release / name).read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("Release file changed")


def stage_package(release, stage):
    """Use the same report resource as the wheel in the isolated runtime."""
    package = stage / "pramanyx"
    shutil.copytree(release / "pramanyx", package)
    shutil.copyfile(
        release / "web/lib/portableExample.json", package / "record/portableExample.json"
    )


def access_review(args, state):
    """Offline under exclusive lock. Compare against the administrator's current roster."""
    from pramanyx.cloud.recovery_gate import inventory
    from pramanyx.identity import provisioning
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.rbac import Permission, offboarding, store
    from pramanyx.rbac.roles import role_permissions
    from pramanyx.security import delegation, sessions, oidc

    org = "default"
    require = local_upgrade.require
    path = local_upgrade.canonical(args.review or args.inventory_output)
    require(
        not path.is_relative_to(args.root) and not path.parent.stat().st_mode & 0o077,
        "Use a separate private directory",
    )
    if args.inventory_output:
        with path.open("x") as stream:
            json.dump(inventory(org), stream, sort_keys=True)
        return
    record = state.get("review", {})
    require(record.get("status") == "pending", "No pending access review")
    require(
        path.is_file()
        and path.stat().st_nlink == 1
        and not path.stat().st_mode & 0o077,
        "Use a private review file",
    )
    review = json.loads(path.read_bytes())
    require(record["generation"] == review["generation"], "Wrong review generation")
    claims = oidc.verify(sys.stdin.readline().strip())
    now = int(time.time())
    require(
        type(claims.get("iat")) is int
        and max(now - 300, record["started"] + 1) <= claims["iat"] <= now,
        "Sign in again after rollback",
    )
    reviewer = provisioning.email_key(claims.get("email"))
    current = inventory(org)
    require(
        reviewer == review["reviewer"]
        and [reviewer, True, oidc.issuer() + "\n" + claims["sub"]]
        in current["directory"],
        "A bound administrator identity is required",
    )
    actor = oidc.principal_of(claims)
    require(
        actor.org_id == org
        and actor.user_id == reviewer
        and not offboarding.disabled(org, reviewer)
        and any(
            Permission.ADMIN_MANAGE_ORG in role_permissions(role)
            for role in store.roles_for_user(org, reviewer)
        ),
        "Administrator required",
    )
    reference = local_upgrade.checksum(review["current_access"])
    require(
        reference == local_upgrade.checksum(current),
        "Reconcile current users and grants",
    )
    ledger = Ledger.default()
    for bucket in (sessions.STORE, delegation.STORE):
        for key in ledger.kv_load_all(bucket):
            ledger.kv_delete(bucket, key)
        require(not ledger.kv_load_all(bucket), "Session invalidation failed")
    cutoff = int(time.time())
    with provisioning.connection() as db:
        db.execute(
            "UPDATE scim_users SET cutoff=?, revision=revision+1 WHERE org_id=? AND cutoff<?",
            (cutoff, org, cutoff),
        )
    require(
        reference == local_upgrade.checksum(inventory(org)),
        "Access changed during review",
    )
    receipt = dict(
        record,
        reviewer=reviewer,
        approved_at=cutoff,
        inventory_sha256=reference,
        status="approved",
    )
    ledger.emit("local.rollback_review", receipt)
    state["review"] = receipt
    local_upgrade.save(args.root, state)
    print(json.dumps({"status": "approved", "generation": record["generation"]}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    offline = parser.add_mutually_exclusive_group()
    offline.add_argument("--inventory-output", type=Path)
    offline.add_argument(
        "--review", type=Path, help="Read a fresh administrator token from stdin"
    )
    args = parser.parse_args()
    config = settings(args.root, args.issuer)
    if not local_doctor.validate(config):
        parser.error("Check private data permissions, issuer URL and certificate")
    secrets = {
        key: os.environ[key]
        for key in (
            "PRAMANYX_SECRET_KEY",
            "PRAMANYX_SCIM_TOKEN",
            "PRAMANYX_LAKE_PYTHON",
        )
        if os.environ.get(key)
    }
    node = shutil.which("node")
    if not node or not Path(node).is_absolute():
        parser.error("Supply a trusted Node installation in PATH for report validation")
    os.environ.clear()
    os.environ.update(
        config,
        **secrets,
        HOME=str(args.root / "home"),
        PATH=os.defpath,
        PRAMANYX_NODE_BIN=node,
        REQUESTS_CA_BUNDLE=config["SSL_CERT_FILE"],
        OLLAMA_BASE_URL="http://127.0.0.1:1/v1",
    )
    os.umask(0o077)
    home = args.root / "home"
    home.mkdir(mode=0o700, exist_ok=True)
    if home.resolve() != home or home.stat().st_mode & 0o077:
        parser.error("Check the pilot home directory")
    os.chdir(args.root)
    sys.dont_write_bytecode = True
    with (
        local_upgrade.locked(
            args.root, shared=not (args.review or args.inventory_output)
        ) as root,
        tempfile.TemporaryDirectory(dir=args.root, prefix=".runtime-") as runtime,
    ):
        state = local_upgrade.load(root, reviewing=bool(args.review))
        if (
            "review" in state or args.inventory_output
        ) and "PRAMANYX_SCIM_TOKEN" not in secrets:
            parser.error(
                "A managed directory is required for rollback review and subsequent starts"
            )
        release = Path(state["active"]["release"])
        check_payload(release, args.manifest_sha256)
        # Older stores resolve data/ against __file__ even with a state override.
        # Keep package-relative and CWD-relative paths on one managed volume.
        stage = Path(runtime)
        (stage / "data").symlink_to(args.root / "data", target_is_directory=True)
        stage_package(release, stage)
        sys.path.insert(0, str(stage))
        if args.review or args.inventory_output:
            from pramanyx.org.context import using_org

            with using_org("default"):
                access_review(args, state)
            return
        import uvicorn
        from pramanyx import api

        if Path(api.__file__).resolve() != stage / "pramanyx/api.py":
            raise ValueError("Unexpected API source")
        uvicorn.run(
            api.app,
            host="127.0.0.1",
            port=18381,
            proxy_headers=False,
            access_log=False,
            timeout_graceful_shutdown=4,
        )


if __name__ == "__main__":
    main()

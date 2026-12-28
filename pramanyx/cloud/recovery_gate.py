"""Offline access reconciliation after a hosted state restore.

The local generation is excluded from backup. A fresh disk is bound once.
Restores require approval. Never use a snapshot's own roster as the reference.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from pramanyx.db.paths import state_dir

MARKER = ".hosted-recovery"
BLOCKED = "Hosted restore requires administrator reconciliation before startup."


def _volume():
    # The AWS launcher supplies the independently checked EBS ID. Non-EBS
    # installations without this identity still use the offline restore gate.
    value = os.getenv("PRAMANYX_STATE_VOLUME_ID")
    if value is None:
        return {}
    if not re.fullmatch(r"vol-[0-9a-f]{8}(?:[0-9a-f]{9})?", value):
        raise RuntimeError(BLOCKED)
    return {"volume": value}


def _read(root: Path):
    path = root / MARKER
    if path.is_symlink():
        raise RuntimeError(BLOCKED)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("generation"), str)
        or len(data["generation"]) != 48
        or type(data.get("started")) is not int
        or data["started"] <= 0
        or data.get("status") not in ("bound", "restoring", "pending", "approved")
        or ("volume" in data and not isinstance(data["volume"], str))
    ):
        raise RuntimeError(BLOCKED)
    return data


def _write(root, record):
    with tempfile.NamedTemporaryFile(dir=root, mode="w", delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(record, f)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, root / MARKER)
        finally:
            temp.unlink(missing_ok=True)
    fd = os.open(root, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def _exclusive(root):
    # Hosted installations use a local POSIX volume. Lock its stable directory
    # descriptor because the recovery record itself gets atomically replaced.
    import fcntl

    fd = os.open(root, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def requires_review(root: Path, manifest: dict):
    """After confirmation, before any state is swapped. An interrupted restore stays closed."""
    if any(Path(key).parts[:1] == (MARKER,) for key in manifest["sources"]):
        raise RuntimeError("A backup cannot supply its own recovery approval.")
    return (
        os.getenv("PRAMANYX_HOSTED") == "1"
        or (root / ".cloud-organization").exists()
        or ".cloud-organization" in manifest["sources"]
        or _read(root) is not None
    )


def begin(root: Path, manifest: dict):
    """Called under the volume lock by the offline restore operation."""
    if not requires_review(root, manifest):
        return None
    volume = _volume()
    if not volume and "volume" in (_read(root) or {}):
        raise RuntimeError(BLOCKED)
    record = {
        **volume,
        "generation": secrets.token_hex(24),
        "started": int(time.time()),
        "status": "restoring",
    }
    _write(root, record)
    return record


def staged(root, record):
    if record:
        if _read(root) != record:
            raise RuntimeError(BLOCKED)
        _write(root, {**record, "status": "pending", "started": int(time.time())})


@contextmanager
def restore_lock(root, manifest):
    if requires_review(root, manifest):
        with _exclusive(root):
            yield
    else:
        yield


def quarantine_snapshot():
    """For an externally restored volume/database pair, before any process starts."""
    from pramanyx.cloud import boundary
    from pramanyx.db.serving import serving_pid
    from pramanyx.security import authz

    authz.check_deployment_org()
    if not boundary.hosted() or serving_pid():
        raise PermissionError("Stop the hosted API before quarantining a snapshot.")
    root = state_dir()
    with _exclusive(root):
        current = _read(root)
        if current and (
            current["status"] == "restoring"
            or (
                current["status"] == "pending"
                and current.get("volume") == _volume().get("volume")
            )
        ):
            raise RuntimeError(BLOCKED)
        record = begin(root, {"sources": {}})
        boundary.verify_installation()
        staged(root, record)


def generation():
    if os.getenv("PRAMANYX_HOSTED") != "1":
        return ""
    record = _read(state_dir())
    return record["generation"] if record else ""


def check_startup(*, initializing=False):
    root = state_dir()
    record = _read(root)
    volume = _volume()
    if not record:
        if volume and not (
            initializing and not (root / ".cloud-organization").exists()
        ):
            raise RuntimeError(BLOCKED)
        return
    if os.getenv("PRAMANYX_HOSTED") != "1" or record.get("volume") != volume.get(
        "volume"
    ):
        raise RuntimeError(BLOCKED)
    if record["status"] == "bound" and volume:
        return  # The installation and ledger must also match in boundary.bind().
    if (
        record["status"] != "approved"
        or not record.get("reviewer")
        or record.get("org") != os.getenv("PRAMANYX_DEPLOYMENT_ORG")
    ):
        raise RuntimeError(BLOCKED)


def verify_receipt(root, ledger, *, fresh=False):
    receipt = ledger.kv_get("cloud_install", "approved_recovery")
    record = _read(root)
    volume = _volume()
    if not record and not receipt and not volume:
        if ledger.kv_get("cloud_install", "initial_volume"):
            raise RuntimeError(BLOCKED)
        return
    if fresh and volume and not record and not receipt:
        # Only a matching unfinished installation can resume a disk write.
        # An existing deployment with missing evidence still needs review.
        with _exclusive(root):
            initial = ledger.kv_get("cloud_install", "initial_volume")
            record = initial or {
                **volume,
                "status": "bound",
                "started": int(time.time()),
                "generation": secrets.token_hex(24),
            }
            if (_read(root) or not isinstance(record, dict)
                    or record.get("volume") != volume["volume"]
                    or record.get("status") != "bound"):
                raise RuntimeError(BLOCKED)
            if initial is None and not ledger.kv_put_if_absent(
                "cloud_install", "initial_volume", record
            ):
                raise RuntimeError(BLOCKED)
            _write(root, record)
            record = _read(root)
    if not record or record.get("volume") != volume.get("volume"):
        raise RuntimeError(BLOCKED)
    if record["status"] == "bound":
        if (
            not volume
            or receipt
            or ledger.kv_get("cloud_install", "initial_volume") != record
        ):
            raise RuntimeError(BLOCKED)
        return
    if (
        not isinstance(receipt, dict)
        or set(receipt)
        != {"generation", "org", "reviewer", "approved_at", "inventory_sha256", *volume}
        or record.get("status") != "approved"
        or any(record.get(key) != value for key, value in receipt.items())
    ):
        raise RuntimeError(BLOCKED)


def check_issued(issued):
    if os.getenv("PRAMANYX_HOSTED") == "1":
        record = _read(state_dir())
        if record and record["status"] != "bound" and issued <= record["started"]:
            raise PermissionError("Sign in again after recovery.")


def inventory(org):
    """Compare effective assignments and membership, ignoring timestamps of ordinary grants."""
    from pramanyx.identity import provisioning
    from pramanyx.metastore.store import list_grants
    from pramanyx.org.context import using_org
    from pramanyx.rbac import directory, groups, offboarding, store
    from pramanyx.security.service_principals import list_principals
    from pramanyx.workspace.store import list_workspaces

    with using_org(org), provisioning.connection() as db:
        users = db.execute(
            "SELECT email,active,subject FROM scim_users WHERE org_id=? AND deleted=0 ORDER BY email",
            (org,),
        )
        return {
            "org": org,
            "directory": [[r["email"], bool(r["active"]), r["subject"]] for r in users],
            "people": sorted(
                [p.email, p.team, p.manager] for p in directory.people(org)
            ),
            "departures": sorted(
                [r["person"], r["successor"]] for r in offboarding.history()
            ),
            "roles": sorted([r.user_id, r.role] for r in store.list_assignments(org)),
            "groups": {
                g.id: sorted(groups.list_members(org, g.id))
                for g in groups.list_groups(org)
            },
            "services": {
                row["name"]: {
                    k: row.get(k)
                    for k in (
                        "active",
                        "connections",
                        "areas",
                        "entities",
                        "actions",
                        "created_at",
                        "rotated_at",
                    )
                }
                for row in list_principals(org)
            },
            "grants": sorted(
                [g.principal, g.securable, g.privilege, g.source]
                for g in list_grants(org)
            ),
            "workspaces": {w.id: sorted(w.connection_ids) for w in list_workspaces()},
        }


def approve(review, token):
    from pramanyx.org.context import using_org

    with _exclusive(state_dir()), using_org(os.environ["PRAMANYX_DEPLOYMENT_ORG"]):
        _approve(review, token)


def _approve(review, token):
    from pramanyx.cloud import boundary
    from pramanyx.db.serving import serving_pid
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.rbac import Permission, offboarding, store
    from pramanyx.rbac.roles import role_permissions
    from pramanyx.security import authz, oidc

    authz.check_deployment_org()
    root = state_dir()
    record = _read(root)
    org = os.environ["PRAMANYX_DEPLOYMENT_ORG"]
    if (
        not boundary.hosted()
        or serving_pid()
        or not record
        or record["status"] != "pending"
        or record.get("volume") != _volume().get("volume")
        or review.get("generation") != record["generation"]
    ):
        raise PermissionError(
            "A stopped hosted installation and its current pending review are required."
        )
    boundary.verify_installation()
    claims = oidc.verify(token)
    now = int(time.time())
    if (
        type(claims.get("iat")) is not int
        or not max(record["started"] + 1, now - 300) <= claims["iat"] <= now
    ):
        raise PermissionError("Sign in again after restore.")
    from pramanyx.identity.provisioning import email_key

    reviewer = email_key(claims.get("email"))
    expected = [reviewer, True, oidc.issuer() + "\n" + str(claims.get("sub") or "")]
    if (
        reviewer != review.get("reviewer")
        or expected not in inventory(org)["directory"]
    ):
        raise PermissionError(
            "The administrator must have an active, previously bound identity."
        )
    actor = oidc.principal_of(claims)
    if (
        actor.org_id != org
        or offboarding.disabled(org, actor.user_id)
        or actor.user_id != review.get("reviewer")
        or not any(
            Permission.ADMIN_MANAGE_ORG in role_permissions(role)
            for role in store.roles_for_user(org, actor.user_id)
        )
    ):
        raise PermissionError(
            "An explicitly assigned organization administrator must review access."
        )
    reference = json.dumps(review["current_access"], sort_keys=True)
    if reference != json.dumps(inventory(org), sort_keys=True):
        raise PermissionError(
            "Current access differs from the restored directory or grants. Keep the service offline."
        )
    receipt = {
        **_volume(),
        "org": org,
        "reviewer": actor.user_id,
        "approved_at": now,
        "generation": record["generation"],
        "inventory_sha256": hashlib.sha256(reference.encode()).hexdigest(),
    }
    ledger = Ledger.default()
    if (
        _read(root) != record
        or serving_pid()
        or reference != json.dumps(inventory(org), sort_keys=True)
    ):
        raise RuntimeError("Recovery state changed during approval.")
    ledger.emit("cloud.recovery_review", receipt)
    ledger.kv_put("cloud_install", "approved_recovery", receipt)
    _write(root, {**record, **receipt, "status": "approved"})


def main():
    import argparse
    import getpass

    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--quarantine-snapshot",
        action="store_true",
        help="Fence a stopped, externally restored hosted volume and database",
    )
    actions.add_argument(
        "--approve",
        type=Path,
        help="Admin-reviewed JSON from an independent current inventory",
    )
    args = parser.parse_args()
    if args.quarantine_snapshot:
        quarantine_snapshot()
    record = _read(state_dir())
    if not record or record["status"] != "pending":
        raise SystemExit("No pending hosted review.")
    if args.approve:
        approve(
            json.loads(args.approve.read_text()),
            getpass.getpass("Fresh administrator ID token: "),
        )
        print("Recovery approved. Start the service and sign in again.")
    else:
        print("Pending recovery generation", record["generation"])


if __name__ == "__main__":
    main()

"""Installation isolation. A hosted stack owns one volume, ledger and issuer."""

import hashlib
import json
import os
import tempfile
from contextlib import suppress

from pramanyx.db.paths import state_dir


def hosted():
    return os.getenv("PRAMANYX_HOSTED") == "1"


def bind():
    from pramanyx.cloud.recovery_gate import check_startup

    check_startup(initializing=True)
    verify_installation(initialize=True)


def verify_installation(*, initialize=False):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.security import oidc

    root = state_dir()
    marker = root / ".cloud-organization"
    if not initialize and (not hosted() or not marker.is_file()):
        raise RuntimeError("Missing hosted installation binding.")
    if not hosted():
        if marker.exists():
            raise RuntimeError(
                "This volume belongs to a hosted organization. Start with its hosted configuration."
            )
        return
    if not oidc.hosted():
        raise RuntimeError("Hosted deployments require an HTTPS sign-in callback.")
    oidc.hosted_urls()
    org = os.getenv("PRAMANYX_DEPLOYMENT_ORG")
    if (
        not org
        or not os.getenv("PRAMANYX_STATE_DIR")
        or not os.getenv("PRAMANYX_SECRET_KEY")
    ):
        raise RuntimeError(
            "Hosted installations require a dedicated state directory, deployment organization and vault key."
        )
    from cryptography.fernet import Fernet

    Fernet(os.environ["PRAMANYX_SECRET_KEY"].encode())
    digest = hashlib.sha256(
        json.dumps(
            [oidc.issuer(), oidc.audience(), os.getenv("PRAMANYX_OIDC_ORG_CLAIM"), org]
        ).encode()
    ).hexdigest()
    root.mkdir(parents=True, exist_ok=True)
    if marker.is_symlink() or (marker.exists() and marker.read_text() != digest):
        raise RuntimeError("Volume belongs to a different deployment.")
    ledger = Ledger.default()
    from pramanyx.cloud import recovery_gate

    # A crash between the ledger claim and the two disk markers must be
    # resumable only for the same deployment on the same first mount.
    volume = os.getenv("PRAMANYX_STATE_VOLUME_ID")
    claim = {"registering": digest, "volume": volume}
    first_mount = initialize and volume and not marker.exists()
    if initialize:
        ledger.kv_put_if_absent(
            "cloud_install", "organization", claim if first_mount else digest
        )
    owner = ledger.kv_get("cloud_install", "organization")
    registering = bool(first_mount and owner == claim)
    if owner != digest and not registering:
        raise RuntimeError("Database belongs to a different deployment.")
    if initialize:
        recovery_gate.verify_receipt(root, ledger, fresh=registering)
        if registering:
            ledger.kv_replace_if("cloud_install", "organization", claim, digest)
            if ledger.kv_get("cloud_install", "organization") != digest:
                raise RuntimeError("Volume registration conflict.")
    if not marker.exists():
        with tempfile.NamedTemporaryFile(dir=root) as tmp:
            tmp.write(digest.encode())
            tmp.flush()
            os.fsync(tmp.fileno())
            # A concurrent startup may register first. Always verify the winning marker.
            with suppress(FileExistsError):
                os.link(tmp.name, marker)
    if marker.is_symlink() or marker.read_text() != digest:
        raise RuntimeError("Volume registration conflict.")

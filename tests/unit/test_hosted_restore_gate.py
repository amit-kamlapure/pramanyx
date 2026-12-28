"""Hosted restore admission and credential invalidation, isolated from installed data."""

import json
import time

import pytest

from pramanyx.cloud import recovery_gate as gate
from pramanyx.db import backups
from pramanyx.security import delegation, sessions
from pramanyx.security.authz import Principal


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("PRAMANYX_DEPLOYMENT_ORG", "example")
    monkeypatch.setenv("PRAMANYX_HOSTED", "1")
    return tmp_path


def test_quarantine_precedes_swap_and_is_not_backed_up(root):
    gate.check_startup()
    entry = gate.begin(root, {"sources": {}})
    with pytest.raises(RuntimeError, match="reconciliation"):
        gate.check_startup()
    gate.staged(root, entry)
    with pytest.raises(RuntimeError):
        gate.check_startup()
    sources, excluded = backups.scan(root)
    assert not sources and gate.MARKER in {e["path"] for e in excluded}
    with pytest.raises(RuntimeError):
        gate.begin(root, {"sources": {gate.MARKER: {}}})
    with pytest.raises(RuntimeError):
        gate.staged(root, entry)


def test_new_restore_invalidates_prior_approvals_and_credentials(root, monkeypatch):
    class Memory:
        def __init__(self):
            self.rows = {}

        def kv_get(self, key, name):
            return self.rows.get((key, name))

        def kv_put(self, key, name, value):
            self.rows[key, name] = value

    ledger = Memory()
    monkeypatch.setattr(sessions, "_ledger", lambda: ledger)
    monkeypatch.setattr(delegation, "_ledger", lambda: ledger)
    monkeypatch.setattr("pramanyx.identity.provisioning.allowed", lambda *a: True)
    user = Principal(user_id="a@example.invalid", org_id="example")
    for _ in range(2):
        cookie = sessions.mint(user)[0]
        delegated = delegation.mint(user.user_id, user.org_id)[0]
        assert sessions.resolve(cookie) and delegation.resolve(delegated)
        gate.staged(root, gate.begin(root, {"sources": {}}))
        data = gate._read(root)
        with pytest.raises(PermissionError):
            gate.check_issued(data["started"])
        gate.check_issued(data["started"] + 1)
        receipt = {
            "generation": data["generation"],
            "org": "example",
            "reviewer": user.user_id,
            "approved_at": int(time.time()),
            "inventory_sha256": "1" * 64,
        }
        gate._write(root, {**data, **receipt, "status": "approved"})
        with pytest.raises(RuntimeError):
            gate.verify_receipt(root, ledger)
        ledger.kv_put("cloud_install", "approved_recovery", receipt)
        gate.verify_receipt(root, ledger)
        gate.check_startup()
        assert (
            sessions.resolve(cookie) is None and delegation.resolve(delegated) is None
        )
    (root / gate.MARKER).unlink()
    with pytest.raises(RuntimeError):
        gate.verify_receipt(root, ledger)


@pytest.mark.parametrize(
    "bad", [[], {}, {"status": "approved"}, {"started": 5, "generation": "x"}]
)
def test_incomplete_record_never_admits_startup(root, bad):
    (root / gate.MARKER).write_text(json.dumps(bad))
    with pytest.raises(RuntimeError):
        gate.check_startup()


def test_local_restore_stays_local(root, monkeypatch):
    monkeypatch.delenv("PRAMANYX_HOSTED")
    assert gate.begin(root, {"sources": {}}) is None
    assert not (root / gate.MARKER).exists()
    assert gate.begin(root, {"sources": {".cloud-organization": {}}})
    with pytest.raises(RuntimeError):
        gate.check_startup()


class VolumeLedger:
    def __init__(self):
        self.rows = {}

    def kv_get(self, store, key):
        return self.rows.get((store, key))

    def kv_put_if_absent(self, store, key, value):
        if (store, key) in self.rows:
            return False
        self.rows[store, key] = value
        return True


VOLUME = "PRAMANYX_STATE_VOLUME_ID"


@pytest.mark.parametrize("interrupted", ["after_claim", "before_disk", "before_finalize"])
def test_first_mount_resumes_only_with_matching_identity(root, monkeypatch, interrupted):
    from cryptography.fernet import Fernet

    from pramanyx.cloud import boundary
    from pramanyx.kernel.ledger import Ledger

    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_WEB_URL", "https://app.invalid")
    monkeypatch.setenv("PRAMANYX_OIDC_ISSUER", "https://id.invalid")
    monkeypatch.setenv("PRAMANYX_OIDC_REDIRECT_URI", "https://app.invalid/auth/oidc/callback")
    monkeypatch.setenv(VOLUME, "vol-01234567")
    path = root / "test.db"
    ledger = Ledger(path)
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: ledger))

    def interrupt(*args, **kwargs):
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        if interrupted == "after_claim":
            patch.setattr(gate, "verify_receipt", interrupt)
        elif interrupted == "before_disk":
            patch.setattr(gate, "_write", interrupt)
        else:
            patch.setattr(ledger, "kv_replace_if", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            boundary.bind()

    ledger = Ledger(path)
    initial = ledger.kv_get("cloud_install", "initial_volume")
    for key, other in [(VOLUME, "vol-aaaaaaaa"), ("PRAMANYX_DEPLOYMENT_ORG", "other")]:
        with monkeypatch.context() as patch:
            patch.setenv(key, other)
            with pytest.raises(RuntimeError):
                boundary.bind()
    boundary.bind()
    boundary.bind()
    boundary.verify_installation()
    assert gate._read(root)["status"] == "bound"
    if initial:
        assert gate._read(root) == initial
    (root / gate.MARKER).unlink()
    with pytest.raises(RuntimeError, match="reconciliation"):
        boundary.bind()


def test_first_mount_is_not_a_recovery_approval(root, monkeypatch):
    monkeypatch.setenv(VOLUME, "vol-0123456789abcdef0")
    ledger = VolumeLedger()
    with pytest.raises(RuntimeError):
        gate.check_startup()
    gate.check_startup(initializing=True)
    gate.verify_receipt(root, ledger, fresh=True)
    first = gate._read(root)
    assert first["status"] == "bound"
    assert "reviewer" not in first
    gate.check_issued(first["started"])
    gate.check_startup()
    gate.verify_receipt(root, ledger)
    assert first == gate._read(root)
    with pytest.raises(RuntimeError):
        gate.verify_receipt(root, VolumeLedger())
    monkeypatch.setenv(VOLUME, "vol-12345678")
    with pytest.raises(RuntimeError):
        gate.check_startup(initializing=True)
    with pytest.raises(RuntimeError):
        gate.verify_receipt(root, ledger)
    monkeypatch.delenv(VOLUME)
    with pytest.raises(RuntimeError):
        gate.check_startup()
    with pytest.raises(RuntimeError):
        gate.begin(root, {"sources": {}})
    assert first == gate._read(root)


def test_existing_installation_cannot_silently_adopt_a_volume(root, monkeypatch):
    ledger = VolumeLedger()
    monkeypatch.setenv(VOLUME, "vol-01234567")
    with pytest.raises(RuntimeError):
        gate.verify_receipt(root, ledger)
    (root / ".cloud-organization").write_text("preexisting")
    with pytest.raises(RuntimeError):
        gate.check_startup(initializing=True)
    assert not ledger.rows and gate._read(root) is None


@pytest.mark.parametrize("invalid", ["", "vol-x", "vol-12345678\n", "vol-123456789"])
def test_bad_volume_id_refused_before_registration(root, monkeypatch, invalid):
    monkeypatch.setenv(VOLUME, invalid)
    with pytest.raises(RuntimeError):
        gate.check_startup(initializing=True)
    assert gate._read(root) is None


def test_approval_cannot_follow_another_mount(root, monkeypatch):
    ledger = VolumeLedger()
    monkeypatch.setenv(VOLUME, "vol-aaaaaaaa")
    gate.verify_receipt(root, ledger, fresh=True)
    initial = gate._read(root)
    monkeypatch.setenv(VOLUME, "vol-bbbbbbbb")
    entry = gate.begin(root, {"sources": {}})
    gate.staged(root, entry)
    assert entry["generation"] != initial["generation"]
    receipt = {
        "generation": entry["generation"],
        "org": "example",
        "reviewer": "admin",
        "approved_at": int(time.time()),
        "inventory_sha256": "1" * 64,
    }
    gate._write(root, {**entry, **receipt, "status": "approved"})
    ledger.rows["cloud_install", "approved_recovery"] = receipt
    with pytest.raises(RuntimeError):
        gate.verify_receipt(root, ledger)
    receipt["volume"] = entry["volume"]
    gate.verify_receipt(root, ledger)
    gate.check_startup()
    monkeypatch.setenv(VOLUME, "vol-aaaaaaaa")
    with pytest.raises(RuntimeError):
        gate.check_startup()
    gate._write(root, initial)
    with pytest.raises(RuntimeError):
        gate.verify_receipt(root, ledger)

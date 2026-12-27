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

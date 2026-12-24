"""Concurrent first audit writes must all survive schema initialization."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from pramanyx.org.context import using_org
from pramanyx.security import audit


@pytest.mark.parametrize("iteration", range(10))
def test_cold_audit_preserves_all_writes(tmp_path, monkeypatch, iteration):
    monkeypatch.delenv("PRAMANYX_DB_URL", raising=False)
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / f"audit{iteration}.db")
    start = Barrier(12, timeout=10)

    def write(i):
        with using_org(f"test-{i % 2}"):
            start.wait()
            return audit.AuditLogger.log(connection_id="orders", sql=f"SELECT {i}")

    with ThreadPoolExecutor(max_workers=start.parties) as pool:
        ids = list(pool.map(write, range(start.parties)))
    for i in (0, 1):
        rows = audit.AuditLogger.recent(org_id=f"test-{i}")
        assert sorted(r["id"] for r in rows) == sorted(ids[i::2])

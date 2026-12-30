"""No process limit changes during tests."""
import pytest

from pramanyx.db.serving import ensure_file_capacity


@pytest.mark.parametrize("soft,hard,target", [(256, 1024, 1024), (256, -1, 2048),
                                               (4096, 8192, None), (256, 256, None), (-1, -1, None)])
def test_serving_limit(monkeypatch, soft, hard, target):
    resource = pytest.importorskip("resource")
    changes = []
    monkeypatch.setattr(resource, "getrlimit", lambda _: (soft, hard))
    monkeypatch.setattr(resource, "RLIM_INFINITY", -1)
    monkeypatch.setattr(resource, "setrlimit", lambda kind, pair: changes.append((kind, pair)))
    ensure_file_capacity()
    assert changes == ([] if target is None else [(resource.RLIMIT_NOFILE, (target, hard))])

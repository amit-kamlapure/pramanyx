"""Fast checks of the signed-load drill's pass criteria. No product imports or stores."""
from copy import deepcopy

import pytest

from scripts.benchmark_signed_load import check_recovery, distribution


def test_nearest_rank():
    assert distribution(range(20, 0, -1)) == dict(count=20, p50_ms=10, p95_ms=19, p99_ms=20)


def test_only_exact_resume_on_another_worker_passes():
    first = dict(worker="a", samples=[dict(value="73", attempt=1, at=1)])
    complete = dict(worker="b", attempt=2, charged=3, grant=dict(reads=2),
                    events=[dict(status="Draining"), dict(status="Retrying")],
                    samples=[*deepcopy(first["samples"]), dict(value="73", attempt=2, at=18)])
    check_recovery(first, complete, 73)
    for change in (
        dict(worker="a"), dict(charged=4), dict(grant=dict(reads=3)), dict(events=[]),
        dict(samples=complete["samples"] * 2),
        dict(samples=[dict(value="73", attempt=1, at=2), complete["samples"][1]]),
        dict(samples=[first["samples"][0], dict(attempt=2, value="30")]),
    ):
        with pytest.raises(AssertionError):
            check_recovery(first, {**complete, **change}, 73)


def test_launcher_discards_inherited_state(monkeypatch):
    from subprocess import CompletedProcess

    from scripts import benchmark_signed_load as drill

    monkeypatch.setenv("PRAMANYX_DB_URL", "unused")
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", "unused")
    monkeypatch.setenv("PRAMANYX_HOME", "unused")
    roots = []

    def inspect(cmd, *, cwd, env, timeout):
        roots.append(cwd)
        assert env["PRAMANYX_SKIP_DOTENV"] == env["PRAMANYX_DISABLE_SCHEDULERS"] == "1"
        assert "PRAMANYX_DB_URL" not in env and "PRAMANYX_SYSTEM_DB" not in env
        assert env["PRAMANYX_HOME"] == str(cwd / "home")
        assert env["PRAMANYX_STATE_DIR"] == str(cwd / "data")
        assert (cwd / "pramanyx/api.py").is_file() and not any((cwd / "data").iterdir())
        assert timeout == 100
        return CompletedProcess(cmd, 1)

    monkeypatch.setattr(drill.subprocess, "run", inspect)
    assert drill.run() == 1
    assert not roots[0].exists()


@pytest.mark.parametrize("seconds", [31, 301])
def test_duration_rejected_before_launch(seconds):
    from scripts.benchmark_signed_load import run
    with pytest.raises(ValueError):
        run(seconds)

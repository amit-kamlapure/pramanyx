"""The Slack supervisor's log is cut over, and the launchers tell the API where its web app is (2026-12-08).

One install's ``supervisor.log`` had grown to 8 MB and 50,000 lines in ten weeks — never cut, 37,000 of them one
refusal repeated. And no launcher set ``PRAMANYX_WEB_URL``, so every link back into the app was left off the daily
Slack report, the alerts and the exports.
"""
from __future__ import annotations

from pathlib import Path

from pramanyx.slackbots.managed import ManagedSupervisor, rotate_log


def test_a_log_past_its_size_is_cut_over_and_the_older_pieces_shift(tmp_path: Path):
    log = tmp_path / "supervisor.log"
    log.write_text("x" * 50 + "\n")
    assert rotate_log(log, max_bytes=1000) is False            # small: left alone
    assert not (tmp_path / "supervisor.log.1").exists()

    log.write_text("first\n" * 300)
    assert rotate_log(log, max_bytes=1000, keep=2) is True
    assert (tmp_path / "supervisor.log.1").read_text().startswith("first\n")
    assert "log cut over" in log.read_text() and "first" not in log.read_text()

    log.write_text("second\n" * 300)
    assert rotate_log(log, max_bytes=1000, keep=2) is True
    assert (tmp_path / "supervisor.log.1").read_text().startswith("second\n")
    assert (tmp_path / "supervisor.log.2").read_text().startswith("first\n")

    log.write_text("third\n" * 300)
    rotate_log(log, max_bytes=1000, keep=2)
    assert (tmp_path / "supervisor.log.2").read_text().startswith("second\n")   # "first" is the piece dropped
    assert not (tmp_path / "supervisor.log.3").exists()


def test_a_child_holding_the_log_open_keeps_writing_to_the_cut_file(tmp_path: Path):
    """Copy-then-truncate, never rename: the running child's handle is on THIS file, opened for append."""
    log = tmp_path / "supervisor.log"
    with open(log, "a", encoding="utf-8") as child:
        child.write("before\n" * 300)
        child.flush()
        assert rotate_log(log, max_bytes=1000) is True
        child.write("after the cut\n")
        child.flush()
    assert "after the cut" in log.read_text()
    assert log.stat().st_size < 1000
    assert "before" in (tmp_path / "supervisor.log.1").read_text()


def test_a_log_that_cannot_be_cut_never_stops_the_supervisor(tmp_path: Path):
    assert rotate_log(tmp_path / "no-such.log") is False
    assert rotate_log(tmp_path) is False                        # a directory: refused quietly


def test_the_log_is_cut_when_the_child_is_started(tmp_path: Path, monkeypatch):
    log = tmp_path / "supervisor.log"
    log.write_text("old\n" * 2000)
    monkeypatch.setattr("pramanyx.slackbots.managed.LOG_MAX_BYTES", 1000)
    host = ManagedSupervisor(api_url="http://127.0.0.1:8000", runtime_key="k", cwd=tmp_path, log_path=log)
    proc = host._real_spawn(["true"], tmp_path, {})
    proc.wait(timeout=10)
    assert (tmp_path / "supervisor.log.1").read_text().startswith("old\n")
    assert "supervisor started" in log.read_text() and "old\n" not in log.read_text()


def test_the_child_is_told_where_the_web_app_is_when_the_api_knows(monkeypatch, tmp_path: Path):
    host = ManagedSupervisor(api_url="http://127.0.0.1:8000", runtime_key="k", cwd=tmp_path)
    monkeypatch.delenv("PRAMANYX_WEB_URL", raising=False)
    assert "PRAMANYX_WEB_URL" not in host.env()
    monkeypatch.setenv("PRAMANYX_WEB_URL", "http://localhost:3000")
    assert host.env()["PRAMANYX_WEB_URL"] == "http://localhost:3000"


def test_pramanyx_up_tells_the_api_where_its_web_app_is(monkeypatch):
    from pramanyx.cli import _api_env
    monkeypatch.delenv("PRAMANYX_WEB_URL", raising=False)
    assert _api_env(3000)["PRAMANYX_WEB_URL"] == "http://localhost:3000"
    assert _api_env(3456)["PRAMANYX_WEB_URL"] == "http://localhost:3456"
    assert "PRAMANYX_WEB_URL" not in _api_env(None)             # the API alone: nothing is guessed
    monkeypatch.setenv("PRAMANYX_WEB_URL", "https://pramanyx.example.com")
    assert _api_env(3000)["PRAMANYX_WEB_URL"] == "https://pramanyx.example.com"   # a person's own is kept

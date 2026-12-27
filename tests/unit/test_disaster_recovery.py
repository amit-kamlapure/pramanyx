"""Cold recovery into an empty state directory, with schedulers stopped."""

import sqlite3
from contextlib import closing

import pytest

from pramanyx.db import backups, recovery


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "state"
    root.mkdir()
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(root))
    monkeypatch.setenv(backups.FREE_FLOOR_ENV, "1")
    return root


@pytest.fixture
def staged(state):
    source = state.parent / "source"
    source.mkdir()
    (source / "uploads").mkdir()
    (source / "uploads/total.csv").write_text("total\n42\n")
    with closing(sqlite3.connect(source / "system.db")) as db:
        db.execute("CREATE TABLE session_events (id INTEGER)")
        db.execute("INSERT INTO session_events VALUES (42)")
        db.commit()
    point = backups.take(root=source)
    assert point.status == "taken"
    backups.backups_dir(source).rename(backups.backups_dir(state))
    return point.stamp


def test_empty_target_does_not_displace_the_only_usable_point(state, staged):
    result = backups.restore(staged, confirm=lambda plan: True)
    assert result.status == "restored", result.reason
    with closing(sqlite3.connect(state / "system.db")) as db:
        assert db.execute("SELECT * FROM session_events").fetchall() == [(42,)]
    # Scheduled recovery checks always inspect the newest point.
    latest = backups.list_backups()[0]
    assert "digest" in recovery._describe(latest), recovery._describe(latest)
    assert latest.name == staged
    assert not result.before_restore
    assert not result.kept  # The target had no session_events to carry over.


def test_empty_point_cannot_replace_populated_state(state):
    empty = backups.take(force=True)
    assert empty.status == "taken"
    saved = state / "retained.txt"
    saved.write_text("retained")
    result = backups.restore(empty.stamp, confirm=lambda plan: pytest.fail("offered an empty restore"))
    assert result.status == "refused"
    assert saved.read_text() == "retained"
    assert len(backups.list_backups()) == 1


def test_cli_keeps_a_rollback_point_when_destination_has_state(state, monkeypatch):
    from click.testing import CliRunner

    from pramanyx.cli import cli

    monkeypatch.setenv("PRAMANYX_SKIP_DOTENV", "1")
    saved = state / "retained.txt"
    saved.write_text("then")
    point = backups.take()
    assert point.status == "taken"
    saved.write_text("now")
    result = CliRunner().invoke(cli, ["restore", point.stamp], input="y\n")
    assert result.exit_code == 0, result.output
    assert saved.read_text() == "then"
    [rollback] = [b for b in backups.list_backups() if b.label == backups.BEFORE_RESTORE]
    assert (rollback.folder / "files/retained.txt").read_text() == "now"


def test_failed_in_place_check_on_empty_disk_leaves_the_point_retryable(state, staged, monkeypatch):
    check = backups._check_store

    def fail_in_place(path, entry, skip):
        assert "session_events" not in skip
        if path.parent == state:
            return ["simulated failure"]
        return check(path, entry, skip)

    with monkeypatch.context() as patch:
        patch.setattr(backups, "_check_store", fail_in_place)
        failed = backups.restore(staged, confirm=lambda plan: True)
    assert failed.status == "failed" and "simulated failure" in failed.reason
    assert not failed.before_restore and "None" not in failed.reason
    assert not (state / "system.db").exists()
    assert not (state / "uploads/total.csv").exists()
    again = backups.restore(staged, confirm=lambda plan: True)
    assert again.status == "restored" and not again.before_restore
    assert (state / "uploads/total.csv").read_text() == "total\n42\n"

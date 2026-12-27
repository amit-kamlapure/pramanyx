"""Rollback leaves valid accounting and ledger history intact."""

import pytest
from fastapi import HTTPException
from pramanyx.cloud import releases
from pramanyx.kernel.ledger import Ledger
from scripts import release_baseline


def test_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(releases, "state_dir", lambda: tmp_path)
    ledger = Ledger.default()
    ledger.emit("connection.checked", {"ok": True}, conn_id="demo")
    change = releases.Change
    releases.release(
        change(
            action="commit",
            version=0,
            policy=releases.Policy(daily_reads=7),
            message="review",
        )
    )
    releases.release(change(action="stage", version=1))
    releases.release(change(action="publish", version=2))
    assert releases.production()["daily_reads"] == 7
    with pytest.raises(HTTPException) as stale:
        releases.release(change(action="rollback", version=1))
    assert stale.value.status_code == 409
    releases.release(change(action="rollback", version=3))
    assert releases.production() == releases.Policy().model_dump()
    assert ledger.events(kind="connection.checked", conn_id="demo")[0]["payload"]["ok"]


@pytest.mark.parametrize(
    "path",
    ["../a", "/tmp/a", ".git/config", "data/current.db", "web/.env.local", "id.pem"],
)
def test_refuse_unsafe_paths(path):
    with pytest.raises(ValueError):
        release_baseline.safe(path)


def test_artifact(tmp_path, monkeypatch):
    controls = {"policy": ["sample.py"]}
    monkeypatch.setattr(release_baseline, "CONTROLS", controls)
    monkeypatch.setattr(
        release_baseline, "source_files", lambda: [("sample.py", b"pass", 0o644, False)]
    )
    monkeypatch.setattr(release_baseline, "git", lambda *args: "example")
    archive = tmp_path / "local.zip"
    sha = release_baseline.pack(archive)
    restored = tmp_path / "restored"
    release_baseline.verify(archive, sha, restored)
    assert (restored / "sample.py").read_bytes() == b"pass"
    with pytest.raises(FileExistsError):
        release_baseline.verify(archive, sha, restored)
    with archive.open("ab") as stream:
        stream.write(b"unexpected")
    with pytest.raises(ValueError):
        release_baseline.verify(archive, sha)


def test_only_the_reviewed_synthetic_fixture_is_packaged(tmp_path, monkeypatch):
    from pathlib import Path

    name = "tests/fixtures/owner_review.synthetic.json"
    content = (Path(__file__).resolve().parents[2] / name).read_bytes()
    monkeypatch.chdir(tmp_path)
    Path(name).parent.mkdir(parents=True)
    Path(name).write_bytes(content)
    Path("sample.py").write_text("pass")
    candidate = name

    def listing(*args):
        if args[0] == "rev-parse":
            return ""
        return candidate if "--others" in args else "sample.py"

    monkeypatch.setattr(release_baseline, "git", listing)
    assert list(release_baseline.source_files())[-1][:2] == (name, content)
    Path(name).write_text("{}")
    with pytest.raises(ValueError, match="Review changed fixture"):
        list(release_baseline.source_files())
    candidate = "private.json"
    Path(candidate).write_bytes(content)
    with pytest.raises(ValueError, match="Review untracked asset"):
        list(release_baseline.source_files())

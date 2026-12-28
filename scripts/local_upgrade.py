"""Quiesced local release changes. Stop all writers before operating.

python3 scripts/local_upgrade.py prepare --root ROOT --release DIR
python3 scripts/local_upgrade.py upgrade --root ROOT --release DIR [--fail-after-migration]
python3 scripts/local_upgrade.py rollback --root ROOT
python3 scripts/local_upgrade.py export --root ROOT --export DEST
python3 scripts/local_upgrade.py retire-plan --root ROOT --export DEST

Use a private POSIX scratch ROOT with existing ROOT/data. DIR is a staged
version directory containing pramanyx/ and web/ outside ROOT/data. Use
canonical absolute paths without links. DEST must be new and outside ROOT
for export. Supply the same DEST for the read-only retirement plan.
Success writes one JSON object with command, release (absolute path),
version (DIR name), data (absolute ROOT/data), schema (integer) and
elapsed_ms. Errors exit nonzero on stderr. The failpoint exits 75 after
migration and requires rollback before serving. Rollback preserves the
displaced data. No command removes data or releases.

from scripts.local_upgrade import serving_lock
with serving_lock(root) as release:  # pathlib.Path
    ...  # hold throughout serving, use ROOT/data for state
"""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
from uuid import uuid4

STATE = ".local-upgrade.json"
JOURNAL = "incremental_pipelines.db"
TABLE = """CREATE TABLE IF NOT EXISTS owned_table_steps (
    owner TEXT NOT NULL, target TEXT NOT NULL, operation TEXT NOT NULL, seq INTEGER NOT NULL,
    intent TEXT NOT NULL, receipt TEXT NOT NULL,
    PRIMARY KEY(owner,target,operation), UNIQUE(owner,target,seq))"""
INDEX = """CREATE INDEX IF NOT EXISTS owned_table_steps_actor
    ON owned_table_steps(json_extract(intent, '$.actor'))"""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(path):
    path = Path(path).absolute()
    require(path == path.resolve() and ".." not in path.parts, "Unsafe path or link")
    return path


def identity(path):
    info = canonical(path).stat()
    require(stat.S_ISDIR(info.st_mode), "Expected a directory")
    return [info.st_dev, info.st_ino]


@contextmanager
def locked(root, *, shared=False):
    root = canonical(root)
    info = root.stat()
    require(
        root.parent != root
        and root != Path.home()
        and root not in Path(__file__).resolve().parents
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o022,
        "Use a private scratch root",
    )
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(
                fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB
            )
        except BlockingIOError as exc:
            raise ValueError("Installation busy. Stop serving before changes") from exc
        yield root
    finally:
        os.close(fd)


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def checksum(value):
    return hashlib.sha256(encode(value)).hexdigest()


def state_checksum(state):
    # Older launchers must reject records that require the new access checks.
    return checksum(["review-v1", state]) if "review" in state else checksum(state)


def save(root, state):
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as stream:
        stream.write(encode(dict(state=state, checksum=state_checksum(state))))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, root / STATE)
    sync_dir(root)


def tree(directory, *, hashes=True, sync=False):
    """Walk with errors propagated, including hidden entries and empty folders."""
    result = {}

    def visit(folder):
        for path in folder.iterdir():
            info = path.lstat()
            name = str(path.relative_to(directory))
            if stat.S_ISDIR(info.st_mode):
                result[name] = None
                visit(path)
            else:
                require(
                    stat.S_ISREG(info.st_mode) and (not hashes or info.st_nlink == 1),
                    "Unexpected link or special file",
                )
                result[name] = True
                if hashes:
                    with path.open("rb") as stream:
                        result[name] = hashlib.file_digest(stream, "sha256").hexdigest()
                        if sync:
                            os.fsync(stream.fileno())
        if sync:
            sync_dir(folder)

    identity(directory)
    visit(directory)
    return result


def release_info(root, directory):
    path = canonical(directory)
    require(
        not root.is_relative_to(path)
        and not path.is_relative_to(root / "data")
        and all((path / name).is_dir() for name in ("pramanyx", "web")),
        "Invalid staged release",
    )
    tree(path, hashes=False)
    return dict(release=str(path), release_id=identity(path))


def check_schema(db, version):
    require(version in (0, 1), "Unsupported journal version")
    objects = dict(
        db.execute(
            "SELECT name,sql FROM sqlite_master WHERE name IN ('owned_table_steps','owned_table_steps_actor')"
        )
    )
    for name, ddl in (("owned_table_steps", TABLE), ("owned_table_steps_actor", INDEX)):
        # sqlite_util.tune stamps every ordinary database at 1, even before
        # this migration. Check both DDL definitions independently.
        if name in objects:
            expected = ddl.replace(" IF NOT EXISTS", "")
            require(
                "".join((objects.get(name) or "").split()) == "".join(expected.split()),
                "Incompatible journal schema",
            )
    indexed = "owned_table_steps_actor" in objects
    if indexed:
        require(
            "owned_table_steps" in objects and version == 1,
            "Incomplete journal migration",
        )
    return int(indexed)


def validate(directory):
    """Check SQLite by extension or header. Never replay a log on retained files."""
    version = 0
    for name, value in tree(directory, hashes=False).items():
        path = directory / name
        if value is None:
            require(name != JOURNAL, "Invalid journal path")
            continue
        with path.open("rb") as stream:
            header = stream.read(16)
        if header != b"SQLite format 3\x00":
            require(
                path.suffix.lower() not in (".sqlite", ".sqlite3", ".db"),
                "Invalid SQLite file",
            )
            continue
        with tempfile.TemporaryDirectory() as scratch:
            uri = path.as_uri() + "?immutable=1"
            # Read WAL databases on a private copy so even shared memory
            # bookkeeping cannot invalidate the frozen copy.
            if Path(str(path) + "-wal").exists():
                copy = Path(scratch) / "check.db"
                shutil.copyfile(path, copy)
                shutil.copyfile(str(path) + "-wal", str(copy) + "-wal")
                uri = copy.as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                require(
                    db.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
                    "SQLite integrity check failed",
                )
                if name == JOURNAL:
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    version = check_schema(db, version)
    return version


def migrate(directory):
    with closing(sqlite3.connect(directory / JOURNAL)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_schema(db, db.execute("PRAGMA user_version").fetchone()[0])
        db.execute(TABLE)
        db.execute(INDEX)
        db.execute("PRAGMA user_version=1")
        require(check_schema(db, 1) == 1, "Missing journal index")


def retained(root, frame):
    slot = frame["slot"]
    require(
        len(slot) == 32 and all(c in "0123456789abcdef" for c in slot),
        "Invalid retained location",
    )
    return root / (".data-" + slot)


def verify(directory, frame):
    require(identity(directory) == frame["data_id"], "Stale data pointer")
    if "files" in frame:
        require(checksum(tree(directory)) == frame["files"], "Retained data changed")
    if frame.get("journal"):
        require((directory / JOURNAL).is_file(), "Missing incremental journal")
    require(validate(directory) == frame["schema"], "Stale journal version")


def load(root, *, recovering=False, reviewing=False):
    record = canonical(root / STATE)
    require(record.is_file() and record.stat().st_nlink == 1, "Run prepare first")
    raw = json.loads(record.read_bytes())
    state = raw["state"]
    require(
        raw["checksum"] == state_checksum(state) and state["root"] == identity(root),
        "Stale installation record",
    )
    require(recovering or not state.get("pending"), "Interrupted change. Run rollback")
    if "review" in state and state["review"].get("status") != "approved":
        require(
            reviewing or (recovering and state.get("pending")),
            "Administrator review required after rollback",
        )
    for frame in state["history"] + [state["active"]]:
        require(
            release_info(root, frame["release"])["release_id"] == frame["release_id"],
            "Stale release pointer",
        )
    if not state.get("pending"):
        verify(root / "data", state["active"])
    return state


@contextmanager
def serving_lock(root):
    """Keep the shared directory lock until every server and worker has stopped."""
    with locked(root, shared=True) as root:
        yield Path(load(root)["active"]["release"])


def prepare(root, release):
    data = root / "data"
    require(
        not os.path.lexists(root / STATE) and not any(root.glob(".data-*")),
        "Root already managed",
    )
    frame = release_info(root, release)
    tree(data)
    frame.update(
        data_id=identity(data),
        schema=validate(data),
        slot=uuid4().hex,
        journal=(data / JOURNAL).exists(),
    )
    state = dict(root=identity(root), active=frame, history=[], archived=[])
    save(root, state)
    return state


class InterruptedUpgrade(Exception):
    pass


def upgrade(root, state, release, fail):
    old = state["active"]
    new = release_info(root, release)
    require(
        Path(old["release"]).name != Path(new["release"]).name,
        "Stage a different version",
    )
    data = root / "data"
    saved = retained(root, old)
    require(not os.path.lexists(saved), "Reserved location occupied")
    files = tree(data)
    new.update(slot=uuid4().hex, schema=1, journal=True)
    candidate = retained(root, new)
    shutil.copytree(data, candidate, symlinks=True)
    require(
        tree(candidate, sync=True) == files == tree(data), "Copy verification failed"
    )
    new["data_id"] = identity(candidate)
    old["files"] = checksum(files)
    state["pending"] = new
    save(root, state)
    data.rename(saved)
    sync_dir(root)
    candidate.rename(data)
    sync_dir(root)
    migrate(data)
    verify(data, new)
    tree(data, sync=True)
    if fail:
        raise InterruptedUpgrade
    state["history"].append(old)
    state["active"] = state.pop("pending")
    save(root, state)


def rollback_image(root, state, prior):
    """Only the pipeline journal is migrated. Never rewind identity or case history."""
    backup = retained(root, prior)
    verify(backup, prior)
    live = root / "data"
    verify(live, state["active"])
    target = dict(prior, slot=uuid4().hex)
    stage = retained(root, target)
    journal = {JOURNAL + suffix for suffix in ("", "-wal", "-shm", "-journal")}
    current = tree(live)
    expected = {name: file_hash for name, file_hash in current.items() if name not in journal}
    shutil.copytree(
        live,
        stage,
        symlinks=True,
        ignore=lambda path, names: journal if Path(path) == live else set(),
    )
    for name, file_hash in tree(backup).items():
        if name in journal:
            require(file_hash, "Invalid journal file")
            shutil.copy2(backup / name, stage / name)
            expected[name] = file_hash
    require(
        tree(stage, sync=True) == expected and current == tree(live),
        "Rollback copy changed",
    )
    verify(backup, prior)
    target.update(data_id=identity(stage), files=checksum(expected))
    verify(stage, target)
    sync_dir(root)
    return target


def rollback(root, state):
    # The same durable intent covers interruption before, between, or after
    # the two renames, including a second interruption during rollback.
    if not state.get("pending"):
        require(state["history"], "No prior release")
        prior = state["history"].pop()
        target = rollback_image(root, state, prior)
        state["archived"].append(prior)
        state["review"] = dict(
            generation=uuid4().hex, started=int(time.time()), status="pending"
        )
        state["pending"] = state["active"]
        state["active"] = target
        save(root, state)

    old = state["active"]
    new = state["pending"]
    data = root / "data"
    saved = retained(root, old)
    displaced = retained(root, new)
    source = saved if os.path.lexists(saved) else data
    verify(source, old)
    if os.path.lexists(displaced):
        require(
            identity(displaced) == new["data_id"]
            and (source == data or not os.path.lexists(data)),
            "Stale rollback pointer",
        )
    else:
        require(
            source == saved and identity(data) == new["data_id"],
            "Stale rollback pointer",
        )
        data.rename(displaced)
        sync_dir(root)
    if source == saved:
        saved.rename(data)
        sync_dir(root)
    old.pop("files")
    state["archived"].append(state.pop("pending"))
    save(root, state)
    return displaced


def export_data(root, state, dest, *, plan):
    dest = canonical(dest)
    require(
        not dest.is_relative_to(root) and not root.is_relative_to(dest),
        "Export outside the installation",
    )
    sources = [root / "data"]
    frames = state["history"] + state["archived"]
    for frame in frames:
        directory = retained(root, frame)
        verify(directory, frame)
        sources.append(directory)
    for frame in frames + [state["active"]]:
        release = Path(frame["release"])
        require(
            not dest.is_relative_to(release) and not release.is_relative_to(dest),
            "Keep export separate from releases",
        )
    if not plan:
        dest.mkdir(mode=0o700)
        for source in sources:
            tree(source)
            shutil.copytree(source, dest / source.name, symlinks=True)
        shutil.copyfile(root / STATE, dest / STATE)
    expected = {STATE: hashlib.sha256((root / STATE).read_bytes()).hexdigest()}
    for source in sources:
        expected[source.name] = None
        expected.update({f"{source.name}/{k}": v for k, v in tree(source).items()})
    require(tree(dest, sync=not plan) == expected, "Export is incomplete or stale")
    for source in sources:
        validate(dest / source.name)
    if not plan:
        sync_dir(dest.parent)
    return dict(
        export=str(dest),
        verified=True,
        sha256=checksum(expected),
        dry_run=plan,
        manual_steps=[
            "Keep the verified export private",
            "Retire listed releases explicitly",
            "Preserve active and retained data",
        ]
        if plan
        else [],
        retained_data=list(map(str, sources[1:])),
        releases=sorted({f["release"] for f in frames + [state["active"]]}),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "upgrade", "rollback", "export", "retire-plan"):
        command = commands.add_parser(name)
        command.add_argument("--root", required=True, type=Path)
        if name in ("prepare", "upgrade"):
            command.add_argument("--release", required=True, type=Path)
        if name == "upgrade":
            command.add_argument("--fail-after-migration", action="store_true")
        if name in ("export", "retire-plan"):
            command.add_argument("--export", required=True, type=Path)
    args = parser.parse_args(argv)
    start = time.monotonic()
    extra = {}
    try:
        with locked(args.root) as root:
            if args.command == "prepare":
                state = prepare(root, args.release)
            else:
                state = load(root, recovering=args.command == "rollback")
                if args.command == "upgrade":
                    upgrade(root, state, args.release, args.fail_after_migration)
                elif args.command == "rollback":
                    extra["displaced"] = str(rollback(root, state))
                    if state.get("review", {}).get("status") == "pending":
                        extra["review_generation"] = state["review"]["generation"]
                else:
                    extra = export_data(
                        root, state, args.export, plan=args.command == "retire-plan"
                    )
            active = state["active"]
            print(
                json.dumps(
                    dict(
                        command=args.command,
                        release=active["release"],
                        version=Path(active["release"]).name,
                        data=str(root / "data"),
                        schema=active["schema"],
                        elapsed_ms=round((time.monotonic() - start) * 1000),
                        **extra,
                    )
                )
            )
    except InterruptedUpgrade:
        print("Interrupted after migration. Run rollback", file=sys.stderr)
        return 75
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as exc:
        print(
            str(exc)
            if isinstance(exc, ValueError)
            else "Check paths, permissions and SQLite state",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

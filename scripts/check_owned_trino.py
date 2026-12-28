"""C3 read-only, same-table Trino check. See deploy/trino-lab/OWNED.md."""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile

LAB = Path(__file__).resolve().parents[1] / "deploy/trino-lab"
IMAGE = "trinodb/trino:476"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(value):
    value = str(value)
    require(re.fullmatch(r"0|[1-9][0-9]{0,18}", value) and int(value) < 2**63,
            "Invalid native version or snapshot ID")
    return value


def checksum(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def local_file(directory, location):
    path = Path(location.removeprefix("file://"))
    require(location == f"file://{path}" and path.parent == directory
            and path.is_file() and path.resolve() == path, f"Unverified file {location}")
    return path


@dataclass
class Snapshot:
    version: str
    operation: str
    rows: list
    files: list[Path]

    def evidence(self):
        return dict(version=self.version, operation=self.operation, count=len(self.rows),
                    total=sum(row["amount"] for row in self.rows),
                    files=list(map(str, self.files)))


@dataclass
class Table:
    directory: Path
    identity: str
    metadata: Path
    prior: Snapshot
    head: Snapshot


def delta(root, prior):
    from deltalake import DeltaTable

    directory = root / "orders"
    logs = directory / "_delta_log"
    initial = logs / "00000000000000000000.json"
    actions = [json.loads(line) for line in initial.read_bytes().splitlines()]
    (identity,) = [a["metaData"]["id"] for a in actions if "metaData" in a]

    def read(version):
        if version is not None:
            require((logs / f"{version:020d}.json").is_file(), f"Unavailable Delta version {version}")
        table = DeltaTable(directory, version=version)
        n = table.version()
        require(table.metadata().id == identity and (version is None or n == version),
                "Delta ID or version differs from the requested log")
        lines = (logs / f"{n:020d}.json").read_bytes().splitlines()
        (info,) = [a["commitInfo"] for a in map(json.loads, lines) if "commitInfo" in a]
        files = sorted(Path(uri) for uri in table.file_uris())
        require(files and all(p.parent == directory and p.is_file() and p.resolve() == p
                              for p in files), "Delta data outside orders or unavailable")
        rows = table.to_pyarrow_table(engine="datafusion").to_pylist()
        rows.sort(key=lambda r: r["id"])
        operation = info["pramanyxOperationId"]
        require(info["pramanyxSnapshotSha256"] == checksum([str(n), operation, rows]),
                f"Delta rows differ from commit {n}")
        return Snapshot(number(n), operation, rows, files)

    return Table(directory, identity, initial, read(int(number(prior or "0"))), read(None))


def iceberg(root, prior):
    from pyiceberg.table import StaticTable

    db = root / "catalog.db"
    require(db.is_file() and not any(root.glob("catalog.db-*")),
            "Need closed, checkpointed catalog.db without SQLite sidecars")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        (entry,) = conn.execute(
            "SELECT catalog_name, table_namespace, table_name, metadata_location FROM iceberg_tables"
        ).fetchall()
    require(entry[:3] == ("local", "retail", "orders"), "Unexpected SqlCatalog entry")
    directory = Path(entry[3].removeprefix("file://")).parent.parent
    require(directory in (root / "retail/orders", root / "orders"),
            "SqlCatalog pointer outside the owned orders table")
    meta = directory / "metadata"
    pointer = local_file(meta, entry[3])
    doc = json.loads(pointer.read_bytes())
    require(doc["location"] == f"file://{directory}" and doc["format-version"] == 2
            and doc["properties"] == {"commit.retry.num-retries": "0"},
            "Unexpected Iceberg location, properties or format")
    head = number(doc["current-snapshot-id"])
    require(doc["refs"]["main"] == {"type": "branch", "snapshot-id": int(head)},
            "Iceberg main does not match the catalog head")
    table = StaticTable.from_metadata(entry[3])
    require(doc["table-uuid"] == str(table.metadata.table_uuid)
            and number(doc["snapshot-log"][-1]["snapshot-id"]) == head,
            "Invalid Iceberg UUID or snapshot log")

    def read(version):
        snapshot = table.snapshot_by_id(int(version))
        require(snapshot is not None, f"Unavailable snapshot {version}")
        local_file(meta, snapshot.manifest_list)
        for manifest in snapshot.manifests(table.io):
            local_file(meta, manifest.manifest_path)
        scan = table.scan(snapshot_id=int(version))
        files = []
        for task in scan.plan_files():
            require(not task.delete_files, "Unexpected Iceberg delete files")
            files.append(local_file(directory / "data", task.file.file_path))
        return Snapshot(version, snapshot.summary["pramanyx.operation-id"],
                        scan.to_arrow().to_pylist(), sorted(files))

    if prior is None:
        prior = number(doc["snapshot-log"][0]["snapshot-id"])
        original = table.snapshot_by_id(int(prior))
        require(original and original.parent_snapshot_id is None,
                "Cannot establish the original snapshot. Supply --iceberg-prior")
    return Table(directory, doc["table-uuid"], pointer,
                 read(number(prior)), read(head))


def chrome_input(report, fmt):
    view = report["tables"][fmt]
    require(view["format"] == fmt and view["table"] == "orders"
            and view["state"] == "ready" and not view["pending"], "Unsettled Chrome table")
    base = Path(report["root"]) / "data/owned-tables"
    directory = Path(view["path"])
    root = directory.parent
    if fmt == "iceberg" and root.name == "retail":
        root = root.parent
    require(root.parent == base and directory.name == "orders"
            and directory.resolve(strict=True) == directory,
            "Chrome path differs from the original rehearsal tree")
    return root, view


def compare_receipts(view, table):
    require(str(table.directory) == view["path"] and table.identity == view["identity"]
            and table.head.version == view["version"] and table.head.rows == view["rows"],
            "Native head differs from the final Chrome view")
    history = view["history"]
    for snap, receipt in ((table.prior, history[0]), (table.head, history[-1])):
        require(receipt["identity"] == table.identity and receipt["version"] == snap.version
                and receipt["operation"] == snap.operation
                and receipt["total"] == snap.evidence()["total"]
                and receipt["checksum"] == checksum({"rows": snap.rows}),
                f"Chrome receipt mismatch for version {snap.version}")


def native(fmt, root, args):
    table = (delta if fmt == "delta" else iceberg)(root, getattr(args, fmt + "_prior"))
    require(table.identity and table.prior.version != table.head.version,
            "Need an identified table and two distinct native versions")
    for field, actual in (("id", table.identity), ("head", table.head.version)):
        pin = getattr(args, fmt + "_" + field)
        require(pin is None or pin == actual, f"Chrome {field} {pin} differs from native {actual}")
    for snap, expected in ((table.prior, args.prior_sum), (table.head, args.current_sum)):
        snap.rows.sort(key=lambda r: r["id"])
        require(snap.files and snap.operation and 0 < len(snap.rows) <= 500
                and len({r["id"] for r in snap.rows}) == len(snap.rows)
                and all(set(r) == {"id", "amount"} and all(type(v) is int for v in r.values())
                        for r in snap.rows), "Expected owned id, amount rows with an operation ID")
        total = snap.evidence()["total"]
        require(total == expected, f"Native {snap.version} sum {total}, expected {expected}")
    return table


def render(work, fmt, directory):
    # Reuse the lab's coordinator and file catalogs, never its project, seed or volume.
    require(f"image: {IMAGE}" in (LAB / "compose.yaml").read_text(), "Lab image changed")
    coordinator = (LAB / "coordinator.properties").read_text().splitlines()
    config = [line for line in coordinator if not line.startswith(
        ("node-scheduler.", "discovery.uri=", "query-manager.required-workers"))]
    config += ["node-scheduler.include-coordinator=true", "node.internal-address=127.0.0.1",
               "discovery.uri=http://127.0.0.1:8080"]
    (work / "config.properties").write_text("\n".join(config) + "\n")
    catalogs = work / "catalog"
    catalogs.mkdir()
    props = (LAB / "catalog" / f"{fmt}.properties").read_text().splitlines()
    props = [line for line in props if not line.startswith((
        "hive.metastore.catalog.dir=", "local.location=", "delta.enable-non-concurrent-writes="))]
    props += ["local.location=/", "hive.metastore.catalog.dir=local:///tmp/c3-metastore",
              f"{fmt}.register-table-procedure.enabled=true"]
    if fmt == "iceberg":
        # Keep local:/// for the metastore. Allow 476's Hadoop fallback for file:///.
        props.append("fs.hadoop.enabled=true")
    (catalogs / f"{fmt}.properties").write_text("\n".join(props) + "\n")

    def bind(source, target):
        return dict(type="bind", source=str(source), target=str(target), read_only=True,
                    bind={"create_host_path": False})

    service = dict(image=IMAGE, pull_policy="never", network_mode="none", restart="no",
                   mem_limit="1536m", cpus=2, volumes=[
                       bind(catalogs, "/etc/trino/catalog"),
                       bind(work / "config.properties", "/etc/trino/config.properties"),
                       bind(directory, directory)])
    (work / "compose.json").write_text(json.dumps({"services": {"coordinator": service}}, indent=2))
    (work / "empty.env").touch()


@contextmanager
def project(fmt, directory, result):
    project_name = f"pxc3-{fmt}-{secrets.token_hex(12)}"
    work = Path(tempfile.mkdtemp(prefix=project_name + "-", dir="/tmp")).resolve()
    clean = True
    try:
        render(work, fmt, directory)
        socket = Path("/var/run/docker.sock")
        if not socket.is_socket():
            socket = Path.home() / ".docker/run/docker.sock"
        require(socket.is_socket(), "Local Docker socket unavailable")
        env = dict(PATH=os.environ["PATH"], HOME=str(Path.home()), COMPOSE_DISABLE_ENV_FILE="1")
        base = ["docker", "--host", f"unix://{socket}", "compose", "--project-name", project_name,
                "--project-directory", str(work), "--env-file", str(work / "empty.env"),
                "--file", str(work / "compose.json")]

        def compose(*args, timeout=90):
            process = subprocess.run([*base, *args], cwd=work, env=env, timeout=timeout,
                                     capture_output=True, text=True)
            if process.returncode:
                raise RuntimeError((process.stderr or process.stdout)[-1800:].strip()
                                   or f"Compose {args[0]} failed with {process.returncode}")
            return process.stdout

        def execute(*args):
            return compose("exec", "-T", "coordinator", *args)

        down = ["down", "--timeout", "10", "--volumes"]
        result.update(project=project_name, teardown="pending")
        print(f"Emergency teardown from {work}: {shlex.join(base + down)}",
              file=sys.stderr, flush=True)
        clean = False
        try:
            try:
                compose("up", "--detach", "--no-build", "--pull", "never", "--wait",
                        "--wait-timeout", "150", timeout=180)
            except Exception:
                with suppress(Exception):
                    result["startup_log"] = compose("logs", "--no-color", "--tail", "80",
                                                    "coordinator", timeout=15)[-4800:]
                raise
            yield execute
        finally:
            try:
                compose(*down)
                result["teardown"] = "complete"
                clean = True
            except Exception as exc:
                result.update(teardown="failed", recovery=shlex.join(base + down),
                              teardown_error=str(exc))
                raise
    finally:
        if clean:
            shutil.rmtree(work)


def verify(fmt, table, execute, result):
    def sql(statement, *, ddl=False):
        result["statement"] = statement
        output = execute("trino", "--server", "http://127.0.0.1:8080", "--user", "c3_reader",
                         "--output-format", "JSON", "--execute", statement)
        if not ddl:
            return [json.loads(line) for line in output.splitlines() if line.strip()]

    def one(statement):
        (row,) = sql(statement)
        (value,) = row.values()
        return str(value)

    require(one("SELECT version()") == "476", "Expected Trino 476")
    relation = f"{fmt}.retail.orders"
    location = ("file://" if fmt == "iceberg" else "local://") + str(table.directory)
    extra = ""
    if fmt == "iceberg":
        extra = f", metadata_file_name => '{table.metadata.name}'"
    sql(f"CREATE SCHEMA {fmt}.retail", ddl=True)
    sql(f"CALL {fmt}.system.register_table(schema_name => 'retail', table_name => 'orders', "
        f"table_location => '{location}'{extra})", ddl=True)
    ddl = one(f"SHOW CREATE TABLE {relation}")
    match = re.search(r"\blocation\s*=\s*'([^']+)'", ddl)
    require(match and match[1].rstrip("/") == location, "Registered table location differs")
    result["location"] = location
    if fmt == "iceberg":
        head = one('SELECT snapshot_id FROM iceberg.retail."orders$refs" '
                   "WHERE name = 'main' AND type = 'BRANCH'")
        pointer = f"file://{table.metadata}"
        require(one('SELECT count(*) FROM iceberg.retail."orders$metadata_log_entries" '
                    f"WHERE file = '{pointer}' AND latest_snapshot_id = {table.head.version}") == "1",
                "Trino did not confirm the committed metadata pointer")
    else:
        head = one('SELECT max(version) FROM delta.retail."orders$history"')
    result["trino_head"] = head
    require(head == table.head.version, f"Trino head {head} differs from native {table.head.version}")

    # Trino does not need to expose a UUID column. Verify the ID-bearing log/metadata
    # bytes at the registered location and every active data file inside the reader.
    paths = {table.metadata, *table.prior.files, *table.head.files}
    if fmt == "delta":
        for snap in (table.prior, table.head):
            paths.add(table.metadata.parent / f"{int(snap.version):020d}.json")
    paths = sorted(paths)
    hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    lines = execute("sha256sum", *map(str, paths)).splitlines()
    mounted = {path: checksum for checksum, path in (line.split(maxsplit=1) for line in lines)}
    require(mounted == hashes, "Mounted metadata or data differs from the native files")
    result["sha256"] = hashes

    for label, snap in (("historical", table.prior), ("pinned_head", table.head),
                        ("current", table.head)):
        suffix = "" if label == "current" else f" FOR VERSION AS OF {snap.version}"
        rows = sql('SELECT id, amount, "$path" AS physical_file, sum(amount) OVER () AS total '
                   f"FROM {relation}{suffix} ORDER BY id")
        files = sorted({row["physical_file"] for row in rows})
        totals = {row["total"] for row in rows}
        result[label] = dict(count=len(rows), sums=sorted(totals), files=files)
        require(files == [("local://" if fmt == "delta" else "file://") + str(p)
                          for p in snap.files], f"{label} Trino data paths differ")
        require(totals == {snap.evidence()["total"]} and
                [dict(id=r["id"], amount=r["amount"]) for r in rows] == snap.rows,
                f"{label} Trino rows or sum differ")
    del result["statement"]


def check(fmt, args):
    result = dict(status="held", teardown="not started", chrome_receipts="not supplied")
    try:
        if args.chrome:
            result["chrome_receipts"] = "unverified"
            root, view = chrome_input(json.loads(args.chrome.read_bytes()), fmt)
        else:
            root = getattr(args, fmt + "_root").resolve(strict=True)
        require((root / ".lock").is_file() and not (root / ".lock").is_symlink(),
                "Need the owned root with its existing .lock file")
        with (root / ".lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            require(not any(p.is_symlink() for p in root.rglob("*")),
                    "Unexpected symlink in owned root")
            table = native(fmt, root, args)
            result.update(identity=table.identity, metadata=str(table.metadata),
                          native_prior=table.prior.evidence(), native_head=table.head.evidence())
            if args.chrome:
                compare_receipts(view, table)
                result["chrome_receipts"] = "matched"
            require(all(re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(path))
                        for path in [table.directory, table.metadata, *table.prior.files,
                                     *table.head.files]), "Unsupported C3 path spelling")
            if not args.run:
                result["status"] = "preflight only"
                return result
            with project(fmt, table.directory, result) as execute:
                verify(fmt, table, execute, result)
            require(native(fmt, root, args) == table, "Native table changed during verification")
            result["status"] = "passed"
    except Exception as exc:
        result["reason"] = f"{type(exc).__name__}: {exc}"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", type=Path, help="verify_owned_tables.py results.json (both formats)")
    for fmt in ("delta", "iceberg"):
        parser.add_argument(f"--{fmt}-root", type=Path, help="Owned table root containing .lock")
        parser.add_argument(f"--{fmt}-id", help="Expected native identity from Chrome")
        parser.add_argument(f"--{fmt}-prior", help="Retained version from Chrome (default original)")
        parser.add_argument(f"--{fmt}-head", help="Expected head version from Chrome")
    parser.add_argument("--prior-sum", type=int, default=30)
    parser.add_argument("--current-sum", type=int, default=45)
    parser.add_argument("--run", action="store_true", help="Start and tear down disposable Trino")
    args = parser.parse_args()
    formats = [fmt for fmt in ("delta", "iceberg") if getattr(args, fmt + "_root")]
    if args.chrome:
        if formats:
            parser.error("--chrome supplies both roots. Omit explicit root arguments")
        formats = ["delta", "iceberg"]
    if not formats:
        parser.error("Supply --chrome or at least one owned table root")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    results = {fmt: check(fmt, args) for fmt in formats}
    print(json.dumps(results, indent=2))
    return int(any(result["status"] == "held" for result in results.values()))


if __name__ == "__main__":
    sys.exit(main())

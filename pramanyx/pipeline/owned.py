"""Personal test tables. The pipeline journal owns intent and the native snapshot owns commit proof."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pramanyx.db.paths import state_dir
from pramanyx.pipeline import runner
from pramanyx.semantic.portable import canonical_hash
from pramanyx.util.time import now_iso_z

router = APIRouter()
Format = Literal["iceberg", "delta"]
Name = Annotated[str, Field(pattern="^[a-z][a-z0-9_]{0,39}$")]
Key = Annotated[int, Field(strict=True, ge=1, le=10**9)]
Version = Annotated[str, Field(pattern=r"^(?:0|[1-9][0-9]{0,18})?$")]


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Key
    amount: int = Field(strict=True, ge=-(10**9), le=10**9)


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: UUID
    action: Literal["create", "append", "correct", "restore", "recover"]
    expected: Version
    rows: list[Row] = Field(default_factory=list, max_length=500)
    remove: list[Key] = Field(default_factory=list, max_length=500)
    restore: Version = ""

    @model_validator(mode="after")
    def validate_payload(self):
        ids = [r.id for r in self.rows] + self.remove
        if len(set(ids)) != len(ids):
            raise ValueError("Each key may occur only once.")
        if self.action == "recover":
            if ids or self.restore:
                raise ValueError("Recovery uses the saved proposal.")
            return self
        if (self.action == "create") != (self.expected == ""):
            raise ValueError("Provide the current version unless creating a new table.")
        if self.action == "restore":
            if ids or not self.restore:
                raise ValueError("Restore requires one historical version.")
        elif self.restore or not ids or self.remove and self.action != "correct":
            raise ValueError("Supply rows or an explicit keyed correction.")
        return self


def authority(request, conn):
    from pramanyx.db.registry import get_conn_type
    from pramanyx.intake.portable import destination
    from pramanyx.pipeline.incremental import require_pipeline_owner
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission
    from pramanyx.security import delegation
    from pramanyx.security.authz import require_identity_enabled
    from pramanyx.workspace.catalog_access import reader_for

    reader = reader_for(request)
    if (
        not require_identity_enabled()
        or not reader
        or reader.agent
        or reader.service
        or delegation.presented(request)
    ):
        raise HTTPException(403, "A signed administrator is required.")
    _, actor = destination(request, conn, admin=True)
    if get_conn_type(conn) != "duckdb" or not all(
        has_permission(actor, p)
        for p in (
            Permission.RESOURCE_WRITE,
            Permission.ANALYSIS_RUN,
            Permission.RESOURCE_READ,
        )
    ):
        raise HTTPException(
            403, "Select a permitted DuckDB workspace for this local trial."
        )
    return require_pipeline_owner(request, conn), actor.user_id


@contextmanager
def locked(owner, table):
    """A worker inherits the open lock description, even when its API parent is killed."""
    if os.name != "posix" or runner.is_postgres():
        raise HTTPException(
            409, "Test writes require a local POSIX installation with a local journal."
        )
    import fcntl

    base = state_dir() / "owned-tables"
    path = base / canonical_hash(dict(owner=owner, table=table))
    for folder in (base, path):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.is_symlink() or folder.resolve().parent != folder.parent.resolve():
            raise HTTPException(409, "Unsafe test storage. Check the data directory.")
    try:
        fd = os.open(path / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise HTTPException(409, "Cannot lock private storage.") from exc
    with os.fdopen(fd, "r+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HTTPException(
                409, "Another writer owns this table. Reopen it shortly."
            ) from exc
        yield path.resolve(), handle.fileno()


class Uncertain(Exception):
    """Only a matching native operation and complete row checksum can settle this intent."""


def native(lock, fmt, **payload):
    root, fd = lock
    python = os.getenv("PRAMANYX_LAKE_PYTHON") or sys.executable
    if not Path(python).is_absolute():
        raise Uncertain
    try:
        process = subprocess.run(
            [python, "-IB", str(Path(__file__).with_name("owned_worker.py").resolve())],
            input=json.dumps(dict(root=str(root), format=fmt, **payload)),
            text=True,
            env=dict(
                HOME=str(root),
                RAYON_NUM_THREADS="2",
                TOKIO_WORKER_THREADS="2",
                ARROW_IO_THREADS="2",
            ),
            cwd=root,
            timeout=45,
            capture_output=True,
            pass_fds=(fd,),
        )
        if process.returncode != 0:
            raise Uncertain
        proof = json.loads(process.stdout)
        if proof is not None:
            check = [Row.model_validate(r).model_dump() for r in proof["rows"]]
            if (
                not proof["identity"]
                or not proof["operation"]
                or not str(proof["version"]).isdigit()
                or not 1 <= len(check) <= 500
                or [r["id"] for r in check] != sorted(set(r["id"] for r in check))
            ):
                raise Uncertain
        return proof
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError) as exc:
        raise Uncertain from exc


@contextmanager
def journal():
    with runner.store() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS owned_table_steps (
         owner TEXT NOT NULL, target TEXT NOT NULL, operation TEXT NOT NULL, seq INTEGER NOT NULL,
         intent TEXT NOT NULL, receipt TEXT NOT NULL,
         PRIMARY KEY(owner,target,operation), UNIQUE(owner,target,seq))""")
        yield db


def load(scope):
    with journal() as db:
        rows = db.execute(
            """SELECT intent,receipt FROM owned_table_steps WHERE owner=? AND target=?
            ORDER BY seq""",
            scope,
        ).fetchall()
    history = []
    pending = None
    for raw, receipt in rows:
        if pending:
            raise Uncertain
        intent = json.loads(raw)
        if not receipt:
            pending = intent
        else:
            history.append(json.loads(receipt))
    return history, pending


def prepare(scope, history, body, actor, rows):
    value = body.model_dump(mode="json")
    intent = dict(
        command=value,
        actor=actor,
        at=now_iso_z(),
        checksum=canonical_hash(dict(rows=rows)),
    )
    with journal() as db:
        db.execute(
            "INSERT INTO owned_table_steps VALUES(?,?,?,?,?,?)",
            (*scope, value["operation"], len(history) + 1, json.dumps(intent), ""),
        )
    return intent


def matches(proof, receipt):
    if receipt is None:
        return proof is None
    return bool(
        proof
        and all(proof[k] == receipt[k] for k in ("identity", "version", "operation"))
        and canonical_hash(dict(rows=proof["rows"])) == receipt["checksum"]
    )


def finish(scope, history, intent, proof):
    command = intent["command"]
    if (
        not proof
        or proof["operation"] != command["operation"]
        or history
        and proof["identity"] != history[-1]["identity"]
        or any(r["version"] == proof["version"] for r in history)
        or canonical_hash(dict(rows=proof["rows"])) != intent["checksum"]
    ):
        raise Uncertain
    receipt = dict(
        operation=command["operation"],
        action=command["action"],
        expected=command["expected"],
        restore=command["restore"],
        actor=intent["actor"],
        at=now_iso_z(),
        identity=proof["identity"],
        total=sum(r["amount"] for r in proof["rows"]),
        checksum=intent["checksum"],
        version=proof["version"],
        request=canonical_hash(command),
    )
    with journal() as db:
        result = db.execute(
            """UPDATE owned_table_steps SET receipt=? WHERE owner=? AND target=?
                            AND operation=? AND receipt='' AND intent=?""",
            (json.dumps(receipt), *scope, command["operation"], json.dumps(intent)),
        )
        if result.rowcount != 1:
            raise Uncertain
    history.append(receipt)


def proposed(current, cmd):
    rows = {r["id"]: r for r in current["rows"]} if current else {}
    for row in cmd.rows:
        if row.id in rows and cmd.action != "correct":
            raise HTTPException(409, "An append cannot replace a key.")
        rows[row.id] = row.model_dump()
    for key in cmd.remove:
        if key not in rows:
            raise HTTPException(409, "A correction refers to a missing key.")
        del rows[key]
    if not 1 <= len(rows) <= 500:
        raise HTTPException(409, "Keep between 1 and 500 rows in a test table.")
    return [rows[k] for k in sorted(rows)]


def historical(lock, fmt, history, version):
    receipt = next((r for r in history if r["version"] == version), None)
    if receipt:
        try:
            data = native(lock, fmt, version=version)
            if matches(data, receipt):
                return data
        except Uncertain:
            pass
    raise HTTPException(409, "Version unavailable or expired. No change was made.")


def operate(request, conn, fmt, name, *, body=None, version=""):
    owner, actor = authority(request, conn)
    scope = (owner, fmt + ":" + name)
    with locked(*scope) as lock:
        history, pending = load(scope)
        latest = history[-1] if history else None
        expected = latest["version"] if latest else ""

        def verify():
            if (owner, actor) != authority(request, conn):
                raise HTTPException(403, "Writer authorization changed.")

        def view(proof=None, state="ready", reason=""):
            verify()
            return dict(
                state=state,
                reason=reason,
                table=name,
                format=fmt,
                history=history,
                version=proof["version"] if proof else expected,
                rows=proof["rows"] if proof else [],
                identity=proof["identity"]
                if proof
                else latest["identity"]
                if latest
                else "",
                pending=pending["command"]["operation"] if pending else None,
            )

        try:
            if version:
                return view(historical(lock, fmt, history, version))
            current = native(lock, fmt)
            if body is None:
                if pending:
                    return view(
                        state="pending",
                        reason="Confirmation missing. Recover this operation before editing.",
                    )
                if not matches(current, latest):
                    raise Uncertain
                return view(current, "ready" if current else "empty")
            command = body.model_dump(mode="json")
            prior = next(
                (r for r in history if r["operation"] == command["operation"]), None
            )
            if prior:
                if body.action != "recover" and prior["request"] != canonical_hash(
                    command
                ):
                    raise HTTPException(
                        409, "This operation ID already identifies a different change."
                    )
                if not matches(current, latest):
                    raise Uncertain
                return view(
                    current,
                    "pending" if pending else "ready",
                    "Already recorded. No new version written.",
                )
            if pending:
                saved = pending["command"]
                if (
                    saved["operation"] != command["operation"]
                    or pending["actor"] != actor
                    or body.action != "recover"
                    and command != saved
                    or body.expected != expected
                ):
                    raise HTTPException(409, "Recover the pending operation first.")
                body = Operation.model_validate(saved)
                if current and current["operation"] == saved["operation"]:
                    verify()
                    finish(scope, history, pending, current)
                    pending = None
                    return view(current, reason="Confirmed the existing native commit.")
            elif body.action == "recover":
                raise HTTPException(409, "There is no matching pending operation.")
            if not matches(current, latest):
                raise Uncertain
            if body.expected != expected:
                raise HTTPException(
                    409, "Stale version. Check the latest table before editing."
                )
            if body.action == "restore":
                rows = historical(lock, fmt, history, body.restore)["rows"]
            else:
                rows = proposed(current, body)
            verify()
            if not pending:
                pending = prepare(scope, history, body, actor, rows)
            elif pending["checksum"] != canonical_hash(dict(rows=rows)):
                raise Uncertain
            verify()
            native(
                lock,
                fmt,
                operation=str(body.operation),
                expected=expected or None,
                rows=rows,
            )
            proof = native(lock, fmt)
            verify()
            finish(scope, history, pending, proof)
            pending = None
            return view(proof)
        except Uncertain:
            return view(
                state="held",
                reason=(
                    "Commit unverified. Recover this operation before starting another. The prior receipt is preserved."
                    if pending
                    else "Native data cannot be verified. Check the local writer installation and table identity."
                ),
            )


@router.get("/owned/{format}/{name}")
def owned_read(
    conn_id: str,
    format: Format,
    name: Name,
    request: Request,
    response: Response,
    version: Version = "",
):
    response.headers["Cache-Control"] = "private, no-store"
    return operate(request, conn_id, format, name, version=version)


@router.post("/owned/{format}/{name}")
def owned_write(
    conn_id: str,
    format: Format,
    name: Name,
    body: Operation,
    request: Request,
    response: Response,
):
    response.headers["Cache-Control"] = "private, no-store"
    return operate(request, conn_id, format, name, body=body)

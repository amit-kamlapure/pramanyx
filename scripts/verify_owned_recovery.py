"""Crash a disposable table coordinator on both sides of publication. No installed state.

The signed Chrome trial exercises the real API and permissions. Here each coordinator
is a new process with a fixed test authority and only a temporary local journal.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4


def child():
    root = Path(os.environ["PRAMANYX_STATE_DIR"]).resolve()
    assert root.name == "state" and root.parent.name.startswith("px-writer-")
    assert root.parent.parent == Path("/private/tmp")
    from fastapi import HTTPException
    from pramanyx.pipeline import owned as app

    fmt, crash, body, version = json.load(sys.stdin)
    real = app.native

    def interrupt(lock, kind, **payload):
        if payload.get("operation") and crash == "before":
            os._exit(71)
        data = real(lock, kind, **payload)
        if payload.get("operation") and crash == "after":
            os._exit(72)
        return data

    def actor(*_):
        if crash == "revoked":
            raise HTTPException(403, "Revoked")
        return "trial", "synthetic"

    app.native = interrupt
    app.authority = actor
    try:
        result = app.operate(
            None,
            "local",
            fmt,
            "closing",
            body=app.Operation(**body) if body else None,
            version=version,
        )
    except HTTPException as exc:
        result = dict(status=exc.status_code, detail=exc.detail)
    print(json.dumps(result))


def check(fmt, python):
    with tempfile.TemporaryDirectory(
        prefix="px-writer-", dir="/private/tmp"
    ) as directory:
        root = Path(directory)
        env = dict(
            PATH=os.environ["PATH"],
            HOME=directory,
            TMPDIR=directory,
            PRAMANYX_STATE_DIR=str(root / "state"),
            PRAMANYX_DISABLE_SCHEDULERS="1",
            PRAMANYX_SKIP_DOTENV="1",
            PRAMANYX_LAKE_PYTHON=python,
            PYTHONPATH=str(Path.cwd()),
        )

        def run(body=None, crash="", version=""):
            p = subprocess.run(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--child"],
                env=env,
                cwd=root,
                input=json.dumps([fmt, crash, body, version]),
                text=True,
                capture_output=True,
                timeout=180,
            )
            assert p.returncode == {"before": 71, "after": 72}.get(crash, 0), p.stderr[
                -800:
            ]
            if not p.returncode:
                result = json.loads(p.stdout.strip().splitlines()[-1])
                return result

        create = dict(
            action="create",
            expected="",
            operation=str(uuid4()),
            rows=[dict(id=1, amount=10), dict(id=2, amount=20)],
        )
        first = run(create)
        assert first["state"] == "ready" and first["history"][0]["total"] == 30, first
        initial = first["version"]
        files = list((root / "state" / "owned-tables").rglob("*.parquet"))
        assert files
        print(fmt, "create", initial, flush=True)
        previous = initial
        for index, (action, point, changes, total) in enumerate(
            [
                ("append", "before", dict(rows=[dict(id=3, amount=25)]), 55),
                ("correct", "after", dict(remove=[1]), 45),
            ],
            start=1,
        ):
            op = str(uuid4())
            command = dict(action=action, expected=previous, operation=op, **changes)
            run(command, point)
            pending = run()
            assert pending["state"] == "pending" and pending["pending"] == op
            assert len(pending["history"]) == index
            assert run(command, "revoked")["status"] == 403
            assert run(dict(command, operation=str(uuid4())))["status"] == 409
            assert run(version=initial)["rows"] == first["rows"]
            recovered = run(dict(action="recover", expected=previous, operation=op))
            assert (
                recovered["state"] == "ready"
                and recovered["identity"] == first["identity"]
            ), recovered
            assert (
                recovered["version"] != previous
                and recovered["history"][-1]["total"] == total
            )
            assert len(recovered["history"]) == index + 1
            assert sum(r["operation"] == op for r in recovered["history"]) == 1
            if point == "after":
                assert "existing native commit" in recovered["reason"]
            duplicate = run(command)
            assert duplicate["history"] == recovered["history"]
            print(fmt, point, "recovered", op, recovered["version"], total, flush=True)
            previous = recovered["version"]
        # Simulate loss of historical files only on this private table. No
        # maintenance command or expiry policy touches the installation.
        for i, file in enumerate(files):
            file.rename(root / f"expired-{i}")
        assert run(version=initial)["status"] == 409
        restore = dict(
            action="restore", operation=str(uuid4()), expected=previous, restore=initial
        )
        assert run(restore)["status"] == 409
        last = run()
        assert last["state"] == "ready" and last["history"] == recovered["history"]
        assert last["rows"] == [dict(id=2, amount=20), dict(id=3, amount=25)]
        print(fmt, "expired files refused, last validated total 45", flush=True)


if __name__ == "__main__":
    if (
        not __debug__
        or len(sys.argv) != 2
        or not Path.cwd().resolve().is_relative_to("/private/tmp")
    ):
        raise SystemExit(
            "Use a disposable checkout under /private/tmp and pass the lake Python path."
        )
    if sys.argv[1] == "--child":
        child()
    else:
        python = Path(sys.argv[1])
        assert python.is_absolute() and python.is_file()
        for kind in ("iceberg", "delta"):
            check(kind, str(python))

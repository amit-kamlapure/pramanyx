"""Crash a disposable sender after local delivery but before acknowledgement.

Both processes use the real reservation and sent-once ledger with private
storage. Neither receives a schedule, destinations, credentials or user data.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

_slots = BoundedSemaphore(2)
_CRASH = 73
_PAYLOAD = {"event": "rehearsal"}


def _deliver():
    """Exercise the webhook transport against a disposable, loopback-only receiver.

    No URL, headers or data from the schedule enter this process. Expect one
    rate limit followed by one accepted message before the forced crash.
    """
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    from pramanyx.notifications.executor import _post_attempts

    attempts = []
    unacknowledged = []

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            size = int(self.headers.get("Content-Length", 0))
            if self.path not in ("/probe", "/disconnect") or not 0 < size <= 256 or json.loads(self.rfile.read(size)) != _PAYLOAD:
                self.send_error(400)
                return
            if self.path == "/disconnect":
                # Received a complete request, but close before sending headers.
                unacknowledged.append(True)
                self.close_connection = True
                return
            if not attempts:
                self.send_response(429)
                self.send_header("Retry-After", "1")
                attempts.append(429)
            else:
                with Path("inbox").open("ab") as destination:
                    destination.write(b"accepted\n")
                    destination.flush()
                    os.fsync(destination.fileno())
                attempts.append(204)
                self.send_response(204)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            status, _, uncertain, _ = _post_attempts(url + "/probe", {}, _PAYLOAD, timeout=2)
            if status != 204 or uncertain or attempts != [429, 204]:
                return False
            _, _, held, _ = _post_attempts(url + "/disconnect", {}, _PAYLOAD, timeout=2)
            return held and len(unacknowledged) == 1
        finally:
            server.shutdown()
            thread.join()


def _worker(first: bool):
    # -I leaves the checkout off the import path. Use only the installed source
    # alongside this file, never the disposable working directory.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from pramanyx.automations.metric_lock import reserve
    from pramanyx.notifications import sent_once

    with reserve("probe") as acquired:
        if not acquired:
            return 2
        prior = sent_once.claim("recovery", "one")
        if prior is None:
            if not _deliver():
                return 5
            if first:
                # No finally blocks, lock cleanup or acknowledgement.
                os._exit(_CRASH)
            return 3
        return 0 if not first and prior.get("state") == sent_once.CLAIMED else 4


def recovery_probe():
    """Bound both process count and elapsed time. Failure never triggers a real send."""
    from pramanyx.automations.store import metric_lock_directory
    if getattr(sys, "frozen", False) or not _slots.acquire(blocking=False):
        return "unavailable"
    try:
        with TemporaryDirectory(dir=metric_lock_directory().resolve()) as root:
            env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "LANG") if k in os.environ}
            env.update(HOME=root, NO_PROXY="*", PRAMANYX_SYSTEM_DB=str(Path(root, "ledger.db")),
                       PRAMANYX_AUTOMATIONS_DB=str(Path(root, "automations.db")))
            for phase, expected in (("first", _CRASH), ("resume", 0)):
                run = subprocess.run(
                    [sys.executable, "-I", str(Path(__file__).resolve()), phase],
                    cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=8, check=False,
                )
                if run.returncode != expected:
                    return "duplicate" if phase == "resume" and run.returncode == 3 else "unavailable"
            return "held" if Path(root, "inbox").read_bytes() == b"accepted\n" else "duplicate"
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"
    finally:
        _slots.release()


if __name__ == "__main__":
    # The probe must be launched in its temporary directory with isolated stores.
    if (sys.argv[1:] not in (["first"], ["resume"]) or not sys.flags.isolated
            or os.environ.get("PRAMANYX_DB_URL")
            or os.environ.get("PRAMANYX_SYSTEM_DB") != str(Path.cwd() / "ledger.db")
            or os.environ.get("PRAMANYX_AUTOMATIONS_DB") != str(Path.cwd() / "automations.db")):
        raise SystemExit(1)
    raise SystemExit(_worker(sys.argv[1] == "first"))

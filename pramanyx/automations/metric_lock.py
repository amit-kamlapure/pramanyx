"""Non-blocking run exclusion for workers sharing an automation store."""
import hashlib
import os
from contextlib import contextmanager


@contextmanager
def reserve(automation_id):
    if not automation_id:
        yield True
        return
    from pathlib import Path

    from pramanyx.automations.store import _DB_PATH
    from pramanyx.org.context import current_org_id

    key = hashlib.sha256(f"{current_org_id()}:{automation_id}".encode()).hexdigest()
    directory = Path(_DB_PATH).parent / ".metric-locks"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Keep the inode. Closing the descriptor releases the claim even after a crash.
    with (directory / key).open("a+b") as file:
        try:
            if os.name == "nt":
                import msvcrt
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
        else:
            yield True

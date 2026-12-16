"""Reentrant writer lock shared by workers using the same override tree."""
import hashlib
import os
from contextlib import contextmanager
from functools import wraps
from threading import local

_thread = local()


def location(conn, schema):
    from pramanyx.ontology.overrides import _safe, _DRAFT_ROOT
    # Workers may use different mount points for the same shared data directory.
    key = hashlib.sha256(f"{_safe(conn)}/{_safe(schema)}".encode()).hexdigest()
    return _DRAFT_ROOT / ".releases" / key


def holds(conn, schema):
    return location(conn, schema) in getattr(_thread, "held", ())


@contextmanager
def exclusive(conn, schema):
    path = location(conn, schema)
    held = getattr(_thread, "held", None)
    if held is None:
        held = _thread.held = set()
    if path in held:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Never unlink the lock file. A waiting worker must acquire the same inode.
    with path.with_suffix(".lock").open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        held.add(path)
        try:
            yield
        finally:
            held.remove(path)


def serialized_edit(fn):
    @wraps(fn)
    def locked(conn, schema, *args, **kwargs):
        with exclusive(conn, schema):
            return fn(conn, schema, *args, **kwargs)

    return locked

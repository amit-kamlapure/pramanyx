"""Reentrant writer lock shared by workers using the same override tree."""
import os
from contextlib import contextmanager
from functools import wraps
from threading import local

_thread = local()


def location(conn, schema):
    from pramanyx.ontology.overrides import release_location
    return release_location(conn, schema)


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


def assurance_write(fn):
    """Serialize protected answer enrolment with candidate checks and the eventual write."""
    @wraps(fn)
    def locked(*args, **kwargs):
        with exclusive("answer-assurance", "registry"):
            return fn(*args, **kwargs)
    return locked


def serialized_edit(fn):
    @wraps(fn)
    def locked(conn, schema, *args, **kwargs):
        with exclusive(conn, schema):
            return fn(conn, schema, *args, **kwargs)

    return locked

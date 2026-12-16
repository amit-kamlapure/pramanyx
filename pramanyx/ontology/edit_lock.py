"""Serialize competing writers to a schema within one server process."""
from functools import wraps
from threading import RLock

_locks = tuple(RLock() for _ in range(128))


def serialized_edit(fn):
    @wraps(fn)
    def locked(conn, schema, *args, **kwargs):
        # Fixed stripes bound memory. Publishing calls the same writer recursively.
        with _locks[hash((conn, schema)) % len(_locks)]:
            return fn(conn, schema, *args, **kwargs)

    return locked

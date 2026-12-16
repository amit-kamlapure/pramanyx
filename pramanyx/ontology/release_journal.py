"""One durable, reviewed publication per scope, recoverable after process exit."""
from __future__ import annotations

import json
import os
from tempfile import NamedTemporaryFile
from pathlib import Path

from pramanyx.ontology.edit_lock import location


def read(conn, schema):
    path = location(conn, schema).with_suffix(".json")
    try:
        job = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if (job["connection"], job["schema"]) != (conn, schema):
        raise RuntimeError("Release checkpoint scope mismatch")
    return job


def _sync(directory):
    if os.name != "nt":
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write(conn, schema, job):
    path = location(conn, schema).with_suffix(".json")
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as stream:
        tmp = Path(stream.name)
        try:
            json.dump(job, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
        _sync(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def finish(conn, schema):
    path = location(conn, schema).with_suffix(".json")
    path.unlink(missing_ok=True)
    _sync(path.parent)


def require_idle(conn, schema):
    from pramanyx.ontology.release import ReleaseRefused
    job = read(conn, schema)
    if job and job["phase"] == "applying":
        raise ReleaseRefused("Resume the interrupted publication before editing this draft.")


def previous_view(conn, schema):
    """Keep the prior published version visible until the release record commits."""
    from pramanyx.ontology.overrides import OntologyOverride
    from pramanyx.ontology.release import current_id
    job = read(conn, schema)
    if job and job["phase"] == "applying" and current_id(conn, schema) == job["previous"]:
        return [OntologyOverride.model_validate(item) for item in job["before"]]
    return None

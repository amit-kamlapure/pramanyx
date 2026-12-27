"""Private MLflow pilot. No default tracking URI, installed model upload or remote fallback."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

from pramanyx.training import runs, serve


def _root():
    value = os.environ.get("PRAMANYX_ML_REGISTRY_DIR", "")
    if not value or not Path(value).is_absolute() or not Path(value).is_dir():
        raise HTTPException(409, "Configure a private local MLflow registry before releasing trained models.")
    return Path(value).resolve()


def _name(org, ws):
    return "pramanyx-responder-" + hashlib.sha256(json.dumps([org, ws]).encode()).hexdigest()


@contextmanager
def registry(org, ws):
    """Serialize the local pilot's alias writes across processes. Only this service may write this directory."""
    root = _root()
    name = _name(org, ws)
    try:
        import fcntl

        from mlflow import MlflowClient

        with (root / f"{name}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            uri = (root / "mlruns").as_uri()
            yield Registry(MlflowClient(tracking_uri=uri, registry_uri=uri), root, name)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Cannot verify the private MLflow registry. Review the release before retrying.") from exc


class Registry:
    def __init__(self, client, root, name):
        self.client = client
        self.root = root
        self.name = name

    def current(self):
        from mlflow.exceptions import MlflowException

        try:
            registered = self.client.get_registered_model(self.name)
        except MlflowException as exc:
            if exc.error_code != "RESOURCE_DOES_NOT_EXIST":
                raise
            return ""
        return str(registered.aliases.get("live", ""))

    def _source(self, release):
        return self.root / "builds" / self.name / release["publication"]

    def verify(self, version, release, *, files=True):
        record = self.client.get_model_version(self.name, version)
        source = self._source(release)
        if (record.status != "READY" or record.source != source.as_uri()
                or any(record.tags.get(k) != v for k, v in release.items())
                or (files and serve.fingerprint(serve.manifest(source)) != release["checkpoint"])):
            raise HTTPException(409, "The registered build no longer matches its evaluated version.")

    def stage(self, route):
        """Keep a self-contained checkpoint, never a reference to the mutable training output."""
        from mlflow.exceptions import MlflowException

        release = route.release
        try:
            self.client.get_registered_model(self.name)
        except MlflowException as exc:
            if exc.error_code != "RESOURCE_DOES_NOT_EXIST":
                raise
            self.client.create_registered_model(self.name)
        source = self._source(release)
        if not source.exists():
            model = next(m for m in runs.models() if m["artifact_id"] == release["publication"])
            folder = Path(model["dir"])
            snapshot = serve.manifest(folder)
            if serve.fingerprint(snapshot) != release["checkpoint"]:
                raise HTTPException(409, "Training files changed before registration. Evaluate a fresh build.")
            source.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
                for filename in [*snapshot["files"], *(["ollama_template.json"] if "template" in snapshot else [])]:
                    if (folder / filename).is_symlink():
                        raise HTTPException(409, "Registration requires local checkpoint files.")
                    shutil.copyfile(folder / filename, Path(tmp) / filename)
                if serve.fingerprint(serve.manifest(Path(tmp))) != release["checkpoint"]:
                    raise HTTPException(409, "The build changed during registration.")
                Path(tmp).rename(source)
        matches = self.client.search_model_versions(
            f"name = '{self.name}' AND tags.publication = '{release['publication']}'")
        if len(matches) > 1:
            raise HTTPException(409, "The registry has ambiguous publication versions.")
        model = matches[0] if matches else self.client.create_model_version(
            self.name, source.as_uri(), tags=release, await_creation_for=5)
        self.verify(model.version, release)
        return str(model.version)

    def move(self, before, after):
        if self.current() != before:
            raise HTTPException(409, "MLflow's live alias changed. Review the current version.")
        if after:
            self.client.set_registered_model_alias(self.name, "live", after)
        else:
            self.client.delete_registered_model_alias(self.name, "live")
        if self.current() != after:
            raise HTTPException(503, "Could not confirm the MLflow alias. Reconcile the registry before retrying.")

"""Keep active and reversible trained releases available through withdrawal."""
from contextlib import ExitStack, closing, contextmanager
import json
import os

from pramanyx.training import runs


def _registries(stack, org):
    """Take promotion's own locks, including workspaces with no deployment yet."""
    if not os.environ.get("PRAMANYX_ML_REGISTRY_DIR"):
        return {}  # Trained promotion requires the local registry.
    from pramanyx.db.backend import connect_store, is_postgres
    from pramanyx.evals import model_registry
    from pramanyx.workspace import store

    model_registry._root()
    ids = sorted(w.id for w in store.list_workspaces() if not w.is_default)
    registries = {ws: stack.enter_context(model_registry.registry(org, ws)) for ws in ids}
    # Fence creation of an unlisted workspace during removal. Take this only
    # after the registry locks, in the same order as a release's scope recheck.
    db = stack.enter_context(closing(connect_store(store._DB_PATH, dedicated=True)))
    stack.callback(db.rollback)
    db.execute("LOCK TABLE workspaces IN SHARE MODE" if is_postgres() else "BEGIN IMMEDIATE")
    rows = db.execute("SELECT id FROM workspaces WHERE org_id=? AND is_default=0", (org,))
    if sorted(row[0] for row in rows.fetchall()) != ids:
        raise runs.TrainingRefused("Workspaces changed. Review model deployment again.")
    return registries


def _pin(value, tag):
    if value is not None and not isinstance(value, str):
        raise ValueError("Invalid model pin")
    if value is not None and value.strip() == tag:
        raise runs.TrainingRefused("This model is still selected. Change its routing before withdrawal.")


def _defaults(org, tag):
    from pramanyx.llm import org_config, provider

    # Normal inference may fall back on a stale cache or a failed org read.
    # Check persisted model names independently, without selecting key columns.
    with closing(org_config._conn()) as db:
        row = db.execute("SELECT models FROM org_llm_config WHERE org_id=?", (org,)).fetchone()
    if row:
        for name in json.loads(row[0]).values():
            _pin(name, tag)
    # A broken runtime file also falls back silently during inference.
    # Check both the persisted selection and what this process still serves.
    try:
        config = json.loads(provider.config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        config = {}
    for name in config.get("models", {}).values():
        _pin(name, tag)
    backend = provider._active_backend()
    for role in provider.ROLES:
        _pin(provider._active_model(backend, role), tag)


def _sealed(key, sealed):
    from pramanyx.kernel import agents
    from pramanyx.secretvault import decrypt_secret, is_encrypted

    if not is_encrypted(sealed):
        raise ValueError("Unsealed deployment")
    record = json.loads(decrypt_secret(sealed))
    tenant, ws = record["scope"]
    if (not isinstance(tenant, str) or not tenant or not isinstance(ws, str) or not ws
            or key != f"{ws}:{agents.RESPONDER_ID}"):
        raise ValueError("Inconsistent deployment scope")
    return tenant, ws, record


def _history(org, key, row, model, registries):
    tenant, ws, history = _sealed(key, row["eval_release"])
    if tenant != org and ws in registries:
        raise ValueError("Deployment belongs to a different organization")
    last = history["events"][-1]
    restore = history["restore"]
    if (not history["active"] or history["active"] != last["version"]
            or last["action"] not in ("Promoted", "Rolled back")
            or (last["action"] == "Promoted") != (restore is not None)):
        raise ValueError("Inconsistent deployment")
    if restore is not None:
        if restore["version"] != last["previous"]:
            raise ValueError("Inconsistent restore target")
        _pin(restore["pin"], model["served_as"])
    if ("mlflow_version" not in row and "registered" not in history and "registered" not in (restore or {})
            and last.keys().isdisjoint({"registered", "release", "previous_release"})):
        return  # Ordinary, non-registry route.
    version = history["registered"]
    if not version or version != row["mlflow_version"] or version != last["registered"]:
        raise ValueError("Inconsistent registry version")
    # Older events retain provenance only. After rollback the displaced
    # publication no longer has a restore slot.
    required = [(version, last["release"])]
    if restore is not None:
        required.append((restore["registered"], last["previous_release"]))
    for registered, release in required:
        if not registered or not all(release[k] for k in ("publication", "checkpoint", "runtime")):
            raise ValueError("Incomplete publication")
        if release["publication"] == model["artifact_id"]:
            raise runs.TrainingRefused("This model is required for active routing or rollback.")
        if tenant == org:
            registries[ws].verify(registered, release, files=False)


def _check(org, model, registries):
    from pramanyx.evals import deployment
    from pramanyx.kernel import agents

    tag = model["served_as"]
    if not tag or not model["artifact_id"]:
        raise ValueError("Missing publication identity")
    _defaults(org, tag)
    ledger = agents._ledger()
    for key, marker in ledger.kv_load_all(deployment._PENDING).items():
        tenant, ws, _ = _sealed(key, marker)
        if tenant == org or ws in registries:
            raise runs.TrainingRefused("Reconcile the interrupted model release before withdrawing a model.")
    # effective_governance defaults to an empty override on read failure.
    rows = ledger.kv_load_all(agents._GOV_STORE)
    for key, row in rows.items():
        _pin(row.get("model"), tag)
        if "eval_release" in row or "mlflow_version" in row:
            _history(org, key, row, model, registries)
    for ws, registry in registries.items():
        row = rows.get(f"{ws}:{agents.RESPONDER_ID}", {})
        if registry.current() != row.get("mlflow_version", ""):
            raise ValueError("Unreconciled model alias")


@contextmanager
def unreferenced(org, number):
    # Close explicitly so the registry adapter does not translate a training
    # refusal or an archive failure into a registry error.
    with closing(ExitStack()) as stack:
        try:
            registries = _registries(stack, org)
            model = runs.get_model(number, org)
            if model is None:
                raise runs.TrainingRefused(f"there is no model {number}")
            if model["state"] != "draft" or model.get("served_as"):
                _check(org, model, registries)
        except runs.TrainingRefused:
            raise
        except Exception as exc:
            raise runs.TrainingRefused(
                "Cannot verify active models and rollback history. Resolve deployment state before withdrawal."
            ) from exc
        yield model

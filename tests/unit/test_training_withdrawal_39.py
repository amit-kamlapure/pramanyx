"""Private, synthetic releases. No compiler, model runtime, user or service."""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from threading import Event
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from pramanyx.evals import deployment, model_registry, release_review
from pramanyx.kernel import agents, lifecycle
from pramanyx.kernel.ledger import Ledger
from pramanyx.llm import org_config, provider
from pramanyx.secretvault import decrypt_secret, encrypt_secret
from pramanyx.training import runs, serve
from pramanyx.workspace import store
from tests.unit.test_own_model import trained as trained

WS = "other-workspace"
KEY = f"{WS}:{agents.RESPONDER_ID}"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    db = Ledger(tmp_path / "ledger.db")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: db))
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "workspaces.db")
    monkeypatch.setattr(org_config, "_DB_PATH", tmp_path / "org-config.db")
    monkeypatch.setattr(org_config, "_cache", {})
    monkeypatch.setattr(provider, "_CONFIG_PATH", tmp_path / "runtime.json")
    monkeypatch.setattr(provider, "_runtime", {})
    monkeypatch.delenv("PRAMANYX_ML_REGISTRY_DIR", raising=False)
    return db


@pytest.fixture
def build(isolated, trained, monkeypatch):
    removed = []
    monkeypatch.setattr(serve, "import_model", lambda *a, **kw: "a" * 64)
    monkeypatch.setattr(serve, "remove", lambda name: removed.append(name) or True)
    model = runs.publish(trained)
    tag = model["served_as"]
    return SimpleNamespace(db=isolated, number=trained, tag=tag, removed=removed,
                           release=serve.release(tag, verify=False))


def _blocked(b):
    with pytest.raises(runs.TrainingRefused):
        runs.withdraw(b.number)
    assert not b.removed
    assert runs.get_model(b.number)["artifact_id"] == b.release["publication"]


@pytest.mark.parametrize("scope", [agents._APP_SCOPE, WS])
def test_governance_pin_blocks_before_runtime_or_archive(build, scope):
    build.db.kv_put(agents._GOV_STORE, f"{scope}:{agents.RESPONDER_ID}", {"model": build.tag})
    _blocked(build)


@pytest.mark.parametrize("setting", ["PRAMANYX_CODER_MODEL", "PRAMANYX_NARRATOR_MODEL",
                                     "PRAMANYX_FAST_NARRATOR_MODEL"])
def test_inherited_default_blocks_even_without_governance(build, setting, monkeypatch):
    monkeypatch.setenv(setting, build.tag)
    _blocked(build)


def test_no_deployment_allows_withdrawal(build):
    assert runs.withdraw(build.number)["state"] == "archived"
    assert build.removed == [build.tag]


def test_different_publication_on_tag_is_not_removed(build, monkeypatch):
    monkeypatch.setattr(serve, "release", lambda name: dict(build.release, publication="other"))
    _blocked(build)


def test_never_published_build_may_be_archived(isolated, trained, monkeypatch):
    monkeypatch.setattr(serve, "remove", lambda name: pytest.fail("draft has no runtime"))
    assert runs.withdraw(trained)["state"] == "archived"


def test_persisted_selection_and_unreadable_config_override_empty_cache(build):
    provider.config_path().write_text("{")
    _blocked(build)
    provider.config_path().write_text(json.dumps({"models": {"coder": build.tag}}))
    _blocked(build)
    provider.config_path().write_text("{}")
    with closing(org_config._conn()) as db, db:
        db.execute("INSERT INTO org_llm_config(org_id,models) VALUES (?,?)",
                   ("default", json.dumps({"coder": build.tag})))
    _blocked(build)


@pytest.mark.parametrize("broken", [{"eval_release": "unsealed"}, {"eval_release": ""},
                                    {"mlflow_version": "2"}, {"model": []}])
def test_unknown_governance_refuses(build, broken):
    build.db.kv_put(agents._GOV_STORE, KEY, broken)
    _blocked(build)


def test_unreadable_store_and_pending_move_refuse(build, monkeypatch):
    with monkeypatch.context() as patch:
        def unavailable(*args):
            raise OSError("synthetic")
        patch.setattr(build.db, "kv_load_all", unavailable)
        _blocked(build)
    build.db.kv_put(deployment._PENDING, KEY, encrypt_secret(json.dumps({"scope": ["default", WS]})))
    _blocked(build)


@pytest.fixture
def pilot(build, tmp_path, monkeypatch):
    """Real workspace, release logic, file locks, sealed history and lifecycle.

    Synthetic runtime, registry contents and already completed review.
    """
    store.create_workspace("Synthetic", connection_ids=["fixture"], workspace_id=WS)
    root = tmp_path / "registry"
    root.mkdir()
    monkeypatch.setenv("PRAMANYX_ML_REGISTRY_DIR", str(root))
    baseline = serve.model_name("default", 2)
    lifecycle.record(runs.KIND, runs.natural_key("default", "base"), {
        "run_id": "base", "number": 2, "served_as": baseline, "checkpoint_digest": "b" * 64, "runtime_digest": "a" * 64,
    }, "published", org_id="default", by="synthetic")
    from pramanyx.db.connection import result_cache_tenancy

    reader = SimpleNamespace(scope=("default", WS, "user:synthetic", result_cache_tenancy() or ""),
                             traces=True, personal_release=True)
    monkeypatch.setattr(deployment.provider, "resolve_binding",
                        lambda role, model=None: ("ollama", model or baseline, "http://fixture.invalid"))
    # Keep the real double revalidation around the alias move. Supply a
    # previously signed fixture without writing any user grants.
    grants = {"user:synthetic": "requester-grant", "user:reviewer": "reviewer-grant"}
    monkeypatch.setattr(release_review, "_authority", lambda org, person: grants.get(person))
    monkeypatch.setattr(release_review, "_eligible", lambda reader, proposal: {"user:reviewer"})

    def reviewed(reader, conn, stamp, *args):
        old, _ = release_review._read(reader)
        now = time.time()
        proposal = {"id": "fixture", "scope": list(reader.scope[:2]), "stamp": stamp, "connection": conn,
                        "created": now, "expires": now + 3600, "decided": now, "requester": reader.scope[2],
                        "requester_authority": "requester-grant", "reviewer": "user:reviewer",
                        "reviewer_authority": "reviewer-grant"}
        release_review._write(reader, old, proposal)
        return proposal

    monkeypatch.setattr(release_review, "request_or_confirm", reviewed)
    # Replace only the client and registry contents. Use registry()'s real
    # exclusive file lock, including during the final binding recheck.
    monkeypatch.setitem(sys.modules, "mlflow", SimpleNamespace(MlflowClient=lambda **kw: None))
    versions = {"1": serve.release(baseline, verify=False), "2": build.release}
    fake = SimpleNamespace(alias="")

    def move(before, after):
        assert fake.alias == before
        fake.alias = after

    def verify(version, release, *, files):
        assert versions[version] == release

    fake.move = move
    fake.verify = verify
    fake.current = lambda: fake.alias
    fake.stage = lambda route: next(k for k, v in versions.items() if v == route.release)
    monkeypatch.setattr(model_registry, "Registry", lambda *args: fake)
    original = model_registry.registry
    entered = Event()

    @contextmanager
    def observed(org, ws):
        entered.set()
        with original(org, ws) as registry:
            yield registry

    monkeypatch.setattr(model_registry, "registry", observed)

    def change(rollback=False):
        stamp = deployment.routing_stamp(reader, "fixture")
        target = None if rollback else deployment.route("fixture", build.tag)
        return deployment.change(reader, "fixture", stamp, target=target, report_id="synthetic",
                                 gate={"verdict": "Passed"}, review_id="fixture")

    return SimpleNamespace(change=change, fake=fake, entered=entered, baseline=baseline, grants=grants)


@pytest.mark.parametrize("person", ["user:synthetic", "user:reviewer"])
def test_authority_changed_during_alias_write_restores_prior_version(build, pilot, monkeypatch, person):
    move = pilot.fake.move

    def revoke(before, after):
        move(before, after)
        pilot.grants.pop(person, None)

    monkeypatch.setattr(pilot.fake, "move", revoke)
    with pytest.raises(HTTPException, match="release authority changed"):
        pilot.change()
    assert not pilot.fake.alias
    assert not build.db.kv_get(agents._GOV_STORE, KEY)
    assert not build.removed


def test_sealed_inherited_rollback_then_only_current_publication_is_required(build, pilot):
    assert pilot.change()["action"] == "Promoted"
    _blocked(build)
    # No explicit pin for the inherited previous model, only its sealed identity.
    with pytest.raises(runs.TrainingRefused, match="rollback"):
        runs.withdraw(2)
    assert not build.removed
    assert pilot.change(rollback=True)["action"] == "Rolled back"
    assert "model" not in build.db.kv_get(agents._GOV_STORE, KEY)
    with pytest.raises(runs.TrainingRefused, match="active"):
        runs.withdraw(2)
    assert not build.removed
    assert runs.withdraw(build.number)["state"] == "archived"
    assert build.removed == [build.tag]


def test_unreconciled_alias_and_damaged_history_block_unpinned_withdrawal(build, pilot):
    pilot.change()
    pilot.change(rollback=True)
    pilot.fake.alias = "2"
    _blocked(build)
    pilot.fake.alias = "1"
    row = build.db.kv_get(agents._GOV_STORE, KEY)
    history = json.loads(decrypt_secret(row["eval_release"]))
    history["scope"][0] = "different"
    build.db.kv_put(agents._GOV_STORE, KEY, dict(row, eval_release=encrypt_secret(json.dumps(history))))
    _blocked(build)
    build.db.kv_put(agents._GOV_STORE, KEY, dict(row, eval_release=encrypt_secret("{}")))
    _blocked(build)


@pytest.mark.parametrize("promotion_first", [True, False])
def test_promotion_and_withdrawal_never_both_succeed(build, pilot, monkeypatch, promotion_first):
    paused, resume = Event(), Event()
    obj, method = (pilot.fake, "move") if promotion_first else (serve, "remove")
    original = getattr(obj, method)

    def pause(*args):
        paused.set()
        assert resume.wait(10)
        return original(*args)

    monkeypatch.setattr(obj, method, pause)

    def withdraw():
        return runs.withdraw(build.number)

    first, second = (pilot.change, withdraw) if promotion_first else (withdraw, pilot.change)
    with ThreadPoolExecutor(max_workers=2) as pool:
        winner = pool.submit(first)
        try:
            assert paused.wait(10)
            pilot.entered.clear()
            loser = pool.submit(second)
            assert pilot.entered.wait(10)
            assert not loser.done()
        finally:
            resume.set()
        result = winner.result(timeout=10)
        if promotion_first:
            assert result["action"] == "Promoted" and pilot.fake.alias == "2"
            with pytest.raises(runs.TrainingRefused):
                loser.result(timeout=10)
            assert not build.removed and runs.get_model(build.number)["state"] == "published"
        else:
            assert result["state"] == "archived" and build.removed == [build.tag]
            with pytest.raises(HTTPException) as refused:
                loser.result(timeout=10)
            assert refused.value.status_code == 409 and not pilot.fake.alias
            assert not build.db.kv_get(agents._GOV_STORE, KEY)

"""Secret-at-rest vault + action-trigger URL encryption.

Pins: encrypt/decrypt round-trip, legacy-plaintext back-compat (round-trips unchanged),
idempotent re-encrypt, masking, and that a saved trigger's URL is ciphertext on disk
but plaintext when loaded for the executor.
"""
from pramanyx.secretvault import (
    encrypt_secret, decrypt_secret, is_encrypted, is_masked, mask_secret,
)


class TestVault:
    def test_round_trip(self):
        c = encrypt_secret("https://hooks.slack.com/services/T0/B0/xoxb-supersecret")
        assert is_encrypted(c) and c.startswith("enc:v1:")
        assert decrypt_secret(c) == "https://hooks.slack.com/services/T0/B0/xoxb-supersecret"

    def test_legacy_plaintext_round_trips_unchanged(self):
        # a pre-encryption value (no prefix) must decrypt to itself — no migration needed
        assert decrypt_secret("https://old.example.com/hook") == "https://old.example.com/hook"
        assert is_encrypted("https://old.example.com/hook") is False

    def test_encrypt_is_idempotent(self):
        c = encrypt_secret("tok")
        assert encrypt_secret(c) == c            # already encrypted → unchanged
        assert decrypt_secret(c) == "tok"

    def test_empty_passthrough(self):
        assert encrypt_secret("") == "" and encrypt_secret(None) is None
        assert decrypt_secret("") == "" and decrypt_secret(None) is None

    def test_ciphertext_differs_from_plaintext(self):
        plain = "super-secret-token"
        assert plain not in encrypt_secret(plain)   # not stored in the clear

    def test_mask_url_keeps_host_hides_secret(self):
        m = mask_secret("https://hooks.slack.com/services/T0/B0/xoxb-supersecret")
        assert m.startswith("https://hooks.slack.com/")
        assert "xoxb-supersecret" not in m and "•" in m

    def test_mask_non_url(self):
        m = mask_secret("xoxb-abcdef123456")
        assert m.startswith("xoxb") and "•" in m and "123456" not in m

    def test_is_masked(self):
        assert is_masked(mask_secret("https://x.io/abc/secret")) is True
        assert is_masked("https://x.io/abc/secret") is False


class TestActionTriggerStore:
    def test_url_encrypted_at_rest_plaintext_on_load(self, tmp_path, monkeypatch):
        from pramanyx.util.json_store import JsonListStore
        import pramanyx.notifications.store as store
        from pramanyx.notifications.models import ActionTrigger
        # isolate the store to a temp file
        monkeypatch.setattr(store, "_triggers", JsonListStore(tmp_path / "triggers.json"))

        url = "https://hooks.slack.com/services/T1/B1/zzz-secret"
        saved = store.save_trigger(ActionTrigger(id="", name="t", type="slack", url=url))

        # on disk: ciphertext, not the plaintext URL
        raw = store._triggers.get(saved.id)
        assert is_encrypted(raw["url"]) and "zzz-secret" not in raw["url"]
        # loaded for the executor: plaintext URL restored
        assert store.get_trigger(saved.id).url == url

    def test_legacy_plaintext_trigger_still_loads(self, tmp_path, monkeypatch):
        from pramanyx.util.json_store import JsonListStore
        import pramanyx.notifications.store as store
        s = JsonListStore(tmp_path / "triggers.json")
        s.upsert({"id": "leg", "name": "old", "type": "webhook",
                  "url": "https://old.example.com/hook", "headers": {}, "enabled": True})
        monkeypatch.setattr(store, "_triggers", s)
        assert store.get_trigger("leg").url == "https://old.example.com/hook"

    def test_auth_headers_encrypted_non_secret_headers_plaintext(self, tmp_path, monkeypatch):
        from pramanyx.util.json_store import JsonListStore
        import pramanyx.notifications.store as store
        from pramanyx.notifications.models import ActionTrigger
        monkeypatch.setattr(store, "_triggers", JsonListStore(tmp_path / "t.json"))
        saved = store.save_trigger(ActionTrigger(
            id="", name="t", type="webhook", url="https://x.io/h",
            headers={"Authorization": "Bearer sk-secret", "Content-Type": "application/json"}))
        raw = store._triggers.get(saved.id)["headers"]
        assert is_encrypted(raw["Authorization"]) and "sk-secret" not in raw["Authorization"]
        assert raw["Content-Type"] == "application/json"          # non-secret untouched
        # loaded for the executor: decrypted
        assert store.get_trigger(saved.id).headers["Authorization"] == "Bearer sk-secret"

    def test_to_safe_dict_masks_only_secret_headers(self):
        from pramanyx.notifications.models import ActionTrigger
        safe = ActionTrigger(id="1", name="t", type="webhook", url="https://x.io/abc/secret",
                             headers={"Authorization": "Bearer sk-secret",
                                      "Content-Type": "application/json"}).to_safe_dict()
        assert "•" in safe["headers"]["Authorization"] and "sk-secret" not in safe["headers"]["Authorization"]
        assert safe["headers"]["Content-Type"] == "application/json"


class TestConnectorMetaSecrets:
    def test_secret_field_keys_excludes_dsn(self):
        from pramanyx.connectors.registry import secret_field_keys
        assert secret_field_keys("stripe") == {"secret_key"}
        assert secret_field_keys("snowflake") == {"password"}
        assert "dsn" not in secret_field_keys("postgres")   # dsn lives in the encrypted column

    def test_meta_secret_round_trip(self):
        from pramanyx.db.registry import _encrypt_meta, _decrypt_meta
        meta = {"secret_key": "sk_live_supersecret", "schema_name": "public"}
        enc = _encrypt_meta("stripe", meta)
        assert is_encrypted(enc["secret_key"]) and "supersecret" not in enc["secret_key"]
        assert enc["schema_name"] == "public"               # non-secret untouched
        assert _decrypt_meta(enc) == meta                   # exact round-trip

    def test_legacy_plaintext_meta_round_trips(self):
        from pramanyx.db.registry import _decrypt_meta
        # a pre-encryption meta (plaintext secret) must still read back unchanged
        assert _decrypt_meta({"secret_key": "sk_live_old", "x": 1}) == {"secret_key": "sk_live_old", "x": 1}


def test_an_undecryptable_value_is_never_handed_back_and_is_counted(monkeypatch):
    """A wrong key used to return the ciphertext, which travelled on as the credential — a
    Slack token, a Jira header, an MCP server's key — and the far side blamed the credential.
    It comes back empty and counted for /health; `readable` says which without decrypting;
    and the one model door that sent the stored key unasked now refuses it by name."""
    from cryptography.fernet import Fernet

    from pramanyx import secretvault as V
    from pramanyx.llm import models, provider

    foreign = "enc:v1:" + Fernet(Fernet.generate_key()).encrypt(b"xoxb-real-token").decode()
    before = V.unreadable_count()
    assert V.decrypt_secret(foreign) == ""
    assert V.unreadable_count() == before + 1
    assert V.readable(foreign) is False
    assert V.readable("plaintext") is True and V.readable(V.encrypt_secret("s3cret")) is True

    monkeypatch.setattr(provider, "_active_key", lambda _b: foreign)
    listed, error = models.fetch_live_models("gemini")
    assert listed == [] and "PRAMANYX_SECRET_KEY" in error and "nothing was sent" in error


def test_local_inference_reads_both_keys_and_refreshes_with_primary(tmp_path, monkeypatch):
    import json

    from cryptography.fernet import Fernet

    from pramanyx import secretvault as vault
    from pramanyx.llm import chatgpt_plan, provider

    primary, old, workspace = (Fernet.generate_key() for _ in range(3))
    models = tmp_path / "models.json"
    previous = tmp_path / "previous.key"
    previous.write_bytes(old + b"\n")
    monkeypatch.delenv("PRAMANYX_HOSTED", raising=False)
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", workspace.decode())
    monkeypatch.setenv("PRAMANYX_LLM_CONFIG_PATH", str(models))
    monkeypatch.setenv("PRAMANYX_INFERENCE_SECRET_KEY", primary.decode())
    monkeypatch.setenv("PRAMANYX_INFERENCE_PREVIOUS_KEY_FILE", str(previous))
    monkeypatch.setattr(provider, "_CONFIG_PATH", models)
    monkeypatch.setattr(provider, "_runtime", None)
    monkeypatch.setattr(provider, "_org_overlay", lambda: {})

    def sealed(key, text):
        return "enc:v1:" + Fernet(key).encrypt(text.encode()).decode()

    keys = {name: sealed(old, name) for name in ("gemini", "openrouter", "anthropic", "nvidia-nim")}
    session = {name: sealed(primary, name) for name in ("access_token", "refresh_token", "id_token")}
    models.write_text(json.dumps({"keys": keys, "chatgpt_plan": session}))
    original = models.read_bytes()
    for _ in range(2):
        provider.load_config()
        for name in keys:
            assert provider._key_state(name) == "set"
            assert provider.active_key(name) == name
        assert chatgpt_plan.status()["signed_in"]
        for field in session:
            assert chatgpt_plan._secret(chatgpt_plan._read(), field) == field
    assert models.read_bytes() == original
    assert not vault.readable(keys["gemini"])
    assert not vault.readable(session["access_token"])
    assert not vault.readable(sealed(workspace, "workspace"), inference_file=True)
    monkeypatch.setattr(provider, "_org_overlay", lambda: {"keys": keys})
    assert provider._key_state("gemini") == "unreadable"
    chatgpt_plan._store_tokens(session, {"refresh_token": "new"})
    assert Fernet(primary).decrypt(session["refresh_token"].removeprefix("enc:v1:").encode()) == b"new"

    for invalid in (b"bad", None):
        if invalid:
            previous.write_bytes(invalid)
        else:
            previous.unlink()
        assert not vault.readable(keys["gemini"], inference_file=True)
        assert chatgpt_plan._secret(session, "refresh_token") == "new"
    assert not previous.exists()


def test_previous_model_key_requires_explicit_local_inference_vault(monkeypatch, tmp_path):
    import pytest
    from cryptography.fernet import Fernet

    from pramanyx.secretvault import vault_cipher

    monkeypatch.setenv("PRAMANYX_INFERENCE_PREVIOUS_KEY_FILE", str(tmp_path / "old"))
    monkeypatch.delenv("PRAMANYX_INFERENCE_SECRET_KEY", raising=False)
    monkeypatch.setenv("PRAMANYX_LLM_CONFIG_PATH", str(tmp_path / "models.json"))
    monkeypatch.delenv("PRAMANYX_HOSTED", raising=False)
    with pytest.raises(RuntimeError, match="primary"):
        vault_cipher(inference_file=True)
    monkeypatch.setenv("PRAMANYX_INFERENCE_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_HOSTED", "1")
    with pytest.raises(RuntimeError, match="explicit local"):
        vault_cipher(inference_file=True)
    monkeypatch.delenv("PRAMANYX_HOSTED")
    monkeypatch.delenv("PRAMANYX_LLM_CONFIG_PATH")
    with pytest.raises(RuntimeError, match="explicit local"):
        vault_cipher(inference_file=True)

import json
import pytest
from scripts import local_doctor as doctor


@pytest.fixture
def safe(tmp_path):
    state = tmp_path.resolve() / "data"
    state.mkdir(mode=0o700)
    pem = state.parent / "issuer.pem"
    pem.write_text("placeholder file, checked for presence only")
    return dict(
        PRAMANYX_SKIP_DOTENV="1",
        PRAMANYX_DISABLE_SCHEDULERS="1",
        PRAMANYX_REQUIRE_IDENTITY="1",
        PRAMANYX_EMBED_BACKEND="disabled",
        PRAMANYX_CORS_ORIGINS="http://localhost:3001",
        PRAMANYX_PORT="18381",
        PRAMANYX_DEPLOYMENT_ORG="default",
        PRAMANYX_OIDC_ORG_CLAIM="tenant",
        PRAMANYX_OIDC_AUDIENCE="pipeline-ui",
        PRAMANYX_STATE_DIR=str(state),
        PRAMANYX_OIDC_ISSUER="https://127.0.0.1:9101",
        SSL_CERT_FILE=str(pem),
    )


def test_private_settings(safe):
    assert doctor.validate(safe)
    for key in safe:
        assert not doctor.validate(dict(safe, **{key: ""}))
    assert not doctor.validate(dict(safe, PRAMANYX_SECRET_KEY="hidden"))
    assert not doctor.validate(dict(safe, PRAMANYX_DISABLE_SCHEDULERS="0"))
    assert not doctor.validate(
        dict(safe, PRAMANYX_OIDC_ISSUER="https://127.0.0.1:9101@example.invalid")
    )


def test_only_fixed_fields():
    raw = {
        key: {"ok": True, "detail": "do not log"}
        for key in (
            "ledger",
            "migrations",
            "stores",
            "store_fallbacks",
            "secrets",
            "backups",
            "identity",
        )
    }
    raw["identity"].update(required=True, verified_by="oidc")
    raw["backups"]["ok"] = None
    raw["status"] = "ok"
    result = doctor.summarize(raw)
    assert result["ready"] and result["checks"]["backups"] == "inactive"
    assert "do not log" not in json.dumps(result)
    for key in raw:
        assert not doctor.summarize(dict(raw, **{key: None}))["ready"]
    raw["identity"]["required"] = False
    assert not doctor.summarize(raw)["ready"]

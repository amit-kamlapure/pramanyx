"""Only anonymous structured status from the loopback pilot. No redirects or inherited proxy."""

import argparse
import http.client
import json
from pathlib import Path
from urllib.parse import urlsplit


def validate(settings):
    """Require the closed local OIDC profile. Never echo a bad input or field name."""
    required = {
        "PRAMANYX_SKIP_DOTENV": "1",
        "PRAMANYX_DISABLE_SCHEDULERS": "1",
        "PRAMANYX_REQUIRE_IDENTITY": "1",
        "PRAMANYX_EMBED_BACKEND": "disabled",
        "PRAMANYX_CORS_ORIGINS": "http://localhost:3001",
        "PRAMANYX_PORT": "18381",
        "PRAMANYX_DEPLOYMENT_ORG": "default",
        "PRAMANYX_OIDC_ORG_CLAIM": "tenant",
        "PRAMANYX_OIDC_AUDIENCE": "pipeline-ui",
    }
    if not isinstance(settings, dict) or set(settings) != set(required) | {
        "PRAMANYX_OIDC_ISSUER",
        "PRAMANYX_STATE_DIR",
        "SSL_CERT_FILE",
    }:
        return False
    if not all(settings.get(k) == v for k, v in required.items()):
        return False
    if not all(type(v) is str and v and v.isprintable() for v in settings.values()):
        return False
    try:
        uri = urlsplit(settings["PRAMANYX_OIDC_ISSUER"])
        state = Path(settings["PRAMANYX_STATE_DIR"])
        pem = Path(settings["SSL_CERT_FILE"])
        return (
            uri.port is not None
            and uri.port >= 1024
            and settings["PRAMANYX_OIDC_ISSUER"] == f"https://127.0.0.1:{uri.port}"
            and state.is_absolute()
            and state.resolve(strict=True) == state
            and state.name == "data"
            and state.is_dir()
            and not state.stat().st_mode & 0o077
            and pem == state.parent / "issuer.pem"
            and pem.is_file()
            and not pem.is_symlink()
            and pem.stat().st_size > 0
        )
    except (ValueError, OSError, RuntimeError):
        return False


def summarize(raw):
    if type(raw) is not dict:
        return {"ready": False}
    checks = {}
    for key in (
        "ledger",
        "migrations",
        "stores",
        "secrets",
        "store_fallbacks",
        "identity",
        "backups",
    ):
        block = raw.get(key)
        checks[key] = isinstance(block, dict) and block.get("ok") is True
    identity = raw.get("identity")
    checks["identity"] = (
        checks["identity"]
        and identity.get("required") is True
        and identity.get("verified_by") == "oidc"
    )
    backup = raw.get("backups")
    if isinstance(backup, dict) and "ok" in backup and backup["ok"] is None:
        checks["backups"] = "inactive"
    return {
        "ready": raw.get("status") == "ok" and False not in checks.values(),
        "checks": checks,
    }


def check():
    conn = http.client.HTTPConnection("127.0.0.1", 18381, timeout=4)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        if response.status == 200:
            return summarize(json.loads(response.read(131073)))
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return {"ready": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        help="Validate local public settings without contacting the API",
    )
    args = parser.parse_args()
    if args.config:
        try:
            result = {"valid": validate(json.loads(args.config.read_text()))}
        except (OSError, ValueError, RecursionError):
            result = {"valid": False}
    else:
        result = check()
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("ready") or result.get("valid") else 1


if __name__ == "__main__":
    raise SystemExit(main())

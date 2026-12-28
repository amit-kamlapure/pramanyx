"""Initialize only an explicitly mounted, organization-bound data home."""
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

from cryptography.fernet import Fernet


def _initialize_installation(org, email):
    """Verify the live policy store and grant the designated owner only once."""
    from pramanyx.cloud.boundary import bind
    from pramanyx.cloud.releases import production
    from pramanyx.identity.provisioning import email_key
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.rbac import OWNER, store

    bind()  # Verify both the data home and the database before touching role grants.
    production()  # Refuse an unreadable published policy before accepting traffic.
    ledger = Ledger.default()
    if ledger.kv_get("cloud_install", "owner_initialized"):
        return
    if store.count_assignments(org) == 0:
        if not email:
            raise SystemExit("Set initial_owner_email in the installation secret before the first login")
        owner = email_key(email)
        store.assign_role(org, owner, OWNER)
        ledger.emit("cloud.owner_initialized", {"by": "installer", "user_id": owner})
    ledger.kv_put_if_absent("cloud_install", "owner_initialized", True)


def main():
    env = os.environ
    org = env["PRAMANYX_DEPLOYMENT_ORG"]
    home = Path("/srv/pramanyx")
    if not org.strip() or org.strip() != org or not home.is_mount():
        raise SystemExit("A mounted data home and an exact organization pin are required")
    if (home / ".deployment").read_text() != org or env["PRAMANYX_HOME"] != str(home):
        raise SystemExit("Incorrect installation volume")
    if (env["PRAMANYX_HOSTED"] != "1" or env["PRAMANYX_STATE_DIR"] != str(home / "state")
            or not env.get("PRAMANYX_STATE_VOLUME_ID")
            or not env["PRAMANYX_OIDC_ISSUER"].startswith("https://")
            or not env["PRAMANYX_BACKUP_BUCKET"] or not env["PRAMANYX_BACKUP_KMS_KEY"]):
        raise SystemExit("Incomplete hosted settings")
    secret = json.loads(Path("/run/install/app.json").read_text())
    if secret["organization"] != org:
        raise SystemExit("Incorrect installation secret")
    if "oidc" in secret and secret["oidc"] != {
        "issuer": env["PRAMANYX_OIDC_ISSUER"],
        "audience": env["PRAMANYX_OIDC_AUDIENCE"],
        "org_claim": env["PRAMANYX_OIDC_ORG_CLAIM"],
    }:
        raise SystemExit("OIDC settings do not match the installation")
    Fernet(secret["fernet_key"].encode())
    env["PRAMANYX_SECRET_KEY"] = secret["fernet_key"]
    if "scim_token" in secret:
        if secret["scim_token"] == secret.get("oidc_client_secret"):
            raise SystemExit("SCIM requires a dedicated token")
        env["PRAMANYX_SCIM_TOKEN"] = secret["scim_token"]
    elif env.get("PRAMANYX_SCIM_REQUIRED") == "1":
        raise SystemExit("Missing scim_token in the installation secret")
    if "oidc_client_secret" in secret:
        if not secret["oidc_client_secret"].strip() or secret.get("oidc_token_auth_method", "client_secret_basic") not in (
            "client_secret_basic", "client_secret_post"
        ):
            raise SystemExit("Invalid confidential client configuration")
        env["PRAMANYX_OIDC_CLIENT_SECRET"] = secret["oidc_client_secret"]
        env["PRAMANYX_OIDC_TOKEN_AUTH_METHOD"] = secret.get("oidc_token_auth_method", "client_secret_basic")
    elif secret.get("oidc_token_auth_method", "none") != "none":
        raise SystemExit("Missing OIDC client secret")
    env["PRAMANYX_DB_URL"] = (
        "postgresql://pramanyx:" + quote(secret["db_password"], safe="") + "@" + env["RDS_HOST"]
        + ":5432/pramanyx?sslmode=verify-full&sslrootcert=/etc/rds-ca.pem&connect_timeout=10"
    )
    # Auth and store modules may capture configuration at import time.
    from pramanyx.security.authz import check_deployment_org
    check_deployment_org()
    from pramanyx.db import home as data_home, migrate
    if not data_home.in_use() and not migrate.migrate(data_home.checkout_data()).ok:
        raise SystemExit("Data home initialization failed")
    migrate.ensure_moved()
    _initialize_installation(org, secret.get("initial_owner_email"))
    os.execv(sys.executable, [sys.executable, "-m", "uvicorn", "pramanyx.api:app", "--host", "127.0.0.1",
                              "--port", "8000", "--workers", "1", "--no-access-log", "--proxy-headers",
                              "--forwarded-allow-ips", "127.0.0.1", "--timeout-graceful-shutdown", "60"])


if __name__ == "__main__":
    main()

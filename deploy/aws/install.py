"""Operator workflow. Terraform never sees the contents of either secret."""
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def aws(*args, payload=None):
    raw = subprocess.check_output(["aws", *args, "--output", "json", "--no-cli-pager"],
                                  input=payload, stderr=subprocess.DEVNULL)
    return json.loads(raw or b"{}")


def verifier(password):
    """Give PostgreSQL a SCRAM verifier so DDL never contains a plaintext password."""
    def b64(data):
        return base64.b64encode(data).decode("ascii")

    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 32768)
    stored = hashlib.sha256(hmac.digest(key, b"Client Key", "sha256")).digest()
    server = hmac.digest(key, b"Server Key", "sha256")
    return f"SCRAM-SHA-256$32768:{b64(salt)}${b64(stored)}:{b64(server)}"


def bootstrap(stack, ca, password):
    instance = stack["instance"]
    for _ in range(80):
        status = aws("ssm", "describe-instance-information", "--filters", f"Key=InstanceIds,Values={instance}")
        if any(i["PingStatus"] == "Online" for i in status["InstanceInformationList"]):
            break
        time.sleep(10)
    else:
        raise SystemExit("Host did not register with Systems Manager. Check network endpoints and AMI.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    params = {"host": [stack["host"]], "portNumber": ["5432"], "localPortNumber": [port]}
    tunnel = subprocess.Popen(["aws", "ssm", "start-session", "--target", instance, "--document-name",
                               "AWS-StartPortForwardingSessionToRemoteHost", "--parameters", json.dumps(params)],
                              start_new_session=True, stdout=subprocess.DEVNULL)
    try:
        master = json.loads(aws("secretsmanager", "get-secret-value", "--secret-id", stack["master"])["SecretString"])
        pg = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        pg.update(PGHOST=stack["host"], PGHOSTADDR="127.0.0.1", PGPORT=port, PGDATABASE="pramanyx",
                  PGUSER="installadmin", PGPASSWORD=master["password"], PGSSLROOTCERT=str(ca),
                  PGSSLMODE="verify-full", PGCONNECT_TIMEOUT="6", PGGSSENCMODE="disable")
        sql = rf"""
BEGIN;
SELECT pg_advisory_xact_lock(712386);
SELECT 'CREATE ROLE pramanyx LOGIN' WHERE NOT EXISTS
    (SELECT 1 FROM pg_roles WHERE rolname = 'pramanyx') \gexec
ALTER ROLE pramanyx LOGIN NOCREATEDB NOCREATEROLE PASSWORD '{verifier(password)}';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT, CREATE, TEMPORARY ON DATABASE pramanyx TO pramanyx;
GRANT USAGE, CREATE ON SCHEMA public TO pramanyx;
COMMIT;
"""
        for _ in range(24):
            if tunnel.poll() is not None:
                raise SystemExit("SSM forwarding session ended before setup.")
            result = subprocess.run(["psql", "-X", "-w", "-q", "-v", "ON_ERROR_STOP=1"], input=sql.encode(),
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=pg)
            if result.returncode == 0:
                return
            if result.returncode == 3:
                raise SystemExit("RDS refused the dedicated application role setup.")
            time.sleep(3)
        raise SystemExit("Check SSM forwarding, RDS certificate and network access.")
    finally:
        if tunnel.poll() is None:
            os.killpg(tunnel.pid, signal.SIGTERM)
            tunnel.wait(timeout=15)


def current_secret(arn):
    ref = ["--secret-id", arn]
    versions = aws("secretsmanager", "list-secret-version-ids", *ref, "--include-deprecated")
    if not versions["Versions"]:
        return None
    return json.loads(aws("secretsmanager", "get-secret-value", *ref)["SecretString"])


def prepare_secret(args, cfg, existing):
    org = cfg["deployment_org"]
    if existing is not None:
        if existing["organization"] != org or existing.get("oidc", cfg["oidc"]) != cfg["oidc"]:
            raise SystemExit("Organization or issuer configuration changed. Use a fresh stack and backend key.")
        if args.client_secret_file or args.scim_token_file or args.initial_owner_email:
            raise SystemExit("Existing installation. Omit first-install flags and rotate secrets in Secrets Manager.")
        secret = existing
    else:
        owner = args.initial_owner_email or ""
        if len(owner) > 254 or not re.fullmatch(r"[^@:\s\x00-\x1f]+@[^@:\s\x00-\x1f]+\.[^@:\s\x00-\x1f]+", owner):
            raise SystemExit("Supply the verified sign-in address with --initial-owner-email.")
        secret = dict(organization=org, oidc=cfg["oidc"], initial_owner_email=owner.lower(),
                      db_password=secrets.token_urlsafe(36),
                      fernet_key=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
        if args.client_secret_file:
            value = args.client_secret_file.read_text(encoding="utf-8").rstrip("\r\n")
            if not value.strip():
                raise SystemExit("Client secret file is empty.")
            secret.update(oidc_client_secret=value, oidc_token_auth_method=args.token_method)
        if args.scim_token_file:
            secret["scim_token"] = args.scim_token_file.read_text(encoding="ascii").rstrip("\r\n")
    if cfg.get("scim_required", False) != ("scim_token" in secret):
        raise SystemExit("Configure scim_required and the SCIM token together. Use --scim-token-file on first install.")
    if "scim_token" in secret:
        token = secret["scim_token"]
        if (not isinstance(token, str) or len(token) < 32 or not token.isascii() or not token.isprintable()
                or " " in token or token == secret.get("oidc_client_secret")):
            raise SystemExit("Use a separate random SCIM bearer with 32+ printable ASCII characters and no spaces.")
    return secret


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("settings", type=Path)
    parser.add_argument("--backend", required=True, type=Path)
    parser.add_argument("--ca", required=True, type=Path)
    parser.add_argument("--client-secret-file", type=Path)
    parser.add_argument("--scim-token-file", type=Path)
    parser.add_argument("--initial-owner-email")
    parser.add_argument("--token-method", choices=["client_secret_basic", "client_secret_post"],
                        default="client_secret_basic")
    args = parser.parse_args()
    os.umask(0o077)
    for command in ("terraform", "aws", "session-manager-plugin", "psql"):
        if not shutil.which(command):
            raise SystemExit(f"Missing {command}")
    cfg = json.loads(args.settings.read_text())
    org = cfg["deployment_org"]
    if not org or org.strip() != org or not args.ca.is_file():
        raise SystemExit("Supply the exact deployment organization and trusted RDS CA bundle.")
    os.environ.update(AWS_REGION=cfg["region"], AWS_DEFAULT_REGION=cfg["region"], AWS_PAGER="")
    tf = ["terraform", f"-chdir={ROOT}"]
    subprocess.run([*tf, "init", "-reconfigure", f"-backend-config={args.backend.resolve()}"], check=True)
    outputs = json.loads(subprocess.check_output([*tf, "output", "-json"]))
    prior = outputs.get("installation", {}).get("value")
    existing = current_secret(prior["secret"]) if prior else None
    secret = prepare_secret(args, cfg, existing)
    subprocess.run([*tf, "apply", f"-var-file={args.settings.resolve()}"], check=True)
    stack = json.loads(subprocess.check_output([*tf, "output", "-json", "installation"]))
    if (prior and stack["secret"] != prior["secret"]) or current_secret(stack["secret"]) != existing:
        raise SystemExit("Installation secret changed during apply. Review the stack before retrying.")
    if existing is None:
        # A new installation cannot start before its dedicated role exists.
        bootstrap(stack, args.ca.resolve(), secret["db_password"])
        aws("secretsmanager", "put-secret-value", "--secret-id", stack["secret"], "--secret-string", "file:///dev/stdin",
            payload=json.dumps(secret).encode())
    for _ in range(90):
        state = aws("elbv2", "describe-target-health", "--target-group-arn", stack["target"])
        if any(t["Target"]["Id"] == stack["instance"] and t["TargetHealth"]["State"] == "healthy"
               for t in state["TargetHealthDescriptions"]):
            print("Application target healthy", stack["ui"])
            return
        time.sleep(10)
    raise SystemExit("Target did not become healthy. Inspect pramanyx.service through Session Manager.")


if __name__ == "__main__":
    main()

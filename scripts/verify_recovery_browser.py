"""Chrome hosted recovery rehearsal with a temporary HTTPS issuer and isolated API."""

import base64
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from playwright.sync_api import sync_playwright
from verify_deployment_boundary_52 import ME, OWNER, USERS, installation
from verify_identity_ui import secure_provider


def run(root):
    installation(root)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="local", alg="RS256", use="sig")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"https://127.0.0.1:{port}"
    callback = origin + "/auth/oidc/callback"
    codes = {}

    def ticket(nonce):
        now = int(time.time())
        return jwt.encode(
            {
                "sub": "synthetic-owner",
                "email": OWNER,
                "email_verified": True,
                "tenant": "default",
                "iss": issuer,
                "aud": "local52",
                "iat": now,
                "exp": now + 180,
                "nonce": nonce,
            },
            key,
            algorithm="RS256",
            headers={"kid": "local"},
        )

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, data):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/.well-known/openid-configuration":
                self.reply(
                    {
                        "issuer": issuer,
                        "jwks_uri": issuer + "/keys",
                        "authorization_endpoint": issuer + "/sign-in",
                        "token_endpoint": issuer + "/token",
                    }
                )
            elif url.path == "/keys":
                self.reply({"keys": [jwk]})
            elif url.path == "/sign-in":
                params = parse_qs(url.query)
                assert params["redirect_uri"] == [callback] and params[
                    "code_challenge_method"
                ] == ["S256"]
                code = secrets.token_urlsafe()
                codes[code] = params
                destination = (
                    callback
                    + "?"
                    + urlencode({"state": params["state"][0], "code": code})
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    f'<a href="{destination}">Sign in to test workspace</a>'.encode()
                )
            else:
                self.send_error(404)

        def do_POST(self):
            assert self.path == "/token"
            form = parse_qs(
                self.rfile.read(int(self.headers["Content-Length"])).decode()
            )
            params = codes.pop(form["code"][0])
            verifier_hash = hashlib.sha256(form["code_verifier"][0].encode()).digest()
            assert (
                base64.urlsafe_b64encode(verifier_hash).rstrip(b"=").decode()
                == params["code_challenge"][0]
            )
            self.reply({"id_token": ticket(params["nonce"][0])})

    with (
        ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server,
        sync_playwright() as pw,
    ):
        issuer = f"https://127.0.0.1:{server.server_port}"
        chain = secure_provider(server, root)
        scim = secrets.token_urlsafe(40)
        env = {
            "PATH": os.defpath,
            "HOME": str(root),
            "TMPDIR": str(root / "tmp"),
            "PRAMANYX_SKIP_DOTENV": "1",
            "PRAMANYX_DISABLE_SCHEDULERS": "1",
            "PRAMANYX_EMBED_BACKEND": "disabled",
            "PRAMANYX_STATE_DIR": str(root / "data"),
            "PRAMANYX_HOSTED": "1",
            "PRAMANYX_STATE_VOLUME_ID": "vol-11111111111111111",
            "PRAMANYX_REQUIRE_IDENTITY": "1",
            "PRAMANYX_SCIM_REQUIRED": "1",
            "PRAMANYX_SCIM_TOKEN": scim,
            "PRAMANYX_DEPLOYMENT_ORG": "default",
            "PRAMANYX_SECRET_KEY": Fernet.generate_key().decode(),
            "PRAMANYX_RBAC_AUTO_BOOTSTRAP": "0",
            "PRAMANYX_OIDC_ISSUER": issuer,
            "PRAMANYX_OIDC_AUDIENCE": "local52",
            "PRAMANYX_OIDC_ORG_CLAIM": "tenant",
            "PRAMANYX_WEB_URL": origin,
            "PRAMANYX_CORS_ORIGINS": origin,
            "PRAMANYX_OIDC_REDIRECT_URI": callback,
            "SSL_CERT_FILE": chain,
            "REQUESTS_CA_BUNDLE": chain,
            "PRAMANYX_LLM_MODEL_FETCH": "0",
            "PRAMANYX_AUTOSEED": "0",
            "OLLAMA_BASE_URL": "http://127.0.0.1:1",
        }

        def offline(code, payload=None):
            prefix = "import json,sys;from pramanyx.cloud import recovery_gate as gate;"
            return subprocess.check_output(
                [sys.executable, "-B", "-c", prefix + code],
                cwd=root,
                env=env,
                input=json.dumps(payload),
                text=True,
                timeout=40,
            ).strip()

        @contextmanager
        def serve(blocked=False):
            with (root / "server.log").open("w+") as log:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "uvicorn",
                        "pramanyx.api:app",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(port),
                        "--ssl-keyfile",
                        str(root / "tls.key"),
                        "--ssl-certfile",
                        chain,
                        "--no-access-log",
                        "--timeout-graceful-shutdown",
                        "3",
                    ],
                    cwd=root,
                    env=env,
                    stdout=log,
                    stderr=log,
                )
                try:
                    deadline = time.monotonic() + 55
                    while "Uvicorn running on" not in (root / "server.log").read_text():
                        if proc.poll() is not None:
                            assert (
                                blocked
                                and "administrator reconciliation"
                                in (root / "server.log").read_text()
                            )
                            break
                        assert time.monotonic() < deadline
                        time.sleep(0.15)
                    else:
                        assert not blocked
                    yield
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=5)
                            raise

        offline(
            f"from deploy.api_entry import _initialize_installation;_initialize_installation('default',{OWNER!r})"
        )
        browser = pw.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(ignore_https_errors=True)
        context.route(
            "**/*",
            lambda route: (
                route.continue_()
                if urlsplit(route.request.url).hostname == "127.0.0.1"
                else route.abort()
            ),
        )
        page = context.new_page()

        def login():
            page.goto(origin + "/auth/oidc/login")
            page.get_by_role("link").click()
            assert page.url == origin + "/"
            response = page.goto(origin + ME)
            assert response.status == 200 and response.json()["roles"] == ["owner"]

        with serve():
            created = context.request.post(
                origin + USERS,
                headers={"Authorization": "Bearer " + scim},
                data={"userName": OWNER, "active": True},
            )
            assert created.status == 201, created.status
            time.sleep(1.1)
            login()
            grant = context.request.post(origin + "/auth/delegation")
            # Local Coworker routes are deliberately closed on hosted stacks.
            assert grant.status == 404
            page.goto(origin + "/auth/oidc/login")
            page.get_by_role("link").wait_for()
        print(
            "PASS signed Chrome, local delegation endpoint disabled and pending sign-in"
        )
        previous = offline(
            f"from pramanyx.security import delegation; print(delegation.mint({OWNER!r},'default')[0])"
        )
        headers = {"X-Pramanyx-Delegation": previous}
        reference = json.loads(offline("print(json.dumps(gate.inventory('default')))"))
        shutil.copytree(root / "data", root / "replacement")
        env["PRAMANYX_STATE_DIR"] = str(root / "replacement")
        env["PRAMANYX_STATE_VOLUME_ID"] = "vol-22222222222222222"
        with serve(blocked=True):
            print("PASS a copied volume cannot start even before manual quarantine")
        generation = offline("gate.quarantine_snapshot();print(gate.generation())")
        with serve(blocked=True):
            print("PASS startup refused before review")
        time.sleep(1.1)
        offline(
            "gate.approve(*json.load(sys.stdin))",
            [
                {
                    "reviewer": OWNER,
                    "current_access": reference,
                    "generation": generation,
                },
                ticket("review"),
            ],
        )
        with serve():
            assert context.request.get(origin + ME).status == 401
            assert context.request.get(origin + ME, headers=headers).status == 401
            page.get_by_role("link").click()
            assert (
                "signin=failed" in page.url
                and context.request.get(origin + ME).status == 401
            )
            login()
            print(
                "PASS restored session, delegation and incomplete login denied, fresh callback accepted"
            )
        with serve():
            assert page.goto(origin + ME).status == 200
            assert context.request.get(origin + ME, headers=headers).status == 401
            print(
                "PASS new session retained across ordinary restart, old delegation still invalid"
            )
        browser.close()
        server.shutdown()


if __name__ == "__main__":
    assert __debug__ and Path.cwd().resolve().is_relative_to(Path("/private/tmp"))
    with tempfile.TemporaryDirectory(prefix="restore-chrome-") as temp:
        run(Path(temp))

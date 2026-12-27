"""OIDC code flow. Only the browser holds the verifier. The ledger holds its S256 challenge."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import time
from urllib.parse import parse_qsl, quote_plus, urlencode, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from pramanyx.kernel.ledger import Ledger
from pramanyx.security import oidc, sessions
from pramanyx.security.authz import check_deployment_org

router = APIRouter(prefix="/auth/oidc")
_COOKIE = "__Host-pramanyx-pkce"
_STORE = "oidc_flows"
_WINDOW = 300
_LOG = logging.getLogger(__name__)


def _urls():
    if not oidc.hosted():
        raise HTTPException(404, "Hosted login is disabled")
    check_deployment_org()
    return oidc.hosted_urls()


def _challenge(value):
    digest = hashlib.sha256(value.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _url(endpoint, params):
    parts = urlsplit(oidc.https_url(endpoint))
    existing = parse_qsl(parts.query, keep_blank_values=True)
    if any(k in params for k, _ in existing):
        raise oidc.OidcError("Conflicting endpoint parameters")
    return parts._replace(query=urlencode(existing + list(params.items()))).geturl()


def _redirect(url):
    return RedirectResponse(url, status_code=303, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })


def _client():
    from pramanyx.cloud.recovery_gate import generation
    client = [oidc.issuer(), oidc.audience(), os.getenv("PRAMANYX_DEPLOYMENT_ORG"),
              os.getenv("PRAMANYX_OIDC_ORG_CLAIM"), os.getenv("PRAMANYX_OIDC_REDIRECT_URI")]
    epoch = generation()
    return client + [epoch] if epoch else client


@router.get("/login")
def login():
    origin, callback = _urls()
    import requests

    state, verifier, nonce = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = _challenge(verifier)
    try:
        metadata = oidc.discovery()
        if ("S256" not in metadata.get("code_challenge_methods_supported", ["S256"])
                or "code" not in metadata.get("response_types_supported", ["code"])):
            raise oidc.OidcError("The provider must support code and S256")
        target = _url(metadata.get("authorization_endpoint", ""), {
            "client_id": oidc.audience(), "redirect_uri": callback, "response_type": "code",
            "scope": "openid email profile", "state": state, "nonce": nonce,
            "code_challenge": challenge, "code_challenge_method": "S256",
        })
    except (oidc.OidcError, requests.RequestException, ValueError, TypeError) as exc:
        _LOG.warning("Login discovery failed (%s)", type(exc).__name__)
        return _redirect(origin + "/?signin=failed")
    Ledger.default().kv_put(_STORE, _challenge(state), {
        "challenge": challenge, "nonce": nonce, "client": _client(), "expires": time.time() + _WINDOW,
    }, max_entries=4096)
    response = _redirect(target)
    response.set_cookie(_COOKIE, verifier, secure=True, httponly=True, samesite="lax", path="/", max_age=_WINDOW)
    return response


def _exchange(code, verifier, callback):
    import requests

    metadata = oidc.discovery()
    secret = os.getenv("PRAMANYX_OIDC_CLIENT_SECRET")
    method = os.getenv("PRAMANYX_OIDC_TOKEN_AUTH_METHOD", "client_secret_basic" if secret else "none")
    data = {"grant_type": "authorization_code", "code": code,
            "redirect_uri": callback, "code_verifier": verifier}
    auth = None
    if method not in metadata.get("token_endpoint_auth_methods_supported", [method]):
        raise oidc.OidcError("Unsupported client authentication")
    if secret and method == "client_secret_basic":
        auth = (quote_plus(oidc.audience()), quote_plus(secret))
    elif secret and method == "client_secret_post":
        data.update(client_id=oidc.audience(), client_secret=secret)
    elif not secret and method == "none":
        data.update(client_id=oidc.audience())
    else:
        raise oidc.OidcError("Invalid client authentication settings")
    response = requests.post(oidc.https_url(metadata.get("token_endpoint", "")), data=data, auth=auth,
                             timeout=10, allow_redirects=False, headers={"Accept": "application/json"})
    if response.status_code != 200:
        raise oidc.OidcError("Code exchange failed")
    tokens = response.json()
    if not isinstance(tokens, dict) or not isinstance(tokens.get("id_token"), str) or "error" in tokens:
        raise oidc.OidcError("Missing ID token")
    return oidc.verify(tokens["id_token"])


@router.get("/callback")
def callback(request: Request):
    origin, redirect_uri = _urls()
    import requests

    params = request.query_params
    verifier = request.cookies.get(_COOKIE)
    state = params.get("state")
    failure = _redirect(origin + "/?signin=failed")
    if not state or not verifier or len(params.getlist("state")) != 1:
        return failure
    ledger = Ledger.default()
    key = _challenge(state)
    flow = ledger.kv_get(_STORE, key)
    if (not flow or flow["client"] != _client() or flow["expires"] <= time.time()
            or not hmac.compare_digest(flow["challenge"], _challenge(verifier))
            or not ledger.kv_delete_if(_STORE, key, flow)):
        return failure
    failure.delete_cookie(_COOKIE, secure=True, httponly=True)
    if ("error" in params or len(params.getlist("code")) != 1 or not params["code"]
            or params.get("iss", oidc.issuer()) != oidc.issuer()):
        return failure
    try:
        claims = _exchange(params["code"], verifier, redirect_uri)
        nonce = claims.get("nonce")
        if not isinstance(nonce, str) or not hmac.compare_digest(nonce.encode(), flow["nonce"].encode()):
            raise oidc.OidcError("Invalid nonce")
        principal = oidc.principal_of(claims)
    except (oidc.OidcError, requests.RequestException, ValueError, TypeError) as exc:
        _LOG.warning("OIDC callback refused (%s)", type(exc).__name__)
        return failure
    sessions.revoke(request.cookies.get(sessions.COOKIE))
    secret, _ = sessions.mint(principal, issued_at=claims["iat"])
    response = _redirect(origin + "/")
    response.delete_cookie(_COOKIE, secure=True, httponly=True)
    response.set_cookie(sessions.COOKIE, secret, max_age=sessions.TTL_S, secure=True, httponly=True,
                        samesite="lax", path="/")
    return response


@router.post("/logout")
def logout(request: Request):
    origin, _ = _urls()
    import requests

    if request.headers.get("origin") != origin:
        raise HTTPException(403, "Sign out from this deployment")
    sessions.revoke(request.cookies.get(sessions.COOKIE))
    target = origin + "/"
    try:
        endpoint = oidc.discovery().get("end_session_endpoint")
        if endpoint:
            target = _url(endpoint, {"client_id": oidc.audience(), "post_logout_redirect_uri": target})
    except (oidc.OidcError, requests.RequestException, ValueError, TypeError) as exc:
        _LOG.warning("Provider logout unavailable (%s)", type(exc).__name__)
    response = _redirect(target)
    for name in (_COOKIE, sessions.COOKIE):
        response.delete_cookie(name, secure=True, httponly=True)
    return response

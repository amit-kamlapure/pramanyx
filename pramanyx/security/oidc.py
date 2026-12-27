"""OIDC bearer verification — the production half of the identity seam (VA-10).

``security/authz.resolve_principal`` has carried its own warrant since SEC-01: *"a
production deployment MUST derive the org from an authenticated identity (JWT / OIDC /
mTLS) so the caller cannot simply claim an org."* This module is that derivation,
decided 2026-09-06 (§6 item 11, the user's call: OIDC).

**No IdP is hardcoded** — the same law as model ids. The issuer is configuration, and
everything provider-specific is read from the issuer's own discovery document
(``/.well-known/openid-configuration`` → ``jwks_uri``), so Google Workspace, Azure AD,
Okta, Auth0 and Keycloak are all the same deployment with different env values:

    PRAMANYX_OIDC_ISSUER      the token issuer, e.g. https://accounts.google.com
    PRAMANYX_OIDC_AUDIENCE    the client id tokens must be minted for (REQUIRED with
                            the issuer — verification without an audience check would
                            accept any token the IdP ever minted for anything)
    PRAMANYX_OIDC_ORG_CLAIM   optional: a claim carrying the tenant. Unset → every
                            verified user lands in PRAMANYX_OIDC_DEFAULT_ORG
                            (default "default") — the single-org deployment shape.

Laws:

- **Fail closed.** A malformed, expired, unsigned, wrong-audience or wrong-issuer
  token verifies as NOTHING — never as a downgraded identity. And while an issuer is
  configured, the transitional ``X-Pramanyx-*`` header seam stops resolving identity
  under ``PRAMANYX_REQUIRE_IDENTITY`` — the spoofable path and the verified path must
  not coexist (the ``mallory`` demonstration of 2026-09-04 is the argument).
- **Config is read per call**, never at import — the third import-time-freeze
  (``vocabulary._ROOT``) bought this rule. The JWKS client cache is keyed by the
  issuer VALUE, so a changed env takes effect on the next request.
- **The user id is the stable subject**, ``sub``, with ``email`` preferred when the
  IdP provides it (analytics group by this string; an email reads, a sub does not).

Env reads ride ``os.environ`` directly like ``require_identity_enabled`` does, and for
the same stated reason: an auth switch should require a restart, not a runtime toggle.
"""
from __future__ import annotations

import os
import time
from functools import lru_cache
from typing import Any, Optional
from urllib.parse import urlsplit

from pramanyx.security.authz import Principal

_ALGORITHMS = ("RS256", "RS384", "RS512", "ES256", "ES384")

#: JWKS clients keyed by the discovered endpoint. PyJWT expires the key set.
_JWKS_CLIENTS: dict[str, Any] = {}


class OidcError(Exception):
    """A bearer token this deployment must not accept, with the reason."""


def issuer() -> str:
    value = (os.environ.get("PRAMANYX_OIDC_ISSUER") or "").strip()
    return value if hosted() or "PRAMANYX_SCIM_TOKEN" in os.environ else value.rstrip("/")


def hosted() -> bool:
    return "PRAMANYX_OIDC_REDIRECT_URI" in os.environ


def https_url(value: str) -> str:
    if not isinstance(value, str) or "\\" in value or any(ord(c) <= 32 for c in value):
        raise OidcError("Invalid identity provider URL")
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.fragment:
        raise OidcError("Authentication requires HTTPS URLs without userinfo or fragments")
    return value


def hosted_urls() -> tuple[str, str]:
    origin = https_url(os.getenv("PRAMANYX_WEB_URL", "").rstrip("/"))
    callback = https_url(os.getenv("PRAMANYX_OIDC_REDIRECT_URI", ""))
    if (not os.getenv("PRAMANYX_DEPLOYMENT_ORG") or urlsplit(origin).path or urlsplit(origin).query
            or not callback.startswith(origin + "/") or not callback.endswith("/auth/oidc/callback")
            or urlsplit(callback).query or urlsplit(https_url(issuer())).query):
        raise OidcError("Set one deployment organization, HTTPS web origin, issuer and same-origin callback")
    return origin, callback


def audience() -> str:
    return (os.environ.get("PRAMANYX_OIDC_AUDIENCE") or "").strip()


def configured() -> bool:
    """Whether OIDC verification is in force for this process."""
    return bool(issuer())


def bearer_token(authorization: Optional[str]) -> Optional[str]:
    """The JWT carried by an ``Authorization`` header, or None.

    Only a JWT-SHAPED bearer (three dot-separated segments) counts: other bearers on
    this API are real and must pass through untouched — ``/cron/tick`` authenticates
    with ``Bearer $CRON_SECRET`` and the webhook door with its per-chain token.
    """
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = value.strip()
    return token if token.count(".") == 2 and all(token.split(".")) else None


@lru_cache(maxsize=8)
def _metadata(iss: str, bucket: int) -> dict:
    import requests

    resp = requests.get(https_url(iss).rstrip("/") + "/.well-known/openid-configuration",
                        timeout=8, allow_redirects=False)
    if resp.status_code != 200:
        raise OidcError("OIDC discovery unavailable")
    data = resp.json()
    if not isinstance(data, dict) or data.get("issuer") != iss:
        raise OidcError("Discovery issuer mismatch")
    https_url(data.get("jwks_uri", ""))
    return data


def discovery() -> dict:
    return _metadata(issuer(), int(time.time()) // 300)


def _discovery_jwks_uri(iss: str) -> str:
    return _metadata(iss, int(time.time()) // 300)["jwks_uri"]


def _signing_key(token: str) -> Any:
    """The public key that signed ``token``, resolved through the issuer's JWKS.

    Split out as the one seam the tests replace: everything above it (discovery,
    key cache, HTTP) needs a live IdP, everything below it (signature, exp, aud,
    iss, claims) is the part whose failure modes matter and runs for real.
    """
    import jwt as _pyjwt

    iss = issuer()
    uri = _discovery_jwks_uri(iss)
    client = _JWKS_CLIENTS.get(uri)
    if client is None:
        client = _pyjwt.PyJWKClient(uri, timeout=8)
        _JWKS_CLIENTS[uri] = client
    return client.get_signing_key_from_jwt(token).key


def verify(token: str) -> dict:
    """Verified claims of ``token``, or :class:`OidcError`. Never a partial answer."""
    import jwt as _pyjwt

    if not audience():
        # Without an audience pin, any token the IdP minted for any application would
        # verify here. Refusing to run half-configured IS the fail-closed posture.
        raise OidcError("PRAMANYX_OIDC_ISSUER is set but PRAMANYX_OIDC_AUDIENCE is not")
    try:
        key = _signing_key(token)
        return _pyjwt.decode(
            token, key=key, algorithms=list(_ALGORITHMS),
            audience=audience(), issuer=issuer(),
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except OidcError:
        raise
    except _pyjwt.PyJWTError as exc:
        raise OidcError(f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # discovery/JWKS transport failures fail closed too
        raise OidcError(f"key resolution failed: {type(exc).__name__}: {exc}")


def principal_of(claims: dict) -> Principal:
    """The platform principal a verified claim set names.

    The org comes from ``PRAMANYX_OIDC_ORG_CLAIM`` when configured AND present — a
    configured claim that is absent from the token refuses rather than defaulting,
    because a token silently landing in the default org is a tenant-boundary bug
    wearing a convenience.
    """
    user = str(claims.get("email") or claims.get("sub") or "").strip()
    org_claim = (os.environ.get("PRAMANYX_OIDC_ORG_CLAIM") or "").strip()
    if org_claim:
        org = str(claims.get(org_claim) or "").strip()
        if not org:
            raise OidcError(f"token carries no {org_claim!r} claim (PRAMANYX_OIDC_ORG_CLAIM)")
    else:
        org = (os.environ.get("PRAMANYX_OIDC_DEFAULT_ORG") or "default").strip()
    deployment = os.environ.get("PRAMANYX_DEPLOYMENT_ORG")
    if deployment is not None and (not deployment or not org_claim or claims.get(org_claim) != deployment):
        # Check the signed claim itself before issuing a session. A default
        # organization or a coerced array/string must never grant access.
        raise OidcError("This account does not belong to this deployment.")
    if hosted() or "PRAMANYX_SCIM_TOKEN" in os.environ:
        from pramanyx.identity.provisioning import allowed, email_key
        sub, issued = claims.get("sub"), claims.get("iat")
        aud = claims.get("aud")
        if (not deployment or not isinstance(sub, str) or not sub.strip()
                or type(issued) is not int or issued <= 0 or claims.get("email_verified") is not True
                or claims.get("iss") != issuer()
                or (("azp" in claims or isinstance(aud, list) and len(aud) > 1)
                    and claims.get("azp") != audience())):
            raise OidcError("A verified email, subject, issuer, issue time and authorized client are required")
        try:
            user = email_key(claims.get("email"))
        except ValueError as exc:
            raise OidcError("Invalid sign-in email") from exc
        from pramanyx.cloud.recovery_gate import check_issued
        try:
            check_issued(issued)
        except PermissionError as exc:
            raise OidcError(str(exc)) from exc
        if not allowed(org, user, issued, issuer() + "\n" + sub):
            raise OidcError("This account is not provisioned or needs to sign in again")
    elif deployment:
        # Removing the provisioning credential cannot reactivate a suspended account.
        from pramanyx.identity.provisioning import allowed
        issued = claims.get("iat")
        if not allowed(org, user, issued if type(issued) is int else 0):
            raise OidcError("This account is suspended or needs to sign in again")
    group_claim = os.getenv("PRAMANYX_OIDC_PROFILE_GROUPS_CLAIM", "").strip()
    groups = claims.get(group_claim) if group_claim else []
    if not isinstance(groups, list) or any(not isinstance(g, str) for g in groups):
        raise OidcError("A list of profile groups is required for this deployment")
    return Principal(user_id=user, org_id=org, profile_groups=tuple(groups))


def resolve_verified(authorization: Optional[str]) -> Optional[Principal]:
    """The full path: header → JWT-shaped bearer → verified claims → principal.

    ``None`` when no JWT-shaped bearer is presented. A presented-but-invalid token
    raises — the caller decides how that surfaces (401), but it must never resolve.
    """
    token = bearer_token(authorization)
    if token is None:
        return None
    return principal_of(verify(token))

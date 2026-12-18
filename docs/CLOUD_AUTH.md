# Hosted sign-in and provisioning

Use a dedicated installation, state directory and database for **one organization**. Follow [AWS hosting](AWS_HOSTING.md) for TLS, storage and ingress. Configure the identity provider to control immutable tenant membership and verified email. A user-editable profile attribute is unsafe for either claim.

## API and gateway

Keep the existing `authcfg.router` registration. It includes the browser protocol routes. Register the provisioning router in the API application.

```python
from pramanyx.identity.scim import router as scim_router

app.include_router(scim_router)
```

Allow the exact paths `/auth/oidc/login`, `/auth/oidc/callback`, `/auth/oidc/logout` and the `/scim/v2/` subtree through both the API key and interactive identity gates. Keep `/auth/config` public. SCIM authenticates every request independently. Keep the other auth routes protected. Install the existing `crm` extra for `requests>=2.32.0`. Core includes `pyjwt[crypto]>=2.9.0` and `cryptography>=48.0.0`.

Serve the app and API on the same HTTPS origin. Forward `/backend/` to FastAPI stripping that prefix. Preserve query parameters, Origin, authorization, cookies, Set-Cookie and redirects. Disable caching, rate limit sign-in and provisioning, set request size limits, and suppress callback query strings, tokens, cookies and request bodies in logs, including ingress and Uvicorn access logs. Leave the shared API key off unless injected at a trusted gateway for protected requests.

## Settings

Example for one stack. Configure the public API URL in Next at build time. All other settings below belong to the API. Supply the installation vault key and database settings separately as described in the hosting guide.

```dotenv
NEXT_PUBLIC_API_URL=https://analytics.example.org/backend

PRAMANYX_HOSTED=1
PRAMANYX_STATE_DIR=/srv/pramanyx/state
PRAMANYX_WEB_URL=https://analytics.example.org
PRAMANYX_CORS_ORIGINS=https://analytics.example.org
PRAMANYX_REQUIRE_IDENTITY=1
PRAMANYX_IDENTITY_FROM_PROXY=0
PRAMANYX_DEPLOYMENT_ORG=retail-example
PRAMANYX_OIDC_ISSUER=https://id.example.org/realms/retail
PRAMANYX_OIDC_AUDIENCE=analytics-client
PRAMANYX_OIDC_ORG_CLAIM=tenant
PRAMANYX_OIDC_REDIRECT_URI=https://analytics.example.org/backend/auth/oidc/callback
PRAMANYX_SESSION_TTL_S=43200
PRAMANYX_RBAC_DEFAULT_ROLE=viewer
PRAMANYX_RBAC_AUTO_BOOTSTRAP=0
PRAMANYX_SCIM_REQUIRED=1
```

* Preassign an owner to the normalized email in the pinned organization before disabling automatic owner bootstrap. Otherwise nobody can administer access. Provision this person before signing in.
* Inject `PRAMANYX_OIDC_CLIENT_SECRET` for a confidential client. The default token endpoint method with a secret is `client_secret_basic`. Set `PRAMANYX_OIDC_TOKEN_AUTH_METHOD=client_secret_post` only if required. A registered public client uses `none` with the secret unset.
* Inject a dedicated, random `PRAMANYX_SCIM_TOKEN` of at least 32 ASCII characters without whitespace. Use a secret manager. Rotate it on the API and connector together. Its presence requires every human to be provisioned. `PRAMANYX_SCIM_REQUIRED=1` also prevents startup if the secret is missing. For OIDC alone omit both SCIM settings. Previously suspended accounts stay blocked on the pinned installation.
* Never place either credential in a public web variable. Restart API workers together after changes. Keep time synchronized. All workers need the same ledger and RBAC store.

## Identity provider setup

Register the exact redirect URI above and the sign-out return URI `https://analytics.example.org/`. Enable the [authorization code flow](https://openid.net/specs/openid-connect-core-1_0.html) with [S256 PKCE](https://www.rfc-editor.org/rfc/rfc7636.html) and a GET query callback. The issuer must exactly match discovery and token issuer, including any trailing slash. Publish HTTPS authorization, token and JWKS endpoints. The API requests `openid email profile`. Include the tenant claim in the ID token for these scopes.

The redirect URI setting selects **Sign in with SSO** in the top bar. The API binds a five-minute, single-use state to a Secure HttpOnly verifier cookie, exchanges the code server-side and checks the nonce. It checks the signature (RS256/384/512 or ES256/384), issuer, audience, authorized party when present or multi-audience, expiration, issue time, subject, verified email (`email_verified: true`) and exact string tenant claim. A valid login sets a Secure HttpOnly SameSite=Lax session. Hosted mode closes the manual browser token exchange. Direct OIDC bearers still require verified claims and live account eligibility.

**Account menu → Sign out** revokes this local session first. When discovery advertises an [end-session endpoint](https://openid.net/specs/openid-connect-rpinitiated-1_0.html), the browser continues there with the client ID and fixed return URL. Providers requiring an ID token hint may prompt or retain their own session. Pramanyx discards provider tokens after the exchange.

## SCIM connector

Set the [SCIM 2.0](https://www.rfc-editor.org/rfc/rfc7644.html) base URL to `https://analytics.example.org/backend/scim/v2` and use the dedicated HTTP Bearer credential. Map `userName` to the verified email, `active` to assignment status, and optionally `externalId`, `displayName` and `title`. Use a stable immutable email. The first verified sign-in binds the issuer and subject to this email. Never recycle addresses. An email change requires provisioning a new account and reviewing grants.

Supported routes include `ServiceProviderConfig`, paged `Users` (up to 200 per page), equality filters on userName, externalId and id, create, read by id, PUT, PATCH and DELETE. Map PATCH to supported scalar attributes. Groups, password sync, bulk operations and arbitrary filter expressions are outside this profile. Manage roles in Pramanyx. Avoid overlapping CSV imports for managed users.

Suspension and deletion deactivate the People record and deny subsequent requests, including existing browser sessions, delegated credentials and signed user tokens. The API purges browser and delegation rows. A retained cutoff blocks credentials issued at or before provisioning or reactivation, including the same second. Deletion retains a tombstone and subject binding. Role and group grants are preserved for review before reactivation. In-flight requests and independently managed service principals are outside user revocation. Lifecycle events are recorded as `directory.scim` with the resource ID, action and active status.

## UI acceptance

1. Assign the owner and a second person in the IdP. Use **Sign in with SSO**. Check the account chip and **Settings → Access → People**.
2. In a separate browser profile try an unassigned account and a different tenant. Both should return to the sign-in control without a new session.
3. Sign in as the second user. Disable that assignment in the IdP and let provisioning complete. Refresh protected data in the existing tab and confirm sign-in is required. Confirm the person leaves the active directory.
4. Restore the assignment. The old session must remain unusable. Sign in afresh, choose **Sign out**, then reload. Repeat revocation with connector deletion.

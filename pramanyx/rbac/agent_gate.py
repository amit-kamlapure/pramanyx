"""DE-2b — the API enforces the organisation's agent policy on every request the MCP client
marks as its own, and audits each one with its principal.

Inert for any request that does not carry the agent mark (`X-Pramanyx-Agent: mcp`): the web
app and every other caller are untouched, byte for byte. For a marked request:

1. the tool allowlist — the tool the client names (`X-Pramanyx-Tool`) must be allowed;
2. the level — what the route (and, for Spotlight, the tool) needs against the policy's;
3. the connection allowlist — the connection the request names in its path, query or body.

A refusal is a 403 with a stable code (`mcp/policy.py`). Allowed or refused, the call is
written to the Ledger as `mcp.tool_call` with the principal (org, user), the tool, the route,
the verdict and BOUNDED arguments, and the governance feed shows it under data access — the
audit page the plan asked for.
"""
from __future__ import annotations

import json
from typing import Any, AsyncIterator, Optional

from fastapi import HTTPException, Request

from pramanyx.mcp.policy import (
    AGENT_HEADER,
    AGENT_MARK,
    CODE_CONNECTION,
    CODE_LEVEL,
    CODE_SELF_SET,
    CODE_TOOL,
    TOOL_HEADER,
    refusal,
    route_level,
)

#: Where a request names its connection. Path params first, then the query, then the body.
_CONNECTION_KEYS = ("conn_id", "connection_id", "connection")
_ARG_CAP = 160          # per value
_ARGS_CAP = 1200        # per call


def is_agent_request(request: Request) -> bool:
    """The MCP client's mark — or, since phase 7 of the 2027 study, a request a service principal
    made: an outside vendor's agent is held to the organisation's agent policy whether or not it
    marked itself."""
    if (request.headers.get(AGENT_HEADER) or "").strip().lower() == AGENT_MARK:
        return True
    from pramanyx.security.service_principals import is_service
    if is_service(getattr(request.state, "principal", None)):
        return True
    # Arc ED, ED-2 — a service principal is one whether or not identity is enforced: an install without sign-in still
    # holds the program that presents one to its grant. Asked only of a request that presents one, so every other
    # request is decided as before.
    from pramanyx.security.service_principals import headers_present
    if not headers_present(request):
        return False
    from pramanyx.rbac import principal_grant
    return principal_grant.principal_of(request) is not None


def _bounded(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k)[:40]: _bounded(v) for k, v in list(value.items())[:20]}
    if isinstance(value, list):
        return [_bounded(v) for v in value[:10]]
    if isinstance(value, str):
        return value if len(value) <= _ARG_CAP else value[:_ARG_CAP] + "…"
    return value


async def _body_json(request: Request) -> Optional[dict]:
    """The JSON body when there is one. Starlette caches the body, so the handler's own
    parse still sees it; a body that is not JSON is simply not inspected."""
    if request.method in ("GET", "HEAD", "OPTIONS", "DELETE"):
        return None
    if "application/json" not in (request.headers.get("content-type") or ""):
        return None
    try:
        raw = await request.body()
        data = json.loads(raw.decode("utf-8")) if raw else None
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _connection_named(request: Request, body: Optional[dict]) -> Optional[str]:
    for source in (request.path_params or {}, dict(request.query_params), body or {}):
        for key in _CONNECTION_KEYS:
            v = source.get(key)
            if v:
                return str(v)
    return None


def _audit(request: Request, *, tool: Optional[str], allowed: bool, code: Optional[str],
           required: str, policy, connection: Optional[str], body: Optional[dict], org_id: str,
           principal: str = "") -> None:
    try:
        from pramanyx.kernel.ledger import Ledger
        from pramanyx.org.context import current_user_id
        args: dict = {}
        if request.query_params:
            args["query"] = _bounded(dict(request.query_params))
        if body:
            args["body"] = _bounded(body)
        text = json.dumps(args, ensure_ascii=False)
        if len(text) > _ARGS_CAP:
            args = {"truncated": True, "head": text[:_ARGS_CAP] + "…"}
        verified = getattr(request.state, "agent_principal", None)
        Ledger.default().emit("mcp.tool_call", {
            "tool": tool, "method": request.method, "route": request.scope.get("route").path
            if request.scope.get("route") is not None else request.url.path,
            "actor": verified.user_id if verified else current_user_id() or (request.headers.get("X-Pramanyx-User") or "mcp"),
            "org_id": org_id, "agent": AGENT_MARK,
            "allowed": allowed, "code": code, "required_level": required, "policy_level": policy.level,
            "policy_source": policy.source, "connection": connection, "args": args,
            **({"principal": principal} if principal else {}),
        }, conn_id=connection)
    except Exception as exc:  # the audit must never take the call with it, but it is said
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "agent call audit is best-effort", counter="agent_gate.audit")


async def enforce_agent_policy(request: Request) -> AsyncIterator[None]:
    """App-wide dependency: the organisation's agent policy, on marked requests only.

    Arc ED, ED-2 — a request a service principal makes is held to its grant past this gate too: when the grant names
    entities, the rest of the request may reach no other (`principal_grant.hold`), and a door that reaches one through
    a link raises the gate's own refusal (`principal_grant.GrantRefused`). Such a call is audited once it has been
    answered, refused or not — one row per call, saying what happened to it."""
    if not is_agent_request(request):
        yield
        return
    from pramanyx.org.context import current_org_id
    from pramanyx.orgsettings.agent_policy import effective_agent_policy
    from pramanyx.rbac import principal_grant

    org_id = current_org_id()
    policy = effective_agent_policy(org_id)
    tool = (request.headers.get(TOOL_HEADER) or "").strip() or None
    route = request.scope.get("route")
    template = getattr(route, "path", None) or request.url.path
    required = route_level(request.method, template, tool)
    body = await _body_json(request)
    connection = _connection_named(request, body)
    # Match the parameters actually consumed by these handlers. A query alias
    # must never authorise the different connection in the POST body.
    metric_post = request.method == "POST" and template == "/metrics/query"
    metric_list = request.method == "GET" and template == "/metrics"
    if metric_post:
        target = (body or {}).get("connection_id")
        connection = target if isinstance(target, str) and target.strip() else None
    elif metric_list or template == "/metrics/{name}/dimensions":
        connection = request.query_params.get("connection_id")
    elif template == "/metrics/{name}/value":
        connection = request.query_params.get("conn_id")

    code: Optional[str] = None
    if template.startswith("/org-settings/agent-policy") and request.method not in ("GET", "HEAD", "OPTIONS"):
        code = CODE_SELF_SET          # an agent never sets its own policy, whatever its level
    elif tool and not policy.allows_tool(tool):
        code = CODE_TOOL
    elif not policy.allows_level(required):
        code = CODE_LEVEL
    elif (not policy.allows_connection(connection) or (metric_post and not connection)
          or (metric_list and not connection and policy.connections is not None)):
        code = CODE_CONNECTION

    # Arc ED, ED-2 — then the presenting service principal's own grant (`rbac/principal_grant.py`): it narrows what
    # the policy allowed, never widens it. The principal is named on the audit whichever check refused —
    # the organisation's or its grant's.
    detail, principal = "", ""
    grant = principal_grant.grant_for(request)
    service = principal_grant.principal_of(request) if grant is not None else None
    if service is not None:
        from pramanyx.security.service_principals import principal_id, name_of
        principal = principal_id(name_of(service))
    if code is None and grant is not None:
        held = principal_grant.refusal(
            grant, method=request.method, template=template, tool=tool, connection=connection,
            entity=principal_grant.named(request, body, ("entity", "object_type")),
            action=principal_grant.named(request, body, ("action_id",)))
        if held is not None:
            code, detail = held
        elif metric_list and not connection and grant.get("connections"):
            from pramanyx.mcp.policy import CODE_GRANT_CONNECTION
            code, detail = CODE_GRANT_CONNECTION, "Select a connection within the grant."
        elif template == "/metrics/{name}/value" and grant.get("entities"):
            from pramanyx.mcp.policy import CODE_ENTITY
            code, detail = CODE_ENTITY, "An entity grant requires a structured metric query."

    def audit(allowed: bool, refused_code: Optional[str]) -> None:
        _audit(request, tool=tool, allowed=allowed, code=refused_code, required=required, policy=policy,
               connection=connection, body=body, org_id=org_id, principal=principal)

    # 2026-11-16 — the MCP server asks every few seconds whether the policy changed, so a running coworker picks up a
    # change without a restart. That question reads no data: it is let through unrecorded, where a row every few
    # seconds would bury the calls an agent made. The read of the policy that follows a change is recorded.
    from pramanyx.orgsettings.agent_policy import POLICY_VERSION_ROUTE
    if code is None and template == POLICY_VERSION_ROUTE and request.method in ("GET", "HEAD"):
        yield
        return

    if code is not None:
        audit(False, code)
        raise HTTPException(status_code=403, detail=refusal(
            code, tool=tool, policy_level=policy.level, required=required, connection=connection, detail=detail))
    entities = list((grant or {}).get("entities") or [])
    check_metric = metric_post and service is not None and (tool == "get_metric" or bool(entities))
    if not entities and not check_metric:
        audit(True, None)
        yield
        return
    token = None
    if entities:
        token = principal_grant.hold(entities, lambda held_code, said: refusal(
            held_code, tool=tool, policy_level=policy.level, required=required, connection=connection, detail=said))
    refused_code: Optional[str] = None
    try:
        if check_metric:
            from starlette.concurrency import run_in_threadpool
            await run_in_threadpool(principal_grant.check_metric_read, body, service)
        yield
    except principal_grant.GrantRefused as exc:
        refused_code = exc.code
        raise
    except HTTPException as exc:
        if check_metric:
            refused_code = f"HTTP_{exc.status_code}"
        raise
    finally:
        if token is not None:
            principal_grant.release(token)
        audit(refused_code is None, refused_code)


def refuse_an_agents_verdict(request: Request) -> None:
    """A verdict is a person's word, given by them (the user, 2026-11-15): Right / Wrong, a 👍, a departure's mark.
    An agent — the coworker's through its tools, an outside one through a service principal — may read what its
    person may read, and never speak for them. Refused with the reason, delegated or not."""
    if is_agent_request(request):
        from fastapi import HTTPException
        raise HTTPException(status_code=403,
                            detail="A verdict is a person's word: an agent cannot give one. Ask the person to press Right or Wrong.")

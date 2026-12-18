"""Bounded Coworker search over known, read-only MCP contracts.

A server registration or an approved automation write never enables a chat
write. Only published text-search contracts are exposed, with no arbitrary
URL, tool name, query language, pagination or headers from the model.
"""
from __future__ import annotations

from pramanyx.mcpservers import store
from pramanyx.mcpservers.models import CALLABLE, McpServer, McpTool

# URL -> (public source label, tool, text parameter)
_SEARCH = {
    "https://learn.microsoft.com/api/mcp": ("Microsoft Learn", "microsoft_docs_search", "query"),
    "https://mcp.atlassian.com/v1/mcp": ("Jira and Confluence", "search", "query"),
    "https://mcp.atlassian.com/v1/sse": ("Jira and Confluence", "search", "query"),
}


def matches(server: McpServer, tool: McpTool) -> bool:
    contract = _SEARCH.get(server.url.rstrip("/"))
    if not contract or server.transport != "http" or not server.enabled:
        return False
    if server.auth_mode == "oauth_authorization_code" and not server.signed_in:
        return False
    _, name, field = contract
    schema = tool.input_schema
    properties = schema.get("properties")
    required = schema.get("required", [])
    return (
        tool.name == name and tool.disposition == CALLABLE
        and tool.read_only_hint is True and tool.destructive_hint is not True
        and isinstance(properties, dict) and isinstance(properties.get(field), dict)
        and properties[field].get("type") == "string"
        and isinstance(required, list) and all(key == field for key in required)
    )


def sources() -> list[dict]:
    rows = []
    for server in store.list_servers(include_disabled=False):
        tools, discovered = store.get_roster(server.id)
        contract = _SEARCH.get(server.url.rstrip("/"))
        allowed = any(matches(server, t) for t in tools)
        rows.append({
            "service": contract[0] if contract else server.name[:80],
            "discovered_at": discovered or None,
            "read_tools": sum(t.disposition == CALLABLE for t in tools),
            "search": allowed,
            **({"source_id": f"{contract[0]}:{server.id}"} if allowed else {}),
        })
    return rows


def search(source_id: str, words: str) -> dict:
    from pramanyx.mcpservers.call import call

    service, _, server_id = source_id.partition(":")
    server = store.get_server(server_id) if server_id else None
    contract = server and _SEARCH.get(server.url.rstrip("/"))
    if not contract or contract[0] != service:
        return {"status": "refused", "message": "No supported search for this source."}
    label, tool, field = contract
    # Validate the exact server and tool used for dispatch, including after
    # an administrator changes a URL or discovers a different declaration.
    result = call(server_id, tool, {field: words}, search_only=True)
    answer = {"service": label, "tool": tool, "status": result.status}
    if result.status != "executed":
        return {**answer, "message": "Search unavailable. Check access and rediscover the server in Integrations."}
    return {**answer, "external_evidence": result.text[:6000],
            "truncated": result.truncated or len(result.text) > 6000, "omitted": result.omitted}

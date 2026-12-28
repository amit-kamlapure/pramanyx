"""DE-2b — what each MCP tool and each API route an agent reaches NEEDS: `read`, `run` or `act`.

Shared by the MCP server (which hides a disallowed tool from `tools/list` and refuses it by
name) and the API (which enforces the policy on every request the MCP client marks as its
own), so the two never disagree about what a tool is. The codes are stable: a client can
match on them.
"""
from __future__ import annotations

from typing import Literal, Optional

from mcp.types import ToolAnnotations

from pramanyx.mcp.client import AGENT_HEADER, AGENT_MARK, TOOL_HEADER  # noqa: F401 — the one spelling

Level = Literal["read", "run", "act"]

#: Stable refusal codes.
CODE_LEVEL = "AGENT_LEVEL_DENIED"            # the policy's level is below what the tool needs
CODE_TOOL = "AGENT_TOOL_DENIED"              # the tool is not on the organisation's allowlist
CODE_CONNECTION = "AGENT_CONNECTION_DENIED"  # the connection is not on the organisation's allowlist
CODE_SELF_SET = "AGENT_POLICY_NOT_SELF_SET"  # an agent tried to set its own policy
#: Arc ED, ED-2 — a service principal's grant narrows the policy (`rbac/principal_grant.py`).
CODE_AREA = "AGENT_AREA_DENIED"              # the route is in an area the principal's grant does not name
CODE_ENTITY = "AGENT_ENTITY_DENIED"          # the entity is not on the principal's grant
CODE_ACTION = "AGENT_ACTION_DENIED"          # the declared action is not on the principal's grant
CODE_GRANT_CONNECTION = "AGENT_GRANT_CONNECTION_DENIED"   # the connection is not on the principal's grant
ERROR = "agent_policy_denied"

#: The static tools, by what they need. `run` spends model calls or starts work;
#: `act` changes something. A tool missing here is a registration mistake a test catches.
TOOL_LEVELS: dict[str, Level] = {
    "list_connections": "read",
    "ask": "run",
    "deep_analysis": "run",
    "get_investigation": "read",
    "get_metric": "read",
    "compare_metric_answers": "read",
    "get_definitions": "read",
    "read_learned": "read",
    # 2026-11-17 — a file the person attached becomes their own private sheet or document: a write the person asked
    # for by attaching it, so an act like any write, and nothing leaves the install.
    "bring_in_file": "act",
    # A drafted definition changes what the organisation's knowledge holds, as a draft or a suggestion only: an act.
    "draft_definition": "act",
    # 2026-11-18 (punch list 90) — what the person asked to be remembered about how they ask: theirs alone.
    "remember_for_me": "act",
    "my_memories": "read",
    "forget_for_me": "act",
    # 2026-11-26 — everything held about the person, at their word: their own rows only, deleted (an act).
    "forget_everything_about_me": "act",
    # 2026-11-18 (punch list 92) — a conversation's answers as one deck, built from their stored reports: a read.
    "deck_of_answers": "read",
    # 2026-11-18 (punch list 91) — the person's own Drive, by file names, through their own Google grant: a read.
    "connected_sources": "read", "search_connected_source": "run",
    "search_my_drive": "read",
    # 2026-12-09 (audit R10) — a what-if a person moves: figures answers gave, checked, under a formula; stores nothing.
    "what_if": "read",
    "list_findings": "read",
    "get_briefing": "run",          # POST /exploration/{c}/briefing may spend a model call to synthesise
    "explore": "run",
    "list_jobs": "read",
    "get_job": "read",
    # 2026-12-02 — the tools held back from the list until a conversation needs them, added by group: a read.
    "more_tools": "read",
    # Arc CA — a custom app: its catalog and one call tried are reads; keeping the person's page (a draft no one reads
    # until they publish it) is an act.
    "app_build": "act",
    "cancel_job": "act",
    # The coworker plan, 2026-11-15 — a schedule set up from a sentence makes an automation (`schedule`, 2026-11-16,
    # which took `schedule_question`'s place): it changes what the platform does unattended, so it is an act, hidden
    # until an organisation lets its agents act.
    "schedule": "act",
    # A web search changes nothing and starts no model work: a read, behind the organisation's own `web_search` setting.
    "search_the_web": "read",
    # 2026-11-15 — a draft changes nothing and sends nothing: the person sends it (`routers/email.py`).
    "draft_email": "read",
    "search_graph": "read",
    "describe_entity": "read",
    # the Atlas plan's A8 (2026-11-25): the Areas of the business — reads of the Atlas's own doors
    "list_areas": "read", "describe_area": "read",
    "list_objects": "read",          # Arc OC-8 — a page of objects through /objects/v1/list
    "get_table_health": "read",
    "list_trusted_queries": "read",
    "list_runs": "read",
    "inspect_run": "read",
    "read_run_span": "read",
    # Phase 7 of the 2027 study — the ledger API through the same door: the contract, claims as
    # recorded, what was restated (reads); posting a claim with its warrant (a run: it books an entry).
    "read_contract": "read",
    "read_claims": "read",
    "read_restatements": "read",
    "post_claim": "run",
}

#: API routes an agent reaches whose method alone does not say what they need (a POST that
#: only reads, a POST that spends, a POST that changes). Everything else: GET/HEAD/OPTIONS
#: are `read`; any other method is `act` — the conservative reading of an unmapped write.
ROUTE_LEVELS: dict[tuple[str, str], Level] = {
    ("POST", "/coworker/source-search"): "run",
    ("POST", "/chat"): "run",
    ("POST", "/ask"): "run",        # the one conversational door — where a custom agent's tool lands (AO-5a)
    ("POST", "/investigate"): "run",
    ("POST", "/exploration/{conn_id}/start"): "run",
    ("POST", "/exploration/{conn_id}/briefing"): "run",
    ("POST", "/jobs/{job_id}/cancel"): "act",
    ("POST", "/automations/{automation_id}/run"): "act",
    # Phase 7 of the 2027 study — the ledger API: booking an entry with its warrant and subscribing to
    # events out are `run` (they change nothing outside the ledger); minting a principal, registering a
    # method and exporting an aggregate are acts, by the conservative default for a POST.
    ("POST", "/ledger/v1/claims"): "run",
    ("POST", "/ledger/v1/subscriptions"): "run",
    # Arc OC-8 — the doors for builders: a listing reads; a proposal stages a change for a person, an act as a
    # Spotlight draft is (it changes what a person is asked to decide), never a run
    ("POST", "/objects/v1/list"): "read",
    ("POST", "/objects/v1/actions/{action_id}/propose"): "act",
}

#: Spotlight's roster: the Act limb's tools stage changes for a person; everything else on the
#: roster reads. Kept here beside the route map so the API's gate and the MCP server's list
#: agree without the API having to be asked.
SPOTLIGHT_ACT_TOOLS: frozenset[str] = frozenset({
    "set_preference", "draft_agent", "draft_automation", "edit_automation", "draft_monitor",
    "draft_brief", "pause_or_resume_automation", "set_agent_limit", "propose_agent_grant",
})


#: What a tool added at start-up needs, declared by the registrar that added it and keyed by
#: the name it actually registered — never by a prefix: an automation called "Ask …" slugs to
#: `ask_…` as an agent's tool does, and a prefix would read its run as less than the act it is.
DYNAMIC_LEVELS: dict[str, Level] = {}


def spotlight_tool_level(name: str) -> Level:
    return "act" if name in SPOTLIGHT_ACT_TOOLS else "read"


def route_level(method: str, template: str, tool_name: Optional[str] = None) -> Level:
    """What a request to this route needs. A Spotlight call is classified by the tool it names;
    an automation run is an act; the rest by the map, then by method."""
    m = method.upper()
    # The approved metric tool posts structured cuts, including for a single figure.
    # Keep other POSTs (including definition changes) at their existing level.
    if m == "POST" and template == "/metrics/query" and tool_name == "get_metric":
        return tool_level(tool_name)
    if template.startswith("/spotlight/tools/"):
        name = template.rsplit("/", 1)[-1]
        if name.startswith("{") and tool_name:
            name = tool_name
        return spotlight_tool_level(name)
    if (m, template) in ROUTE_LEVELS:
        return ROUTE_LEVELS[(m, template)]
    if m in ("GET", "HEAD", "OPTIONS"):
        return "read"
    return "act"


def tool_level(name: str) -> Level:
    """What an MCP tool needs: a static tool by its row, a Spotlight tool by the roster's split
    (its registrar declares it, so a roster read is a read), a custom agent's `ask_<slug>` by
    its registrar's word (a run), anything else (an automation) an act."""
    if name in TOOL_LEVELS:
        return TOOL_LEVELS[name]
    if name in SPOTLIGHT_ACT_TOOLS:
        return "act"
    if name in DYNAMIC_LEVELS:
        return DYNAMIC_LEVELS[name]
    return "act"


#: Arc ED, ED-2 — the area each static tool works in (`security.service_principals.AREAS`), so a principal's grant
#: hides what it may not call from `tools/list`. A tool added at start-up is placed by its registrar (`DYNAMIC_AREAS`).
TOOL_AREAS: dict[str, str] = {
    "list_connections": "catalog:read", "get_investigation": "catalog:read", "get_metric": "catalog:read",
    "compare_metric_answers": "catalog:read",
    "get_definitions": "catalog:read", "read_learned": "catalog:read", "bring_in_file": "analysis:run",
    "draft_definition": "ledger:write",
    # A person's own memory is theirs, as a file they bring in is: no one else's catalog or ledger.
    "remember_for_me": "analysis:run", "my_memories": "analysis:run", "forget_for_me": "analysis:run",
    "forget_everything_about_me": "analysis:run",
    # A person's own answers, read back as a deck: what `get_investigation` reads.
    "deck_of_answers": "catalog:read",
    # The person's own Drive through their own grant, as their memory is theirs: no one else's catalog.
    "connected_sources": "analysis:run", "search_connected_source": "analysis:run",
    "search_my_drive": "analysis:run",
    # A what-if reads the person's own answers back, as a deck does.
    "what_if": "catalog:read",
    "list_findings": "catalog:read", "list_jobs": "catalog:read", "get_job": "catalog:read", "more_tools": "catalog:read",
    "app_build": "analysis:run",
    "search_graph": "catalog:read", "describe_entity": "catalog:read", "get_table_health": "catalog:read",
    "list_areas": "catalog:read", "describe_area": "catalog:read",
    "list_trusted_queries": "catalog:read", "list_runs": "catalog:read", "inspect_run": "catalog:read",
    "read_run_span": "catalog:read",
    "ask": "analysis:run", "deep_analysis": "analysis:run", "explore": "analysis:run", "get_briefing": "analysis:run",
    "cancel_job": "analysis:run",
    "list_objects": "objects:read",
    "read_contract": "ledger:read", "read_claims": "ledger:read", "read_restatements": "ledger:read",
    "post_claim": "ledger:write",
}
DYNAMIC_AREAS: dict[str, str] = {}
#: The declared action a propose tool proposes, by the name it was registered under.
PROPOSED_ACTIONS: dict[str, str] = {}


def tool_area(name: str) -> str:
    """The area an MCP tool works in: a static tool by its row, a tool added at start-up by its registrar's word, a
    Spotlight tool by its level (a read reads the catalog; an act stages a change for a person, a proposal), and
    anything else (an automation) runs an automation."""
    if name in TOOL_AREAS:
        return TOOL_AREAS[name]
    if name in DYNAMIC_AREAS:
        return DYNAMIC_AREAS[name]
    if name in SPOTLIGHT_ACT_TOOLS:
        return "actions:propose"
    return "automations:run"


def tool_annotations(level: Level) -> ToolAnnotations:
    """The MCP hints a client reads before calling: a `read` tool is read-only; an `act` tool is
    destructive in the protocol's sense (it changes something outside the conversation); a
    `run` tool is neither read-only nor destructive — it spends, and starts work."""
    if level == "read":
        return ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)
    if level == "act":
        return ToolAnnotations(readOnlyHint=False, destructiveHint=True)
    return ToolAnnotations(readOnlyHint=False, destructiveHint=False)


def refusal(code: str, *, tool: Optional[str], policy_level: str, required: Optional[str] = None,
            connection: Optional[str] = None, detail: str = "") -> dict:
    """The refusal body, the same from the API and from the MCP server."""
    body: dict = {"error": ERROR, "code": code, "tool": tool, "policy_level": policy_level}
    if required:
        body["required_level"] = required
    if connection:
        body["connection"] = connection
    if detail:
        body["detail"] = detail
    body["hint"] = {
        CODE_LEVEL: f"this organisation's agent policy is '{policy_level}'; the tool needs '{required}'. "
                    "A person with ADMIN_MANAGE_ORG can raise it at PUT /org-settings/agent-policy.",
        CODE_TOOL: "the tool is not on this organisation's agent allowlist.",
        CODE_CONNECTION: f"connection {connection!r} is not on this organisation's agent allowlist.",
        CODE_SELF_SET: "an agent cannot set its own policy; a person does, at PUT /org-settings/agent-policy.",
        CODE_AREA: "this principal's grant does not name the area; a person mints it again with the area named.",
        CODE_ENTITY: "this principal's grant does not name the entity; a person mints it again with the entity named.",
        CODE_ACTION: "this principal's grant does not name the declared action; a person mints it again with it named.",
        CODE_GRANT_CONNECTION: f"connection {connection!r} is not on this principal's grant.",
    }.get(code, "")
    return body

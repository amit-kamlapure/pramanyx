"""Org/workspace settings endpoints — app-wide identity, localization, appearance.

The app-level OrgSettings is a singleton; per-workspace overrides are edited via the
workspace router (PUT /workspaces/{id} with settings_override). ``/org-settings/effective``
resolves the two for a workspace (workspace override > app default > model default).
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from pramanyx.licensing import Capability, gate
from pramanyx.orgsettings import effective_settings, load_org_settings, save_org_settings
from pramanyx.orgsettings.models import OrgSettings
from pramanyx.rbac.deps import require_permission
from pramanyx.rbac.permissions import Permission
from pramanyx.security.authz import connection_owner_guard

#: DATA-06 — every connection a door of this router names belongs to the caller's org (identity on).
router = APIRouter(tags=["settings"], dependencies=[Depends(connection_owner_guard)])


@router.get("/org-settings")
def get_org_settings():
    """The app-wide organization settings singleton (model defaults when unconfigured)."""
    return load_org_settings().model_dump()


@router.get("/org-settings/allows")
def get_org_allows():
    """What the organisation allows Pramanyx to do (ROADMAP §3.65): each of the four settings' answer, and whether an
    admin set it — one never set answers from the variable of the flag it replaced, and the screen says so."""
    from pramanyx.orgsettings.allows import FORMER_ENV, allow_state
    stored = load_org_settings()
    # Audit R11 — each says what is in force and WHY: an admin's choice (who, when), the former flag's variable in this
    # install's environment, or nobody's choice. "Off unless chosen here" was said over a choice the variable had on.
    return {k: allow_state(k, stored) for k in FORMER_ENV}


@router.get("/org-settings/base-map")
def get_base_map():
    """The map drawn under a map answer (2026-11-17): none, OpenFreeMap's public tiles or the organisation's own tile
    server, with the sentence that says what leaves. Read by every viewer's browser, so it carries no secret; it is
    chosen in the organisation settings (`base_map`, `base_map_url`) by whoever may save them."""
    from pramanyx.orgsettings.base_map import base_map
    return base_map()


class AllowChoice(BaseModel):
    #: ``None`` returns the choice to the install's default: unset, so the former flag's variable answers again.
    allowed: Optional[bool]


def _chosen_after(prev: OrgSettings, after: OrgSettings) -> dict:
    """``allows_chosen`` for ``after``: the stored record, with who and when for each choice whose value changed, and
    no entry for a choice returned to the install's default. A client never writes it (audit R11)."""
    from pramanyx.orgsettings.allows import FORMER_ENV
    from pramanyx.security.authz import caller
    import datetime as _dt
    kept = dict(prev.allows_chosen or {})
    now = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    for k in FORMER_ENV:
        before, value = getattr(prev, k), getattr(after, k)
        if value is None:
            kept.pop(k, None)
        elif value != before:
            kept[k] = {"by": caller(), "at": now}
    return kept


@router.put("/org-settings/allows/{key}",
            dependencies=[Depends(require_permission(Permission.ADMIN_MANAGE_ORG))])
def put_org_allow(key: str, body: AllowChoice):
    """One of what the organisation allows Pramanyx to do, answered by an admin — on its own, so a question asked where
    the choice arises (the offer to read a warehouse's query history when a connection is added) does not rewrite
    every other setting. Journaled where every organisation setting is. A key that is not one of the choices is 404."""
    from pramanyx.orgsettings.allows import FORMER_ENV, allow_state
    if key not in FORMER_ENV:
        raise HTTPException(status_code=404, detail=f"{key!r} is not one of what the organisation allows")
    prev = load_org_settings()
    after = prev.model_copy(update={key: None if body.allowed is None else bool(body.allowed)})
    saved = save_org_settings(after.model_copy(update={"allows_chosen": _chosen_after(prev, after)}))
    st = allow_state(key, saved)
    return {"key": key, "allowed": st["allowed"], "set": st["set"]}


@router.put("/org-settings")
def put_org_settings(settings: OrgSettings):
    """Replace the app-wide organization settings. The OrgSettings model validates the
    payload (currency normalized to a 3-letter ISO 4217 code, fiscal month 1-12).

    When the declared INDUSTRY changes to a new non-empty value, every stored business
    profile is invalidated so each dataset re-infers against the selected industry's
    curated KB on next access — "pick an industry → its intelligence is captured" without
    a manual rebuild. (Clearing the industry back to "" keeps the inferred profiles.)"""
    prev = load_org_settings()
    saved = save_org_settings(settings.model_copy(update={"allows_chosen": _chosen_after(prev, settings)}))
    _after_industry(prev, saved)
    return saved.model_dump()


def _after_industry(prev: OrgSettings, saved: OrgSettings) -> None:
    """A newly declared industry invalidates every stored business profile, so each re-infers against it."""
    new_ind = (saved.industry or "").strip().lower()
    if new_ind and new_ind != (prev.industry or "").strip().lower():
        from pramanyx.business_profile import store as _pstore
        from pramanyx.kernel.errors import tolerate
        try:
            n = _pstore.invalidate_all()
            import logging
            logging.getLogger(__name__).info(
                "[org-settings] industry → %r; invalidated %d profile(s) for re-capture",
                saved.industry, n)
        except Exception as e:
            tolerate(e, "industry-change profile invalidation is best-effort",
                     counter="orgsettings.industry_invalidate")


#: Kept by the server, never patched by a client.
_SERVER_KEPT = frozenset({"allows_chosen"})


class OrgSettingsPatch(BaseModel):
    """What a person changed on the Settings page: each changed field's new value, and the value the page showed when
    it was loaded (audit R11). A field whose stored value is no longer what the page showed was changed by someone else
    meanwhile — it is refused, never overwritten."""
    changes: dict[str, Any]
    loaded: dict[str, Any] = {}


class RefusedField(BaseModel):
    key: str
    #: What is stored now — what someone else saved since the page was loaded.
    now: Any = None
    #: What this page would have written.
    yours: Any = None


class OrgSettingsPatchOut(BaseModel):
    settings: dict[str, Any]
    saved: list[str]
    refused: list[RefusedField]


@router.patch("/org-settings", response_model=OrgSettingsPatchOut,
              dependencies=[Depends(require_permission(Permission.ADMIN_MANAGE_ORG))])
def patch_org_settings(body: OrgSettingsPatch):
    """Save only what the person changed (audit R11, 2026-12-10). The Settings page used to PUT the whole document it
    loaded, from a page that never refreshes, so a page left open quietly reverted whatever another admin (or another
    page — the Areas, a choice made where a connection is added) saved meanwhile. Now each changed field is written
    only if what is stored is still what the page showed (``loaded``); otherwise it is refused and said, with what is
    stored now. The rest are saved. A field the model does not have is 422."""
    prev = load_org_settings()
    stored = prev.model_dump()
    unknown = sorted(k for k in body.changes if k not in OrgSettings.model_fields or k in _SERVER_KEPT)
    if unknown:
        raise HTTPException(status_code=422, detail=f"not a setting this page saves: {', '.join(unknown)}")
    refused: list[RefusedField] = []
    apply: dict[str, Any] = {}
    for k, v in body.changes.items():
        if k in body.loaded and body.loaded[k] != stored.get(k):
            refused.append(RefusedField(key=k, now=stored.get(k), yours=v))
        else:
            apply[k] = v
    try:
        after = OrgSettings(**{**stored, **apply})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    saved = save_org_settings(after.model_copy(update={"allows_chosen": _chosen_after(prev, after)})) if apply else prev
    if apply:
        _after_industry(prev, saved)
    return OrgSettingsPatchOut(settings=saved.model_dump(), saved=sorted(apply), refused=refused)


# ── IP-2 — the industries chosen at install ─────────────────────────────────────────
# Deployment-wide, like the install that first asked: one file (pramanyx/packs/industry_choice.py) the
# installer, `pramanyx industries` and this screen all write.

class ShippedIndustryOut(BaseModel):
    id: str
    name: str
    title: str = ""
    description: str = ""


class IndustryChoiceOut(BaseModel):
    """The industry packages this deployment ships, and the ones it reads."""
    #: None keeps every industry, detected per connection; a list keeps those (none is a choice too).
    industries: Optional[list[str]] = None
    source: str = ""
    updated_at: str = ""
    #: Chosen ids no shipped package carries any more — ignored.
    ignored: list[str] = []
    #: Why the stored choice could not be read, when it could not.
    problem: str = ""
    shipped: list[ShippedIndustryOut] = []
    #: Business profiles dropped by this change because their industry now resolves differently —
    #: each is rebuilt, with a model call, the next time its data is used.
    profiles_refreshed: int = 0


class IndustryChoiceIn(BaseModel):
    industries: Optional[list[str]] = None


def _industry_choice_out(choice, refreshed: int = 0) -> IndustryChoiceOut:
    from pramanyx.packs.industry_choice import shipped_industries
    return IndustryChoiceOut(
        industries=list(choice.industries) if choice.industries is not None else None,
        source=choice.source, updated_at=choice.updated_at, ignored=list(choice.ignored),
        problem=choice.problem, profiles_refreshed=refreshed,
        shipped=[ShippedIndustryOut(id=i.id, name=i.name, title=i.title, description=i.description)
                 for i in shipped_industries()])


@router.get("/org-settings/industries", response_model=IndustryChoiceOut)
def get_industry_choice():
    """IP-2 — the shipped industry packages and which of them this deployment reads."""
    from pramanyx.packs.industry_choice import read_choice
    return _industry_choice_out(read_choice())


@router.put("/org-settings/industries", response_model=IndustryChoiceOut)
def put_industry_choice(body: IndustryChoiceIn):
    """IP-2 — choose the industry packages this deployment reads: null for every industry (each
    connection's detected on its own), else the ids to keep. A stored business profile whose industry
    now resolves to a different package is dropped so it re-infers on next use; the rest are kept."""
    from pramanyx.business_profile.metric_kb import refresh_profiles_for_choice
    from pramanyx.packs.industry_choice import UnknownIndustry, read_choice, write_choice

    before = read_choice()
    try:
        after = write_choice(body.industries, source="settings")
    except UnknownIndustry as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    refreshed = 0
    if before.industries != after.industries:
        try:
            refreshed = refresh_profiles_for_choice(before.industries, after.industries)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "profile refresh after an industry choice is best-effort; stale profiles "
                          "re-resolve when they are next rebuilt", counter="orgsettings.industry_choice_refresh")
    return _industry_choice_out(after, refreshed)


@router.get("/org-settings/effective")
def get_effective_settings(workspace_id: Optional[str] = Query(default=None)):
    """Resolved settings for a workspace: workspace override > app default > model
    default. With no workspace_id, returns the app-level settings as-is."""
    return effective_settings(workspace_id).model_dump()


# ── CI-5b — org-scoped BYOK (the org's own provider keys + per-role models) ────────
#
# Deliberately NOT the deployment's POST /llm/config: that path reloads every cached
# provider in the process — the reload that cancels a running exploration. These
# endpoints write one org's store row and move only that org's cache fingerprint;
# every other tenant's in-flight work never notices.

class _OrgLLMPatch(BaseModel):
    backend: Optional[str] = None       # "" clears back to the deployment default
    models: Optional[dict] = None       # {coder?, narrator?, fast?}   ("" clears)
    keys: Optional[dict] = None         # {openrouter?, anthropic?, …} ("" clears, masked = unchanged)
    allow_paid: Optional[bool] = None   # paid OpenRouter models must be deliberate


@router.get("/org-settings/llm")
def get_org_llm():
    """The current org's BYOK binding — backend, per-role models, which keys are SET.
    Key values never leave the server, masked or otherwise."""
    from pramanyx.llm.org_config import describe_org_config
    from pramanyx.org.context import current_org_id
    return describe_org_config(current_org_id())


@router.put("/org-settings/llm", dependencies=[gate(Capability.SECURITY_SUITE)])
def put_org_llm(patch: _OrgLLMPatch):
    """Merge a partial BYOK config for the current org. Gated like the deployment
    config (SEC-10): keys and model bindings are admin-grade — an ungated caller
    could pivot a tenant's inference to an attacker endpoint."""
    from pramanyx.llm.org_config import save_org_config
    from pramanyx.org.context import current_org_id
    try:
        return save_org_config(current_org_id(), patch.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/org-settings/llm", dependencies=[gate(Capability.SECURITY_SUITE)])
def delete_org_llm():
    """Drop the org's BYOK row entirely — it falls back to the deployment binding."""
    from pramanyx.llm.org_config import clear_org_config, describe_org_config
    from pramanyx.org.context import current_org_id
    clear_org_config(current_org_id())
    return describe_org_config(current_org_id())


# ── DE-2b — the organisation's agent policy ──────────────────────────────────────────────

class _AgentPolicyBody(BaseModel):
    level: str                                   # read | run | act
    connections: Optional[list[str]] = None      # None = every connection
    tools: Optional[list[str]] = None            # None = every tool the level allows


def _agent_policy_view() -> dict:
    from pramanyx.org.context import current_org_id
    from pramanyx.orgsettings.agent_policy import (
        DEFAULT_LEVEL, LEVELS, effective_agent_policy, environment_narrowing, load_agent_policy,
    )
    org = current_org_id()
    saved = load_agent_policy(org)
    env = environment_narrowing()
    return {
        "effective": effective_agent_policy(org).as_dict(),
        "saved": saved.as_dict() if saved.source == "saved" else None,
        "environment": {k: (list(v) if isinstance(v, tuple) else v) for k, v in env.items()},
        "levels": list(LEVELS),
        "default": DEFAULT_LEVEL,
    }


def _refuse_an_agent(request: Request) -> None:
    """An agent never sets its own policy: an agent that reaches this route is refused by name."""
    from pramanyx.mcp.policy import CODE_SELF_SET, TOOL_HEADER, refusal
    from pramanyx.rbac.agent_gate import is_agent_request
    if is_agent_request(request):
        raise HTTPException(status_code=403, detail=refusal(
            CODE_SELF_SET, tool=request.headers.get(TOOL_HEADER), policy_level="(unchanged)"))


@router.get("/org-settings/agent-policy")
def get_agent_policy():
    """What an outside agent may do for this organisation: the saved policy (or the default,
    `act`), the environment's narrowing, and the EFFECTIVE result of the two."""
    return _agent_policy_view()


@router.get("/org-settings/agent-policy/version")
def get_agent_policy_version():
    """Whether the agent policy changed, as a fingerprint (2026-11-16). The MCP server asks every few seconds and, when
    it moves, tells its clients their tool list changed — so a running coworker picks up a policy a person just set,
    without a restart. Not a data access, and not recorded as an agent's call: the read of the policy that follows a
    change is."""
    from pramanyx.org.context import current_org_id
    from pramanyx.orgsettings.agent_policy import policy_version
    return {"version": policy_version(current_org_id())}


@router.put("/org-settings/agent-policy")
def put_agent_policy(body: _AgentPolicyBody, request: Request):
    """Set the organisation's agent policy. A person with ADMIN_MANAGE_ORG; never the agent."""
    _refuse_an_agent(request)
    from pramanyx.org.context import current_org_id, current_user_id
    from pramanyx.orgsettings.agent_policy import save_agent_policy
    from pramanyx.security.authz import caller
    try:
        save_agent_policy(current_org_id(), level=body.level, connections=body.connections, tools=body.tools,
                          set_by=current_user_id() or caller())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _agent_policy_view()


@router.delete("/org-settings/agent-policy")
def delete_agent_policy(request: Request):
    """Drop the saved policy — the organisation falls back to the default, `act`."""
    _refuse_an_agent(request)
    from pramanyx.org.context import current_org_id
    from pramanyx.orgsettings.agent_policy import clear_agent_policy
    clear_agent_policy(current_org_id())
    return _agent_policy_view()

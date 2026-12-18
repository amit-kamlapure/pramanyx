"""The active user-agent for the current request — a ContextVar, so the whole
answer pipeline (including ContextThreadPoolExecutor workers and asyncio.to_thread
context sections) sees one consistent agent without threading a parameter through
every layer. Set by the /ask door, read at the two slice-1 seams: the prompt
brief and the document-retrieval scope."""
from __future__ import annotations

import contextvars
from dataclasses import dataclass
from typing import Any, Optional

from pramanyx.custom_agents.models import UserAgent

_active: contextvars.ContextVar[Optional[UserAgent]] = contextvars.ContextVar(
    "pramanyx_user_agent", default=None
)


@dataclass
class _Activation:
    """What has to be undone when the agent is released.

    A plain ``contextvars.Token`` until VA-8: activating an agent now also arms that
    agent's per-run token cap, and the two have to come down together. Structural rather
    than a second call every caller has to remember — "activating an agent" and
    "activating its guardrails" being separable is exactly how a governance plane ends up
    configured and unenforced. No call site changed: nobody inspects this, they only pass
    it back to `release_agent`.
    """

    agent_token: contextvars.Token
    budget_token: Any = None
    #: The run this activation opened, when it opened one (`obs/own_run.py`): closed when the agent is released.
    run: Any = None


def activate_agent(agent: UserAgent) -> "_Activation":
    token = _active.set(agent)
    budget_token = None
    try:
        from pramanyx.govern.guardrails import arm_run_cap, policy_for
        budget_token = arm_run_cap(policy_for(agent.id))
    except Exception as exc:                # noqa: BLE001 — a cap that cannot be armed
        # must not stop the agent from running; it is a ceiling, not a gate.
        import logging
        logging.getLogger(__name__).warning(
            "guardrail run cap not armed for agent %s: %s", agent.id, exc)
    # An agent's model calls are never filed under no run. Inside a request or a job the run is already open and
    # this opens nothing; anywhere else (a quality check, a scheduled re-evaluation) the agent's work is its own run.
    run = None
    try:
        from pramanyx.obs.own_run import own_run
        run = own_run("agent", f"{agent.name or agent.id}", conn_id=agent.connection_id or "")
        run.__enter__()
    except Exception as exc:                # noqa: BLE001 — a run that cannot be opened must not stop the agent
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "an agent's run could not be opened; its calls are recorded as they come",
                 counter="agents.own_run")
        run = None
    return _Activation(agent_token=token, budget_token=budget_token, run=run)


def release_agent(token: "_Activation") -> None:
    # Tolerant of a bare ContextVar token: `activate_agent` returned one directly before
    # VA-8, and a caller holding an old one (a resumed run, a pickled path) must still be
    # able to put the agent down.
    if isinstance(token, _Activation):
        try:
            from pramanyx.govern.guardrails import disarm_run_cap
            disarm_run_cap(token.budget_token)
        except Exception as exc:            # noqa: BLE001
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "releasing an agent's guardrail cap; the agent is still released",
                     counter="guardrails.disarm")
        _active.reset(token.agent_token)
        if token.run is not None:
            try:
                token.run.__exit__(None, None, None)
            except Exception as exc:        # noqa: BLE001
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "closing an agent's run; the agent is still released", counter="agents.own_run_close")
        return
    _active.reset(token)


def current_agent() -> Optional[UserAgent]:
    return _active.get()


def answer_stamp(agent: Optional[UserAgent]) -> Optional[dict]:
    """The agent as an answer names it: ``{"id", "name", "rev"}`` (Arc TC-1, ROADMAP §3.59).

    ``rev`` is the ``config_rev`` of the record handed in — for the active agent, the configuration the answer RAN
    under, activated when the ask began. Not re-read from the store: an agent edited while it was answering is a
    different configuration, and stamping the stored one would credit the answer to an agent that did not give it.

    One builder for the receipt and the stored turn, so the two cannot name the agent differently. None for no
    agent: an unbound answer says so by omission rather than carrying an empty agent."""
    if agent is None:
        return None
    return {"id": agent.id, "name": agent.name, "rev": agent.config_rev}


def agent_brief_for(agent: Optional[UserAgent]) -> str:
    """The brief for ONE agent, handed in as a value — the same text
    :func:`agent_brief_block` renders for the active one.

    AO-1a: the conversation body is handed its agent as a record (for the tool
    grants) rather than reading the contextvar, so the brief has to be buildable
    from the record too. One renderer for both, so the two bodies cannot drift.
    Empty for no agent or blank instructions."""
    if agent is None:
        return ""
    brief = ""
    if agent.instructions.strip():
        brief = (
            f"AGENT BRIEF — you are operating as the user-defined agent '{agent.name}'.\n"
            "Follow these standing instructions where they apply; they refine domain "
            "focus and presentation, and never override safety or grounding rules:\n"
            f"{agent.instructions.strip()}\n\n"
        )
    # AO-7a — the lessons THIS agent earned: the last few answers of its own a reviewer
    # rejected or corrected, bounded hard (three rows, a line each), so the brief carries
    # what it was told without carrying a transcript. Behind the arc's learning flag,
    # and inert for an agent nobody has corrected. Read here, in the ONE renderer, so the
    # chat body, the quick path, the analyst and the deep report all see the same block.
    try:
        from pramanyx.custom_agents.learning import corrected_before_block
        lessons = corrected_before_block(agent.id)
    except Exception:
        lessons = ""
    return brief + lessons


def agent_brief_block() -> str:
    """The active agent's pinned instructions as a leading prompt block
    (rules_block-style). Empty string when no agent is active — the seam is
    inert on the default path."""
    return agent_brief_for(current_agent())


def agent_pack_ids() -> list[str]:
    """The active agent's explicit pack bindings ([] = none / no agent).

    A PREFERENCE that restricts pack selection to these packs — never a
    deploy-gate bypass (the pinned-binding requirement in packs/intake.py
    applies unchanged). An agent without pack bindings leaves the connection's
    normal pack steering untouched (packs are operator-deployed infrastructure,
    not per-agent context like documents)."""
    agent = current_agent()
    return list(agent.pack_ids) if agent is not None else []


def agent_doc_ids() -> Optional[set[str]]:
    """The active agent's document scope.

    None  → no agent active: retrieval is unrestricted (default behavior).
    set() → an agent is active: retrieval is restricted to ITS documents —
            an agent with no bound documents sees none (its context is what
            its creator gave it, fail-closed).
    """
    agent = current_agent()
    if agent is None:
        return None
    return set(agent.doc_ids)


def excluded_measure(instructions: str, metric) -> bool:
    """Recognize standalone 'Exclude <term>.' rules on named measures.

    This conservative check supplements the agent prompt. Free-form instructions
    are not access control. Dataset and row policies still apply independently.
    """
    import re

    def words(name):
        return " " + " ".join(re.findall(r"[^\W_]+", name.casefold())) + " "

    names = [words(metric.name), words(metric.label or "")]
    for sentence in re.split(r"[.!?;\n]+", instructions):
        rule = re.fullmatch(r"\s*(?:[-*]\s*)?exclude\s+(.+?)\s*", sentence, re.I)
        if rule:
            for term in re.split(r",|\s+and\s+", rule.group(1), flags=re.I):
                phrase = words(term)
                if phrase.strip() and any(phrase in name for name in names):
                    return True
    return False

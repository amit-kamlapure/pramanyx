"""The conversation's tools, sent lean: what a data question needs, and the rest a call away (2026-11-30).

The user: "Make sure we are [not] overloading the context.. the prompt must be lean — just enough to give a direction and
not load it with irrelevant context". Measured that day (`/obs/prompt-weight`): the conversation's tool loop was 73% of
every prompt token the platform spent, ~11,600 tokens a call, and ~8,900 of them were the 49 tool definitions sent with
every step — "draft an agent", "the platform's audit", "pause an automation" — to answer "revenue by category last month".

So a turn starts with the tools a question about the data uses, plus the groups its own words name ("every Monday" →
the automation tools; "my agent" → the agent tools), and one tool, ``more_tools``, that names every group still held
back and adds it, for the rest of the turn, when the conversation turns out to need it. ``converse_tools`` still builds
the whole roster (every test and guard reads it whole); this decides what goes on the wire.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from pramanyx.agent.tool_loop import ToolSpec

#: Work that is not answering a question about the data — each group, what it is for (said to the model) and its tools.
GROUPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "automations": ("schedules, monitors and recurring briefs: set one up, change it, pause or resume it",
                    ("draft_automation", "edit_automation", "pause_or_resume_automation", "draft_monitor", "draft_brief",
                     "investigation_cadence", "list_monitors")),
    "agents": ("agents: draft one, set its limits, grant it an action, hand it a task, read what one rests on",
               ("draft_agent", "set_agent_limit", "propose_agent_grant", "delegate_task", "ground_agent")),
    "platform": ("the platform itself: how to use it, its runs, traces, audit, usage, limits, accuracy, connections, and "
                 "the person's own preferences",
                 ("platform_guide", "platform_help", "platform_traces", "platform_audit", "platform_usage",
                  "platform_limits", "platform_runs", "platform_premortem", "answer_accuracy",
                  "list_platform_connections", "set_preference", "list_runs", "inspect_run", "read_run_span")),
    "lineage": ("where a table's data comes from, what depends on it, and how much it is used",
                ("table_popularity", "table_origin", "table_dependents")),
    "knowledge": ("notes for others, industry packs, and moves the platform missed",
                  ("propose_context_note", "review_missed_move", "read_pack", "list_packs")),
    "apps": ("building a custom app: a page written whole on the person's data, tested before it is kept",
             ("app_catalog", "app_try", "app_write")),
    "record": ("the Record: its claims and what was restated, the contract every agent is held to, and writing a claim "
               "with its warrant",
               ("read_claims", "read_restatements", "read_contract", "post_claim")),
}

#: A question's own words that name a group: its tools go on the wire from the first step.
_NAMES = {
    "automations": re.compile(r"\b(schedul\w*|every\s+(day|week|month|morning|evening|hour|monday|tuesday|wednesday|"
                              r"thursday|friday|saturday|sunday)|daily|weekly|monthly|monitor\w*|alert\w*|automat\w*|"
                              r"remind\w*|cadence|recurring|pause|resume)\b", re.I),
    "agents": re.compile(r"\b(agents?|delegat\w*)\b", re.I),
    "platform": re.compile(r"\b(usage|spend|spent|cost|traces?|audit\w*|limits?|budget|accuracy|how (do|can|should) i|"
                           r"help|guide|settings?|preferences?|dark mode|light mode|theme|connections?|pramanyx)\b", re.I),
    "lineage": re.compile(r"\b(origin|lineage|upstream|downstream|depends?|depending|dependents?|popular\w*|"
                          r"comes? from|who uses)\b", re.I),
    "knowledge": re.compile(r"\b(notes?|packs?|missed)\b", re.I),
    "apps": re.compile(r"\b(build|make|create)\b.{0,40}\b(app|page|tool|game)s?\b", re.I),
    "record": re.compile(r"\b(claims?|ledger|record|restate\w*|contract|warrants?)\b", re.I),
}


def group_of(name: str) -> str:
    """The group a tool is held back in, or "" for one every turn is given."""
    return next((g for g, (_purpose, names) in GROUPS.items() if name in names), "")


def named_by(question: str) -> set[str]:
    """The groups a question's own words name."""
    return {g for g, rx in _NAMES.items() if rx.search(question or "")}


def lean_roster(tools: "list[ToolSpec]", question: str) -> "list[ToolSpec]":
    """What goes on the wire for this turn: the data tools, the groups the question names, and ``more_tools`` for the
    rest. The list is the loop's own, and ``more_tools`` adds to it in place — from the next step the group is there."""
    from pramanyx.agent.tool_loop import ToolSpec

    wanted = named_by(question)
    lean = [t for t in tools if not group_of(t.name) or group_of(t.name) in wanted]
    held: dict[str, list] = {}
    for t in tools:
        g = group_of(t.name)
        if g and g not in wanted:
            held.setdefault(g, []).append(t)
    if not held:
        return lean

    def more(args: dict) -> dict:
        group = str((args or {}).get("group") or "")
        specs = held.pop(group, None)
        if specs is None:
            return {"added": [], "summary": f"No such group, or already added. Groups: {', '.join(held) or 'none'}."}
        on_wire = {t.name for t in lean}
        added = [t for t in specs if t.name not in on_wire]
        lean[-1:-1] = added                      # before `more_tools`, which stays last
        return {"added": [t.name for t in added], "summary": f"Added the {group} tools; use them from your next step."}

    lean.append(ToolSpec(
        name="more_tools",
        description=("Tools for work other than answering a question about the data, added to this conversation when it "
                     "needs them. Call with a group to add its tools; they are usable from your next step. Groups: "
                     + "; ".join(f"{g} — {GROUPS[g][0]} ({', '.join(t.name for t in held[g])})" for g in held) + "."),
        parameters={"type": "object", "properties": {"group": {"type": "string", "enum": sorted(held)}},
                    "required": ["group"]},
        run=more,
    ))
    return lean

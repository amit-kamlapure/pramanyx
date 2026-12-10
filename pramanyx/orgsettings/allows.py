"""What an organisation allows Pramanyx to do — the four choices that were flags (ROADMAP §3.65, 2026-10-28), and the
ones added since (`read_query_history`, Arc NV-3, 2026-11-04 — born a setting, never a flag).

Each is an admin's setting in the organisation settings, off by default. While a setting has never been set, the
environment variable of the flag it replaced still answers, so an install that ran one through its env keeps it until
an admin decides; once set, the setting is the answer and the variable is not read. A setting that replaced no flag
lists no variable: unset reads as off.

Unset is a choice a person can return to (audit R11, 2026-12-10): "Use the install's default" stores ``None``, never
the default's value — so the variable answers again, exactly as before anyone chose. Saving an explicit ``False``
because it looked like the default would silence a variable the install was started with, without anyone saying so.
What is in force, and why, is :func:`allow_state` — what Settings shows for each: on or off, and whether an admin
chose it (who, when — kept in ``OrgSettings.allows_chosen``), the former variable decides, or nobody chose.
"""
from __future__ import annotations

import os

#: Each setting → the variables of the flags it replaced.
FORMER_ENV: dict[str, tuple[str, ...]] = {
    "share_aggregates": ("PRAMANYX_AGGREGATES_SHARE",),
    "outside_row_model": ("PRAMANYX_SEMOPS_JEV_CHEAP_TIER",),
    "reason_to_read_runs": ("PRAMANYX_GOVERN_JUSTIFICATIONS",),
    "scheduled_model_work": ("PRAMANYX_AGENTS_TESTING_CENTRE", "PRAMANYX_AGENTS_LEARNING_LOOP"),
    "read_query_history": (),
    # Track D1 (docs/TENX_PROGRAM_2026-11-05.md, 2026-11-06) — rows copied out of one source into the federation
    # engine for a cross-source join. Data stays in the warehouse by default; a copy is an admin's choice.
    "copy_rows_across_sources": (),
    # 2026-11-13 — the coworker (coworker/) asks its model through Pramanyx, with the organisation's models and
    # keys. What it sends is a conversation, and it leaves for that provider; lending the keys is an admin's choice.
    "coworker_models": (),
    # 2026-11-15 (the coworker plan) — the coworker may search the open web for outside context: a holiday, the
    # news, a competitor's announcement. The words searched leave the install for the search provider.
    "web_search": (),
    # 2026-11-23 (`pramanyx/training/`) — the organisation's approved knowledge becomes the weights of a model of its
    # own, trained on this install's hardware; nothing leaves the install. Weights anyone in the organisation may ask
    # are a governance posture, and the admin's to take.
    "train_own_model": (),
    # Audit R10b (2026-12-09), a trial — the coworker's memory of each person kept by Hindsight (`memory/person.py`):
    # what a person asks to be remembered is sent to that service and to the model it extracts facts with.
    "coworker_memory_hindsight": (),
}

#: Where a person changes them, for the sentences that say a thing is off.
WHERE = "Settings ▸ Organization ▸ What Pramanyx may do"


def _env_on(setting: str) -> str:
    """The former flag's variable that turns ``setting`` on in this process's environment, or ""."""
    return next((var for var in FORMER_ENV[setting]
                 if os.getenv(var, "").strip().lower() in ("1", "true", "yes", "on")), "")


def allow_state(setting: str, stored=None) -> dict:
    """What is in force for ``setting`` and why — ``{allowed, set, source, variable, chosen_by, chosen_at}``. ``source``
    is ``chosen`` (an admin's answer; who and when, when it was kept), ``environment`` (unset, and the former flag's
    ``variable`` is on in this install's environment) or ``default`` (unset, nobody chose: off)."""
    from pramanyx.orgsettings.store import load_org_settings
    if setting not in FORMER_ENV:
        raise KeyError(f"unknown organisation setting {setting!r}")
    stored = stored if stored is not None else load_org_settings()
    value = getattr(stored, setting)
    who = dict((getattr(stored, "allows_chosen", None) or {}).get(setting) or {})
    if value is not None:
        return {"allowed": bool(value), "set": True, "source": "chosen", "variable": "",
                "chosen_by": str(who.get("by") or ""), "chosen_at": str(who.get("at") or "")}
    var = _env_on(setting)
    return {"allowed": bool(var), "set": False, "source": "environment" if var else "default", "variable": var,
            "chosen_by": "", "chosen_at": ""}


def allows(setting: str) -> bool:
    """Whether the organisation allows ``setting`` — its admin's answer, or while unset the former flag's variable."""
    from pramanyx.orgsettings.store import load_org_settings
    if setting not in FORMER_ENV:
        raise KeyError(f"unknown organisation setting {setting!r}")
    value = getattr(load_org_settings(), setting)
    if value is not None:
        return bool(value)
    return bool(_env_on(setting))

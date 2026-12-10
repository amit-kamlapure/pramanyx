"""Schedules & alerts — the one read behind the rail's page of everything that runs by itself (audit R9, 2026-12-09):
monitors, automations (the coworker's among them), Briefing schedules, app subscriptions and Delivery triggers, each with
its state, when it runs and where it is edited (`automations/schedules_view.py`). A read; it changes nothing.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request

router = APIRouter(tags=["schedules"])


@router.get("/schedules")
def get_schedules(request: Request, workspace_id: Optional[str] = None) -> dict:
    """Everything that runs by itself on the connections in view: ``items`` — each with ``kind``, ``state`` and
    ``state_words`` (on · paused · off · failed · muted · ended), ``said`` (when, in words, its clock named),
    ``next_run`` (UTC), its last run and where it goes, and ``edit`` — the page it is changed on; ``counts`` by kind;
    ``not_read``, what could not be read."""
    from pramanyx.automations.schedules_view import everything_scheduled
    from pramanyx.routers.discover import scope_of
    return everything_scheduled(scope_of(request, workspace_id, None))

"""Recognise requests to create or change a dashboard in chat.

The dashboard drafter takes the area a person names and runs the model
(CT-9, `pramanyx/dashboards/ask.py`). Since CT-7 the chat drafts none. So a
request typed into the chat — "Build me a returns dashboard" — was read as a question about data:
the clarify gate asked "which metric, and over what time period?" of two of the ten asks in the
CT receipt, and the rest were answered as queries, with nothing anywhere saying where dashboards
are made. The door now recognises the request and says where.

The message must name a dashboard (including a recognised alias) and ask for one
with a verb or a phrase like "Dashboard with revenue, units and AOV."
"Which dashboard metrics moved?" is a question about data.
"""
from __future__ import annotations

import re

_THING = re.compile(r"\b(cockpits?|dashboards?|boards?)\b", re.IGNORECASE)
_ASKED = re.compile(
    r"\b(build|make|create|set\s+up|setup|design|draft|put\s+together|give\s+me|i\s+want|"
    r"i\s+need|i'd\s+like|add|edit|change|rearrange|update)\b", re.IGNORECASE)
_ORDERED = re.compile(r"^\s*(?:an?\s+|my\s+|the\s+)?(?:\w+\s+)?(cockpit|dashboard|board)\s+"
                      r"(?:with|for|of|showing)\b", re.IGNORECASE)


def is_dashboard_ask(question: str) -> bool:
    """True when the message asks for a dashboard to be made or changed."""
    q = question or ""
    return bool(_THING.search(q) and (_ASKED.search(q) or _ORDERED.match(q)))


def where_dashboards_are_made() -> str:
    """The sentence the chat answers a dashboard request with — no model call."""
    return ("Dashboards are drafted in the Briefing, in its Dashboards tab: name the area — returns, "
            "pricing, the operations team — and a model drafts one there for you to keep or "
            "discard. This chat answers questions about the data.")

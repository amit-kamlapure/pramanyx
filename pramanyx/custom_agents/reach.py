"""How an outside caller reaches a custom agent — the doors of Arc AO-5, and the one fold
that every headless door shares.

A door hands a question to the ask door AS the agent (`agent_id`), names the caller as a
principal the identity plane can attribute (`principal_ref`, RC-4), and folds the SSE
stream into one answer: the headline, the SQL that ran, the rows, the receipt. The fold is
the same for the HTTP door, the webhook, the A2A endpoint and the Teams reply — one copy,
so four doors cannot drift on what "the answer" is.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

#: The caller's provider prefixes, as the identity plane reads them (`identity/models.py`).
PRINCIPAL_PROVIDERS = ("api", "slack", "web", "automation", "system")


def principal_for(door: str, who: str = "") -> str:
    """`api:<door>:<who>` — attributable, never trusted over a real session (RC-4)."""
    who = re.sub(r"[^A-Za-z0-9._@-]", "", who or "")[:64] or "anonymous"
    return f"api:{door}:{who}"


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    return s[:40] or "agent"


def mcp_tool_name(agent) -> str:
    """The tool an MCP client sees for this agent: `ask_<slug>`."""
    return f"ask_{slug(getattr(agent, 'name', '') or getattr(agent, 'id', ''))}"


def start_fold(agent_id: str, question: str, connection_id: str = "") -> dict[str, Any]:
    """An answer before its first frame — the shape every headless door hands back.

    ``connection`` is the connection it was asked on, as `ask` names it (2026-12-09): a verdict on the answer is
    given on a connection, and the coworker's card drew no 👍 👎 for an agent's answer because it named none."""
    from pramanyx.answer.envelope import EnvelopeFolder
    # `_folder` folds every frame into the answer envelope as it lands, for a stream that ends without the `envelope`
    # frame the ask door sends last (a platform from before it, a stream cut short); `finish_fold` takes it off.
    return {"agent_id": agent_id, "question": question, "connection": connection_id or "", "headline": "",
            "sql": "", "columns": [], "rows": [], "row_count": None,
            "receipt_id": "", "investigation_id": "", "error": "",
            "truncated": False, "frames": 0, "envelope": None, "_deltas": [],
            "_folder": EnvelopeFolder(question=question)}


def fold_frame(out: dict[str, Any], frame: dict[str, Any], *, max_rows: int = 200) -> None:
    """Fold one frame of the ask stream into the answer.

    The one copy of what a door keeps. It is here, apart from the stream that feeds it, so the
    MCP client — which reads the same frames over HTTP, not in process — folds with this and
    not with a copy of it. It had a copy: first-wins columns, last-wins SQL and appended rows,
    the fold this one replaced on 2026-10-03. Receipt 2026-11-13: an agent's turn ran its
    ranking and then a date-coverage check, and the copy handed back the ranking's columns
    over both queries' rows — a date in the category column — under the check's SQL.
    """
    out["frames"] += 1
    t = frame.get("type")
    folder = out.get("_folder")
    if folder is not None and t:
        folder.feed(str(t), frame)
    if t == "envelope":
        # The answer as the ask door folded it (`answer/envelope.py`) — the one answer object every door draws; its
        # grid carries the rows this fold keeps, and says how many it had when that is more.
        from pramanyx.answer.envelope import capped
        if isinstance(frame.get("envelope"), dict):
            out["envelope"] = capped(frame["envelope"], max_rows)
    elif t == "headline":
        out["headline"] = str(frame.get("headline") or "")
    elif t == "headline_delta":
        out["_deltas"].append(str(frame.get("headline") or frame.get("delta") or ""))
    elif t == "sql":
        out["sql"] = str(frame.get("sql") or "")
        if out.get("semantic_plan", {}).get("sql") != out["sql"]:
            out.pop("semantic_plan", None)
    elif t == "guard_receipt" and frame.get("semantic_plan"):
        out["semantic_plan"] = frame["semantic_plan"]
    elif t == "columns":
        # Last wins, as the Slack bot reads it: a turn may run several queries and
        # emit its grid more than once; the one the closing prose is about is the one
        # it finished on. Receipt 2026-10-03: first-wins columns + appended rows gave
        # a door caller one row twice.
        out["columns"] = list(frame.get("columns") or [])
    elif t == "rows":
        rows = list(frame.get("rows") or [])
        out["rows"] = rows[:max_rows]
        out["truncated"] = len(rows) > max_rows
        # The count is this grid's: an earlier query's count must not stand over a later one's rows.
        out["row_count"] = frame.get("row_count")
    elif t == "receipt_id":
        out["receipt_id"] = str(frame.get("receipt_id") or frame.get("id") or "")
    elif t == "error":
        out["error"] = str(frame.get("message") or frame.get("error") or "error")
    elif t == "already_running":
        # The agent's conversation was handed a deep analysis of this question already under way (`agent/one_run.py`):
        # its id, which the turn's own `done` below would otherwise stand over, and what was said of it.
        out["deep_analysis"] = {"investigation_id": str(frame.get("investigation_id") or ""),
                                "already_running": str(frame.get("already_running") or "")}
    elif t == "done":
        # The quick path names the turn here as `inv_id` (the deep path as
        # `investigation_id` on its start frame). Receipt 2026-10-03: the fold read
        # one spelling, so a door answer carried a receipt and no turn to judge.
        out["investigation_id"] = str(frame.get("investigation_id") or frame.get("inv_id")
                                      or out["investigation_id"])
    if frame.get("investigation_id") and not out["investigation_id"]:
        out["investigation_id"] = str(frame["investigation_id"])


def finish_fold(out: dict[str, Any], *, max_rows: int = 200) -> dict[str, Any]:
    """Close the answer once the stream has ended: the headline from its deltas, the row count — and the envelope,
    folded here from the frames seen when the stream sent none (None when they said nothing to fold)."""
    folder = out.pop("_folder", None)
    if not out.get("envelope") and folder is not None:
        from pramanyx.answer.envelope import capped
        env = folder.finish()
        out["envelope"] = capped(env.model_dump(), max_rows) if env.has_answer else None
    deltas = out.pop("_deltas", [])
    if not out["headline"] and deltas:
        # Deltas may be cumulative or incremental; the longest tail is the whole headline.
        out["headline"] = max(deltas, key=len) if any(d.startswith(deltas[0][:3]) for d in deltas[1:]) \
            else "".join(deltas)
    if out["row_count"] is None:
        out["row_count"] = len(out["rows"]) if out["rows"] else None
    return out


async def fold_ask(*, agent_id: str, question: str, connection_id: str = "",
                   principal_ref: str = "", session_id: str = "", depth: str = "auto",
                   max_rows: int = 200) -> dict[str, Any]:
    """Run one question AS the agent through the ask door and fold the stream.

    Every frame the stream carries is the stream's business; the fold keeps the few a
    caller with no screen can use: the headline (the final one, else the deltas joined),
    the SQL that ran, the columns and up to ``max_rows`` rows, the receipt and the
    investigation id so a verdict can follow. An error frame is the answer's `error`.
    """
    from pramanyx.routers.investigations import AskRequest, build_ask_stream
    req = AskRequest(question=question, connection_id=connection_id or "workspace",
                     agent_id=agent_id, principal_ref=principal_ref or None,
                     session_id=session_id or "", depth=depth, allow_clarify=False)
    out = start_fold(agent_id, question, connection_id=req.connection_id)
    async for sse in build_ask_stream(req, None):
        for line in str(sse).splitlines():
            if not line.startswith("data:"):
                continue
            try:
                frame = json.loads(line[5:].strip() or "{}")
            except json.JSONDecodeError as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "a door's SSE frame was not JSON; the fold skips it and keeps reading",
                         counter="agents.door_frame_unparsed")
                continue
            fold_frame(out, frame, max_rows=max_rows)
    return finish_fold(out, max_rows=max_rows)


def doors_for(agent, *, public_api: str = "", public_web: str = "") -> dict[str, Any]:
    """Every door this agent has, each with its state — what the Doors tab lists."""
    from pramanyx.custom_agents.keys import agent_key_issued_at
    issued = agent_key_issued_at(agent.id)
    api = (public_api or "").rstrip("/")
    web = (public_web or "").rstrip("/")
    key_hint = ("issue a key on the agent's Doors tab" if not issued else "")
    doors: dict[str, Any] = {
        "mcp": {"state": "open" if agent.enabled else "paused", "tool": mcp_tool_name(agent),
                "how": "the Pramanyx MCP server registers one tool per enabled custom agent at "
                       "start (`python -m pramanyx.mcp`); its caller is a principal the "
                       "verdict and spend records attribute"},
        "http": {"state": "open" if issued and agent.enabled else ("no key" if not issued else "paused"),
                 "key_issued_at": issued,
                 "url": f"{api}/doors/agents/{agent.id}/ask" if api else f"/doors/agents/{agent.id}/ask",
                 "hint": key_hint},
        "embed": {"state": "open" if issued and agent.enabled else "needs the HTTP key",
                  "url": f"{web}/embed/agent/{agent.id}" if web else f"/embed/agent/{agent.id}"},
        "webhook": {"state": "open" if issued and agent.enabled else "needs the HTTP key",
                    "url": f"{api}/doors/agents/{agent.id}/webhook" if api else f"/doors/agents/{agent.id}/webhook"},
        "a2a": {"state": "open" if issued and agent.enabled else "needs the HTTP key",
                "card": f"{api}/.well-known/agent.json" if api else "/.well-known/agent.json",
                "url": f"{api}/doors/a2a/{agent.id}" if api else f"/doors/a2a/{agent.id}"},
    }
    # Arc FA, FA-7 — the grounding read.
    from pramanyx.custom_agents.grounding_read import door_state
    doors["grounding"] = {**door_state(agent, issued=bool(issued)),
                          "url": f"{api}/doors/agents/{agent.id}/grounding" if api
                          else f"/doors/agents/{agent.id}/grounding"}
    return doors


def a2a_card(agents: list, *, public_api: str = "") -> dict[str, Any]:
    """An Agent Card (A2A): Pramanyx as one agent whose SKILLS are the enabled custom agents,
    each reachable at its own endpoint with the same bearer key as the HTTP door."""
    api = (public_api or "").rstrip("/")
    return {
        "name": "Pramanyx",
        "description": "Governed answers over connected data — each skill is a custom agent "
                       "with its own scope and stance; every answer carries its SQL and a receipt.",
        "url": f"{api}/doors/a2a" if api else "/doors/a2a",
        "version": "1",
        "capabilities": {"streaming": False, "pushNotifications": False, "stateTransitionHistory": False},
        "authentication": {"schemes": ["bearer"],
                           "credentials": "the agent's HTTP key, issued on its Doors tab"},
        "defaultInputModes": ["text"], "defaultOutputModes": ["text", "application/json"],
        "skills": [{
            "id": a.id, "name": a.name, "description": a.purpose or (a.instructions or "")[:200],
            "tags": [t for t in ("data", a.connection_id, a.schema_scope) if t],
            "url": f"{api}/doors/a2a/{a.id}" if api else f"/doors/a2a/{a.id}",
        } for a in agents if getattr(a, "enabled", True)],
    }


def a2a_task(task_id: str, answer: dict, *, context_id: str = "") -> dict[str, Any]:
    """An A2A Task for one folded answer: completed with the headline as a text part and
    the SQL + rows as a data part; failed when the fold carried an error."""
    failed = bool(answer.get("error"))
    parts: list[dict[str, Any]] = [{"kind": "text", "text": answer.get("error") or answer.get("headline") or ""}]
    if not failed:
        parts.append({"kind": "data", "data": {
            "sql": answer.get("sql"), "columns": answer.get("columns"), "rows": answer.get("rows"),
            **({"semantic_plan": answer["semantic_plan"]} if answer.get("semantic_plan") else {}),
            "row_count": answer.get("row_count"), "truncated": answer.get("truncated"),
            "receipt_id": answer.get("receipt_id"), "investigation_id": answer.get("investigation_id")}})
    return {
        "id": task_id, "contextId": context_id or task_id,
        "status": {"state": "failed" if failed else "completed"},
        "artifacts": [] if failed else [{"artifactId": f"{task_id}-answer", "name": "answer", "parts": parts}],
        "history": [],
    }


def text_of_message(message: Optional[dict]) -> str:
    """The text parts of an A2A message, joined."""
    if not isinstance(message, dict):
        return ""
    parts = message.get("parts") or []
    return " ".join(str(p.get("text") or "") for p in parts
                    if isinstance(p, dict) and (p.get("kind") == "text" or "text" in p)).strip()

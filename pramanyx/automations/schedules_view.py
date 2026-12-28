"""Schedules & alerts — everything that runs by itself, in one list (audit R9, 2026-12-09; the owner: "one Schedules &
alerts page — yes").

The audit's new user found six places for what runs on its own: Monitors, Admin ▸ Delivery (not in the rail), Agent Ops
▸ Automations, the Briefing's Schedule, an app's Subscribe, and the coworker's schedules — and a contradiction between
two of them: the Briefing said it was "pushed to a Delivery trigger" while Delivery showed "0 Triggers" (that schedule
posts through a Slack bot; it never used a trigger). This module reads each of those stores, as it stands, into one
list. It owns nothing and changes nothing: every row says where it is edited, and that page stays where it was (a
feature moves, never vanishes).

Each row says what it is, its state in words — on, paused (and why), off, failed at its last run, ended — when it runs
in words with its clock named (`recurrence.said_when`, the one reading of a schedule), and its next run as an instant
(UTC, read by the scheduler's own trigger, `engine.next_fire_utc`), which the page says in the person's own clock. What
does not run on a clock says what it runs on. A store that could not be read is named in ``not_read`` — withheld is
said, never implied.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

#: The kinds, in the order the page lists them.
KINDS = ("monitor", "automation", "briefing", "app_subscription", "delivery_trigger")
KIND_WORDS = {"monitor": "Monitor", "automation": "Automation", "briefing": "Briefing schedule",
              "app_subscription": "App subscription", "delivery_trigger": "Delivery trigger"}

#: How the coworker marks a schedule it set up from a conversation (`mcp/client.py`'s `schedule`): the sentence it adds to
#: the automation's description. Read, never written, here.
FROM_A_CONVERSATION = "Set up from a conversation"

#: An automation's run that went wrong, in the store's words.
_FAILED = {"failed", "error", "dispatch_error"}


def _href(**params: str) -> str:
    return "?" + urlencode({k: v for k, v in params.items() if v})


def _iso(t: Optional[datetime]) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else ""


def _moment(stamp: Any) -> Optional[datetime]:
    try:
        read = datetime.fromisoformat(str(stamp or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return read if read.tzinfo else read.replace(tzinfo=timezone.utc)


def _when(cron: str, tz: str = "") -> tuple[str, str]:
    """``(said, next_run)`` for a schedule expression — in words, its clock named, and its next run in UTC."""
    from pramanyx.automations.engine import next_fire_utc
    from pramanyx.automations.recurrence import said_when
    if not cron:
        return "", ""
    return said_when(cron, tz), _iso(next_fire_utc(cron, datetime.now(timezone.utc), tz))


def _row(kind: str, id: str, name: str, *, state: str, state_words: str, connection_id: str = "", said: str = "",
         timezone_: str = "UTC", next_run: str = "", last_run_at: str = "", last_status: str = "", last_error: str = "",
         goes_to: str = "", origin: str = "", edit: str = "", edit_words: str = "") -> dict:
    return {"kind": kind, "kind_words": KIND_WORDS[kind], "id": id, "name": name, "connection_id": connection_id,
            "state": state, "state_words": state_words, "said": said, "timezone": timezone_,
            "next_run": next_run if state in ("on", "muted", "failed") else "", "last_run_at": last_run_at,
            "last_status": last_status, "last_error": last_error[:200], "goes_to": goes_to, "origin": origin,
            "edit": edit, "edit_words": edit_words}


# ── each store ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _monitors(allowed: set, triggers: dict, *, monitors=None) -> list[dict]:
    from pramanyx.monitors.store import list_monitors
    out = []
    for m in list_monitors() if monitors is None else monitors:
        if m.conn_id not in allowed:
            continue
        said, nxt = _when(m.check_cron, "UTC")
        if m.enabled:
            state, words = "on", "On"
        elif m.paused_reason:
            state, words = "paused", f"Paused by the platform: {m.paused_reason}"
        else:
            state, words = "off", "Off"
        channel = m.notification_channel or "in_app"
        goes = "In the app (the Inbox's Alerts)" if channel == "in_app" else (
            f"Delivery trigger “{triggers[channel]}”" if channel in triggers else f"Delivery trigger {channel} — not found")
        out.append(_row("monitor", m.id, m.name, state=state, state_words=words, connection_id=m.conn_id, said=said,
                        next_run=nxt, goes_to=goes, edit=_href(tab="monitors", conn=m.conn_id, monitor=m.id),
                        edit_words="Edit in Monitors"))
    return out


def automation_rows(allowed: set, workspace_id: Optional[str], *, automations=None) -> list[dict]:
    from pramanyx.automations.engine import ended_reason, last_delivery_claim, next_fire_utc
    from pramanyx.automations.recurrence import said_when
    from pramanyx.automations.store import last_checks, last_run, list_automations
    from pramanyx.metastore import scoped_to_workspace
    now = datetime.now(timezone.utc)
    out = []
    rows = list_automations(None, False) if automations is None else automations
    visible = [a for a in scoped_to_workspace(rows, key="conn_id", workspace_id=workspace_id)
               if a.conn_id in allowed]
    checks = last_checks([a.id for a in visible])
    for a in visible:
        tz = a.timezone or "UTC"
        # Use the same clock as _schedule_fired, including quiet checks and pre-send claims.
        check = checks.get(a.id, {})
        checked = _moment(check.get("checked_at"))
        ran = _moment(a.last_run_at)
        claimed = _moment(last_delivery_claim(a.id))
        attempted = max(filter(None, (ran, claimed)), default=None)
        ticked = max(filter(None, (checked, attempted)), default=None) or _moment(a.created_at) or now
        ended = ended_reason(a, now, since=ticked)
        until = _moment(a.paused_until)
        muted = until is not None and until > now
        whens = [c for c in a.conditions if c.kind == "schedule"]
        base = until if muted else min(ticked, now)
        times = [t for c in whens if (t := next_fire_utc(c.cron, base, a.timezone)) is not None]
        said = "; ".join(said_when(c.cron, a.timezone) for c in whens) or (
            "When " + ", ".join(sorted({c.kind.replace("_", " ") for c in a.conditions})) + " — not on a clock")
        status = str(a.last_status or "")
        history = False
        diagnosis = ""
        if status in _FAILED:
            run = last_run(a.id)
            error = (run.error or "").lower() if run else ""
            # Return classifications only. Provider exceptions can include SQL and credentials.
            if "no built ontology" in error:
                diagnosis = "No ontology was available for the connection."
            elif "timeout" in error or "timed out" in error:
                diagnosis = ("The sign-in service timed out." if "oauth" in error
                             else "The source check timed out.")
            else:
                diagnosis = "The last attempt failed. Review the run log."
            # A waiting tick cannot prove that a send recovered. Only retire a probe
            # error after a subsequent evaluation or a revised, still waiting rule.
            if (error.startswith("probeunavailable:") and ran and checked and checked > ran
                    and check.get("outcome") == "not_fired"):
                revised = _moment(a.updated_at)
                if not whens:
                    history = True
                    diagnosis += " A later condition check did not trigger delivery."
                elif revised and ran < revised <= checked:
                    history = True
                    diagnosis += " Schedule updated since then. Awaiting a scheduled result."
        if ended:
            state, words = "ended", f"Ended: {ended}"
        elif not a.enabled:
            state, words = "off", "Off"
        elif muted:
            state, words = "muted", f"Paused until {a.paused_until}"
        elif status in _FAILED and not history:
            state, words = "failed", "Last attempt failed"
        elif history:
            state, words = "on", "On · Past error"
        else:
            state, words = "on", "On"
        steps = [e.kind for e in a.effects]
        goes = ", ".join(dict.fromkeys(s.replace("_", " ") for s in steps))
        origin = ("Made in a conversation with the coworker" if FROM_A_CONVERSATION in (a.description or "")
                  else "An app's question" if a.name.startswith("Dashboard question") else "")
        out.append(_row("automation", a.id, a.name, state=state, state_words=words, connection_id=a.conn_id, said=said,
                        timezone_=tz, next_run=_iso(min(times)) if times else "", last_run_at=str(a.last_run_at or ""),
                        last_status=status, goes_to=goes, origin=origin,
                        edit=_href(tab="agentic-ops", layer="automations", conn=a.conn_id, automation=a.id),
                        edit_words="Edit in Agent Ops ▸ Automations"))
        row = out[-1]
        row.update(last_check_at=_iso(checked), attempted_at=_iso(attempted), diagnosis=diagnosis,
                   historical_error=history, overdue=bool(state in ("on", "failed") and times and min(times) < now))
    return out


def metric_impact(left, right):
    """Explicit references only. The caller already checked access to both receipts."""
    from pramanyx.automations.store import list_automations
    from pramanyx.monitors.store import list_monitors
    from pramanyx.semantic.metrics import get_metric, home_schema, same_dataset
    from pramanyx.workspace.context import current_workspace_id

    answers = [(side, a) for side, a in zip("AB", (left, right)) if a.get("metric")]
    items, missing = [], []
    workspace = current_workspace_id()
    for conn in sorted({a["connection"] for _, a in answers}):
        def match(name, schema):
            named = [(s, a) for s, a in answers if a["connection"] == conn and a["metric"] == name]
            if not named:
                return None
            try:
                metric = get_metric(name, connection_id=conn, schema_name=schema or None, require_unambiguous=True)
            except ValueError:
                return "Choose a dataset"
            if not metric or metric.status != "approved":
                return "Review definition"
            scope = schema or home_schema(metric)
            sides = [s for s, a in named if same_dataset(a["schema"], scope)]
            return " + ".join(sides) or None

        def append(row, links):
            items.append({**{key: row[key] for key in ("kind", "id", "name", "state_words", "next_run", "said", "edit")},
                          "links": sorted(set(links))})

        monitors = {}
        try:
            relevant = []
            for m in list_monitors(conn):
                if m.conn_id != conn or m.custom_sql or not m.metric_name:
                    continue
                side = match(m.metric_name, m.schema_name)
                if side:
                    monitors[m.id] = side
                    relevant.append(m)
            for row in _monitors({conn}, {}, monitors=relevant):
                append(row, [monitors[row["id"]]])
        except Exception:
            logger.warning("Could not preview dependent monitors", exc_info=True)
            missing.append("monitors")
        try:
            related, links = [], {}
            for auto in list_automations(conn):
                if auto.conn_id != conn or (auto.workspace_id and auto.workspace_id != workspace):
                    continue
                refs = [monitors[c.monitor_id] for c in auto.conditions if c.kind == "metric" and c.monitor_id in monitors]
                for step in auto.effects:
                    if step.kind == "metric_value":
                        side = match(step.metric, str(step.config.get("schema_name") or "").strip())
                        if side:
                            refs.append(side)
                    if step.kind == "monitor" and step.config.get("monitor_id") in monitors:
                        refs.append(monitors[step.config["monitor_id"]])
                if refs:
                    related.append(auto)
                    links[auto.id] = refs
            for row in automation_rows({conn}, workspace, automations=related):
                append(row, links[row["id"]])
        except Exception:
            logger.warning("Could not preview dependent automations", exc_info=True)
            missing.append("automations")
    return {"items": sorted(items, key=lambda i: (i["next_run"] or "~", i["name"])), "not_read": sorted(set(missing))}


def _subscriptions(allowed: set, triggers: dict, workspace_id=None) -> list[dict]:
    from pramanyx.briefing.approval import approval_status, legacy_without_creator
    from pramanyx.briefing.store import list_subscriptions
    out = []
    for s in list_subscriptions():
        if (s.workspace_wide and s.workspace_id != workspace_id) or (not s.workspace_wide and s.conn_id not in allowed):
            continue
        cron = s.resolved_cron()
        said, nxt = _when(cron, "UTC")
        status = str(s.last_status or "")
        review = approval_status(s)["state"] if s.enabled and s.content == "briefing" else None
        if not s.enabled:
            state, words = "paused", "Paused"
        elif review and review not in {"approved", "legacy"}:
            state = "approval"
            words = {"unassigned": "Owner needed", "reapproval_required": "Reapproval needed"}.get(
                review, "Awaiting approval")
        elif status and status != "ok":
            state, words = "failed", "On — its last send failed"
        else:
            state, words = "on", "On"
        if review == "legacy" or (not s.enabled and legacy_without_creator(s)):
            words += " · Owner unknown"
        if s.bot_id:
            goes = f"Slack bot to {s.channel or 'its channel'} — not a Delivery trigger"
        elif s.trigger_id:
            goes = (f"Delivery trigger “{triggers[s.trigger_id]}”" if s.trigger_id in triggers
                    else f"Delivery trigger {s.trigger_id} — not found")
        elif s.email_to:
            goes = f"Email to {s.email_to}"
        else:
            goes = "Workspace Briefing" if s.workspace_wide else "Nowhere set"
        if s.content == "dashboard":
            kind, edit = "app_subscription", _href(tab="intelligence", layer="dashboards", conn=s.conn_id,
                                                  dashboard=str(s.dashboard or ""))
            edit_words = "Edit on its app (⋮ ▸ Subscribe…)"
        else:
            kind = "briefing"
            edit = (_href(tab="intelligence", layer="briefing", schedule="1") if s.workspace_wide else
                    _href(tab="intelligence", conn=s.conn_id, schedule="1"))
            edit_words = "Edit in the Briefing ▸ Schedule"
        out.append(_row(kind, s.id, s.name, state=state, state_words=words, connection_id=s.conn_id, said=said,
                        next_run=nxt, last_run_at=str(s.last_sent_at or ""), last_status=status,
                        last_error=str(s.last_error or ""), goes_to=goes, edit=edit, edit_words=edit_words))
        if s.workspace_wide:
            out[-1].update(workspace_wide=True, kind_words="Workspace Briefing schedule")
    return out


def _triggers() -> tuple[list[dict], dict]:
    """Every Delivery trigger with what uses it and its last send; and their names by id."""
    from pramanyx.notifications.store import list_logs, list_triggers
    rows = list_triggers()
    names = {t.id: t.name for t in rows}
    logs = list_logs(limit=500)
    out = []
    for t in rows:
        mine = [entry for entry in logs if entry.get("trigger_id") == t.id]
        last = mine[-1] if mine else {}
        status = str(last.get("status") or "")
        failed = status in ("failed", "timeout", "error")
        state, words = (("off", "Off") if not t.enabled else ("failed", "On — its last send failed") if failed
                        else ("on", "On"))
        out.append(_row("delivery_trigger", t.id, t.name, state=state, state_words=words,
                        said="Not on a clock — it sends when a monitor, a schedule or an action that names it fires",
                        last_run_at=str(last.get("fired_at") or ""), last_status=status, last_error=str(last.get("error") or ""),
                        goes_to=f"{t.type}{f' to {t.channel}' if t.channel else ''}",
                        edit=_href(tab="operations", layer="actions", trigger=t.id),
                        edit_words="Edit in Delivery"))
    return out, names


# ── the view ────────────────────────────────────────────────────────────────────────────────────────────────────────


def everything_scheduled(scope) -> dict:
    """Every monitor, automation (the coworker's among them), Briefing schedule, app subscription and Delivery trigger
    in view, each with its state, when it runs and where it is edited; with how many of each, and what was not read."""
    allowed = set(scope.connections)
    rows: list[dict] = []
    not_read: list[str] = []
    try:
        triggers, names = _triggers()
    except Exception:
        logger.warning("schedules: the Delivery triggers could not be read", exc_info=True)
        triggers, names = [], {}
        not_read.append("delivery_trigger")
    for kind, read in (("monitor", lambda: _monitors(allowed, names)),
                       ("automation", lambda: automation_rows(allowed, getattr(scope, "workspace_id", None))),
                       ("briefing", lambda: _subscriptions(allowed, names, getattr(scope, "workspace_id", None)))):
        try:
            rows += read()
        except Exception:
            logger.warning("schedules: %s could not be read", kind, exc_info=True)
            not_read.append(kind)
            if kind == "briefing":
                not_read.append("app_subscription")
    rows += triggers
    for r in rows:
        r["connection_name"] = scope.connections.get(r["connection_id"], "") if r["connection_id"] and not r.get("workspace_wide") else ""
    order = {k: i for i, k in enumerate(KINDS)}
    rows.sort(key=lambda r: (order[r["kind"]], r["state"] not in ("failed",), r["state"] != "on", r["name"].lower()))
    counts = {k: sum(1 for r in rows if r["kind"] == k) for k in KINDS}
    return {"items": rows, "counts": counts, "kind_words": KIND_WORDS,
            "on": sum(1 for r in rows if r["state"] in ("on", "failed")),
            "failed": sum(1 for r in rows if r["state"] == "failed"), "not_read": not_read}


__all__ = ["FROM_A_CONVERSATION", "KINDS", "KIND_WORDS", "everything_scheduled"]

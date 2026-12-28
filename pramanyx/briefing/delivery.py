"""Brief delivery — build a connection's digest and push it through an Action Hub
trigger (Slack / webhook / Jira), then record the outcome on the subscription.

Reuses pramanyx.notifications.executor.fire_action so delivery retry/logging is shared
with recommendation execution and finding-sharing.
"""
from __future__ import annotations

import logging

from pramanyx.briefing import approval
from pramanyx.briefing.models import BriefSubscription

logger = logging.getLogger(__name__)

_HEADLINE_CAP = 1500   # keep delivery payloads channel-friendly


from pramanyx.util.time import now_iso_z as _now


def build_brief_payload(sub: BriefSubscription):
    """Build (summary, markdown, brief) for a subscription's connection.

    summary  — one-line headline suitable for a Slack message / webhook field
    markdown — the full rendered briefing (truncated for the delivery field)
    brief    — the AlertSummary (for callers that want structured access)
    """
    from pramanyx.monitors.alert_summary import build_alert_summary
    brief = build_alert_summary(conn_id=sub.conn_id, period=sub.period)
    return brief_summary(sub, brief), brief.to_markdown(), brief


def brief_summary(sub: BriefSubscription, brief) -> str:
    """The one-line headline, counted off the briefing as it will actually leave."""
    from pramanyx.monitors.alert_summary import period_adjective
    period_label = period_adjective(sub.period)
    bits = []
    if brief.alert_count:
        bits.append(f"{brief.alert_count} alert(s)")
    if brief.critical_count:
        bits.append(f"{brief.critical_count} critical")
    populated = [s for s in brief.sections if s.items and getattr(s, "kind", "") != "held"]
    if populated:
        bits.append(f"{len(populated)} section(s)")
    tail = " · ".join(bits) if bits else "no significant activity"
    return f"{period_label} Intelligence Brief — {tail}"


#: Causal relationships from the causal graph carry a strength, never a falsifier's verdict.
CAUSAL_HOLD = ("a causal relationship departs only on a falsifier's verdict, and the causal "
               "graph records none")


def hold_lines(brief, conn_id: str) -> tuple:
    """HB-2 — cut the lines of a briefing that fail a departure law on their own, and say so
    in the briefing. Returns ``(brief without them, the reasons)``.

    Judged by what each section's lines claim: monitor alerts are dated records a person
    declared; findings, recommendations and declared impacts answer to trust, definition and claim type; the
    causal graph's relationships cannot depart at all; a review count is a count. The
    briefing ends by naming how many lines it did not send."""
    from pramanyx.govern.departure import line_holds
    from pramanyx.monitors.alert_summary import AlertSummarySection

    kept_sections = []
    reasons: list[str] = []
    cut = 0
    for section in brief.sections:
        kind = getattr(section, "kind", "")
        if kind == "causal_links":
            for line in section.items:
                cut += 1
                reasons.append(f"“{line[:80]}”: {CAUSAL_HOLD}")
            continue
        # Arc ED-5 — a declared impact's line is its counts, worded by its mechanism: judged as a finding is
        if kind in ("monitor_alerts", "findings", "recommendations", "impacts"):
            kept = []
            for line in section.items:
                why = line_holds(line, conn_id=conn_id, declared=kind == "monitor_alerts")
                if why:
                    cut += 1
                    reasons.append(f"“{line[:80]}”: {why[0]}")
                else:
                    kept.append(line)
            if len(kept) != len(section.items):
                section = section.model_copy(update={"items": kept})
        kept_sections.append(section)
    if not cut:
        return brief, reasons
    kept_sections.append(AlertSummarySection(
        title="Held at departure", kind="held",
        items=[f"{cut} line{'s' if cut != 1 else ''} of this briefing did not leave the "
               f"platform — the departures screen records why"]))
    return brief.model_copy(update={"sections": kept_sections}), reasons


# ── idea 3: a subscription that sends the Briefing written for its period ───────────────────

_SHEET_TITLES = {"measured": "Headline metrics", "unmeasured": "Not measured",
                 "alerts": "Alerts in this {period}", "records": "Recorded in this {period}",
                 "narrative": "The briefing",
                 # Arc BR-4/5 — a range recipe's own sections
                 "moves": "What moved", "early": "Newer days — early read", "not_read": "Not read as a move"}


def render_period_markdown(block: dict, sections: list, cut: int) -> str:
    """A period briefing as it leaves: what it covers and against what, why it ends where it
    does, then each surviving section. Same shape as the alert summary's markdown."""
    from pramanyx.settling.answer import answer_of_block

    period = block.get("period", "period")
    withheld = block.get("compare_withheld")
    clock = block.get("clock") or "UTC"
    lines = [f"# {block.get('label', '')} Briefing — {block.get('covers', '')}",
             (f"*Not compared: {withheld}. All dates {clock}.*" if withheld
              else f"*Compared with {block.get('compared_with', '')}. All dates {clock}.*")]
    lag = int(block.get("lag_days") or 1)
    # 2026-11-17 — one definition of a period (`kernel/clock.py`): it is the one asked; a source still revising its
    # days makes the newest provisional, and data that ended before it holds nothing for it.
    if answer_of_block(block).live:
        # a sheet (Arc SH, SH-6): ended or not, none of its figures is final
        lines.append(f"*{answer_of_block(block).says()}*")
    elif block.get("no_data"):
        lines.append(f"*The data ended on {block.get('data_through')}, before this {period}: there is no data for it.*")
    elif block.get("data_ended") and block.get("still_moving"):
        lines.append(f"*No data has arrived since {block.get('data_through')}, and its tables had not settled when it "
                     "stopped: figures read from them may still move.*")
    elif block.get("data_ended"):
        lines.append(f"*The data ended on {block.get('data_through')}: every figure here is final.*")
    elif answer_of_block(block).never_settled:
        lines.append(f"*{answer_of_block(block).says()} Its newest figures are provisional.*")
    elif lag > 1:
        lines.append(f"*Its newest {lag} days are still being revised as late rows arrive"
                     + (", a lag the platform measured" if block.get("lag_source") == "learned" else "")
                     + ": their figures are provisional.*")
    lines.append("")
    for kind, items in sections:
        lines.append(f"## {_SHEET_TITLES.get(kind, kind).format(period=period)}")
        if kind == "narrative":
            lines.extend(p + "\n" for p in items)
        else:
            lines.extend(f"- {item}" for item in items)
            lines.append("")
    if not sections:
        lines.append(f"*Nothing was measured or recorded for this {period}.*")
    if cut:
        lines.append(f"*{cut} line{'s' if cut != 1 else ''} of this briefing did not leave the "
                     "platform — the departures screen records why.*")
    return "\n".join(lines).rstrip() + "\n"


def build_period_departure(sub: BriefSubscription, *, runner=None, preview=False) -> dict:
    """The Briefing for *sub*, judged line by line before it leaves (Arc BR-5): the subscription's
    period is read as its preset and sent as the RANGE Briefing its recipe writes (the Day: what is
    new since yesterday), for the subscription's scope — the same snapshot the Briefing tab shows.
    Every figure, segment move and narrative paragraph is judged against the queries RE-RUN at the
    send (law 1); alerts as a monitor's declared readings. Returns ``{"brief", "summary",
    "markdown", "held_lines"}``."""
    from pramanyx.briefing import ranges
    from pramanyx.knowledge import period_brief

    domain_data, profile = period_brief.scope_inputs(sub.conn_id, sub.schema_name or None)
    spec, why = ranges.resolve_for(sub.conn_id, ranges.PERIOD_PRESET.get(sub.period, "yesterday"),
                                   workspace_id=sub.workspace_id or None, schema=sub.schema_name or None)
    if spec is None:
        raise ValueError(f"the range cannot be read: {why}")
    scope_key = f"{sub.conn_id}:{sub.schema_name}" if sub.schema_name else sub.conn_id
    # Arc BG-4 — a dataset with a Briefing guide sends the edition written for the subscription's
    # reader ("group:<id>"; none = the organisation), judged line by line exactly as before.
    from pramanyx.briefing import guide as G
    from pramanyx.briefing.compose import write as W
    guide, _rev = G.current(sub.conn_id, sub.schema_name or None)
    if guide is not None:
        reader = sub.reader.split(":", 1)[1] if (sub.reader or "").startswith("group:") else ""
        from pramanyx.orgsettings.allows import allows
        # a scheduled send is model work nobody asked for: it starts a deep analysis only where the organisation allows
        brief = W.compose(sub.conn_id, spec, scope_key=scope_key, schema=sub.schema_name or None,
                          reader_id=reader, runner=runner, persist=not preview,
                          may_start_analysis=not preview and allows("scheduled_model_work"))
        sections = W.sheet_lines(brief)
        measurement = W.departure_measurement(sub.conn_id, brief, runner=runner)
    else:
        brief = ranges.build_range_briefing(sub.conn_id, spec, scope_key=scope_key, domain_data=domain_data,
                                            profile=profile, workspace_id=sub.workspace_id or None,
                                            runner=runner, persist=not preview)
        sections = ranges.sheet_lines(brief)
        measurement = ranges.fresh_measurement(sub.conn_id, brief, runner=runner)
    return _checked_departure(sub, brief, sections, measurement)


def _checked_departure(sub, brief, sections, measurement):
    from pramanyx.govern.departure import line_holds
    block = brief.get("period") or {}
    kept: list = []
    held: list[str] = []
    for kind, lines in sections:
        passing = []
        for line in lines:
            why_held = line_holds(line, conn_id=sub.conn_id, declared=kind == "alerts",
                                  measurement=(measurement if kind in ("measured", "moves", "early", "narrative")
                                               else None))
            if why_held:
                held.append(f"“{line[:80]}”: {why_held[0]}")
            else:
                passing.append(line)
        if passing:
            kept.append((kind, passing))
    measured = next((len(items) for kind, items in kept if kind == "measured"), 0)
    tail = " · ".join(bit for bit in (
        f"{measured} headline metric{'s' if measured != 1 else ''} measured" if measured else "",
        f"{len(held)} held at departure" if held else "") if bit) or "nothing measured"
    return {"brief": brief, "held_lines": held,
            "summary": f"{block.get('label', '')} Briefing — {block.get('covers', '')} — {tail}",
            "markdown": render_period_markdown(block, kept, len(held))}


def _workspace_departure(sub, *, preview=False):
    from pramanyx.briefing import ranges, workspace
    from pramanyx.briefing.compose import write
    from pramanyx.govern.departure import gate_departure
    from pramanyx.org.context import current_org_id

    reader = sub.reader.removeprefix("group:") if sub.reader.startswith("group:") else ""
    parts = workspace.generate(sub.workspace_id, ranges.PERIOD_PRESET[sub.period], reader,
                               scheduled=True, persist=not preview)
    summary = f"Workspace Briefing · {parts[0][2]['period']['covers']} · {len(parts)} sources"
    result = {"summary": summary, "brief": parts[0][2], "markdown": "", "held_lines": []}
    if not (sub.trigger_id or sub.bot_id):
        return result
    # Every source passes its own line and destination checks before a single combined send.
    sections = []
    result["parts"] = parts
    for source, _, entry in parts:
        row = sub.model_copy(update={"conn_id": source.connection, "schema_name": source.schema or ""})
        built = _checked_departure(row, entry, write.sheet_lines(entry),
                                   write.departure_measurement(source.connection, entry))
        text = f"## {source.label}\n{built['markdown']}"
        if not preview:
            verdict = gate_departure(kind="briefing", org_id=current_org_id(), conn_id=source.connection,
                                     text=text, target=sub.trigger_id or sub.bot_id, actor=f"briefing:{sub.id}",
                                     source_kind="briefing", source_id=sub.id, source_name=sub.name,
                                     dated_records=True, declared_definition="Rechecked workspace Briefing evidence",
                                     held_lines=built["held_lines"])
            if verdict.held:
                raise ValueError(f"Workspace delivery held — {verdict.reason_sentence()}")
        sections.append(text)
        result["held_lines"].extend(built["held_lines"])
    result["markdown"] = "\n\n".join(sections)
    return result


def _turned_off(sub: BriefSubscription) -> str:
    if sub.workspace_wide:
        return ""
    """Why *sub*'s scope has no Briefing to send — its schema, or every schema of the connection, turned off — or ""."""
    from pramanyx.ontology.visibility import briefing_off
    from pramanyx.routers._shared import schemas_of_connection
    off = briefing_off(sub.conn_id, sub.schema_name or None, schemas=lambda: schemas_of_connection(sub.conn_id))
    return off["said"] if off else ""


def preview_subscription(sub: BriefSubscription) -> dict:
    """Arc BR-5 — what a send WOULD post, built and judged line by line exactly as a send is, and
    not sent. The whole-message gate records a departure, so it runs at the real send only."""
    if sub.content == "dashboard":
        from pramanyx.dashboards.subscribe import build_departure
        try:
            built = build_departure(sub, preview=True)
        except Exception as exc:  # noqa: BLE001 — a preview that fails says why
            return {"status": "failed", "error": str(exc), "sent": False}
        return {"status": "preview", "sent": False, "summary": built["summary"], "markdown": built["markdown"],
                "held_lines": built["held_lines"], "note": "not sent: built and judged line by line; the whole-message gate runs at the send"}
    off = _turned_off(sub)
    if off:
        return {"status": "failed", "error": off, "sent": False}
    try:
        builder = _workspace_departure if sub.workspace_wide else build_period_departure
        built = builder(sub, preview=True)
    except Exception as exc:  # noqa: BLE001 — a preview that fails says why
        return {"status": "failed", "error": str(exc), "sent": False}
    return {"status": "preview", "sent": False, "summary": built["summary"],
            "markdown": built["markdown"], "held_lines": built["held_lines"],
            "note": "not sent: built and judged line by line; the whole-message gate runs at the send"}


def _bot_outcome(ok: bool, info: dict) -> tuple:
    """A Slack post's answer as (status, http, error). An uncertain post is not a failure: saying
    "failed" would license a retry of a message that may already have arrived."""
    if ok:
        return "ok", 200, None
    if info.get("uncertain"):
        from pramanyx.notifications.sent_once import stopped
        return "uncertain", None, (info["error"] if stopped(info.get("error"))
                                   else "post timed out — it may have arrived, so it is not retried")
    from pramanyx.slackbots.post import refusal_said
    return "failed", None, f"Slack refused the post: {refusal_said(info.get('error', 'unknown'))}"


def _supersede(sub: BriefSubscription) -> str:
    """Arc BR-5 — pause (never delete) the automation this subscription replaces, once it has
    delivered SUPERSEDE_AFTER mornings (§6 item 34(e)). Returns the automation id, or "" when
    there is nothing to pause. A pause has an end; this one is far off, and says why."""
    from pramanyx.automations.store import get_automation, pause_automation
    from pramanyx.briefing.models import SUPERSEDE_AFTER

    if not sub.supersedes or int(sub.delivered or 0) < SUPERSEDE_AFTER:
        return ""
    replaced = get_automation(sub.supersedes)
    if replaced is None or str(getattr(replaced, "paused_until", "") or "") >= _SUPERSEDED_UNTIL:
        return ""
    pause_automation(replaced.id, _SUPERSEDED_UNTIL)
    try:
        from pramanyx.kernel.ledger import Ledger
        Ledger.default().emit("brief.superseded_automation",
                              {"subscription_id": sub.id, "subscription": sub.name,
                               "automation_id": replaced.id, "automation": replaced.name,
                               "delivered": sub.delivered},
                              conn_id=sub.conn_id)
    except Exception:
        logger.debug("brief.superseded_automation emit failed", exc_info=True)
    return replaced.id


#: How far a superseded automation is paused: indefinitely, but as a PAUSE — its run history
#: keeps saying why nothing fires, and a person can lift it.
_SUPERSEDED_UNTIL = "9999-12-31T00:00:00Z"


def _delivery_actor(sub: BriefSubscription) -> str | None:
    """The mechanism named at departure. It is not a person or an approval."""
    return f"briefing:{sub.id}" if sub.id else None


def deliver_subscription(sub: BriefSubscription, *, persist: bool = True, delivery_key: str = "") -> dict:
    """Build + send the brief for *sub*. Records last_sent_at/status when persist.

    ``delivery_key`` (Track C3): the automation run's key for this send, so a retry of it sends
    once. "" from the test endpoint, where a person pressed Send now.

    Returns {status, http_status, error, summary, markdown}. Never raises — a
    delivery failure is captured in the returned dict and on the subscription.
    """
    import datetime as _dt
    from pramanyx.notifications.store    import get_trigger
    from pramanyx.notifications.models   import ActionPayload
    from pramanyx.notifications import delivery_access
    from pramanyx.notifications.executor import fire_action
    from pramanyx.briefing.store     import save_subscription

    result = {"status": "failed", "http_status": None, "error": None,
              "summary": None, "markdown": None}

    trigger = None if sub.bot_id else get_trigger(sub.trigger_id)
    if sub.content == "dashboard":
        _deliver_dashboard(sub, trigger, result, delivery_key=delivery_key, stored=persist)
        if result.get("duplicate"):
            return result
    elif sub.bot_id and sub.content != "briefing":
        result["error"] = "a Slack-bot subscription sends the Briefing (content 'briefing')"
    elif trigger is None and not sub.bot_id and (not sub.workspace_wide or sub.trigger_id):
        result["error"] = "Delivery trigger not found"
    elif sub.content == "briefing":
        try:
            with approval.scheduled(sub, stored=persist, trigger=trigger):
                _deliver_edition_once(sub, trigger, result, delivery_key=delivery_key)
            if result.get("duplicate"):
                return result
        except approval.Held as exc:
            result.update(status="held", error=str(exc), summary=None, markdown=None, sent=False)
            if result.get("departure_id"):
                from pramanyx.govern import departure_store
                departure_store.hold_before_transport(result["departure_id"], str(exc))
    else:
        try:
            from pramanyx.govern.departure import gate_departure
            from pramanyx.org.context import current_org_id

            from pramanyx.briefing.delivery_access import require_workspace

            reviewed = None

            def current_summary():
                nonlocal reviewed
                require_workspace(sub)
                if not persist and not delivery_key:
                    return True
                from pramanyx.briefing.store import review_row
                row = review_row(sub.id)
                if not row:
                    return False
                live = BriefSubscription(**row)
                bookkeeping = {"last_sent_at", "last_status", "last_error", "last_delivery", "delivered", "updated_at"}
                if not live.enabled or live.model_dump(exclude=bookkeeping) != sub.model_dump(exclude=bookkeeping):
                    return False
                reviewed = live
                return True

            authorize = delivery_access.before_attempt(conn_id=sub.conn_id, eligible=current_summary, trigger=trigger)
            require_workspace(sub)
            _summary, _md, brief = build_brief_payload(sub)
            # HB-2 — the departure gate, line by line and then whole. A briefing is many
            # claims; the lines that fail a law on their own are cut (causal relationships
            # with no falsifier's verdict, a KPI with no approved definition, a forecast),
            # the rest depart, and the record says what was cut and why.
            brief, held_lines = hold_lines(brief, sub.conn_id)
            summary, md = brief_summary(sub, brief), brief.to_markdown()
            result["summary"] = summary
            result["markdown"] = md
            verdict = gate_departure(
                kind="briefing", org_id=current_org_id(), conn_id=sub.conn_id, text=md,
                target=sub.trigger_id, actor=f"briefing:{sub.id}", source_kind="briefing",
                source_id=sub.id, source_name=sub.name, dated_records=True,
                declared_definition="dated monitor alerts and explorer findings",
                held_lines=held_lines)
            result["departure_id"] = verdict.record_id
            if verdict.held:
                result["status"] = "held"
                result["error"] = f"held at departure — {verdict.reason_sentence()}"
            else:
                payload = ActionPayload(
                    investigation_id=f"brief:{sub.id}", rec_index=0,
                    recommendation=summary,
                    metric_name=sub.conn_id,
                    headline=md[:_HEADLINE_CAP],
                    trigger_id=sub.trigger_id,
                    triggered_at=_dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                    delivery_key=delivery_key,
                    context={"receipt": verdict.receipt, "receipt_line": verdict.receipt_line()},
                )
                log = fire_action(trigger, payload, before_send=authorize)
                if delivery_key and _prior_transport(result, getattr(log, "not_sent_again", "") or
                                                     (log.error if log.status == "timeout" else "")):
                    result["status"] = log.status
                    return result
                result["status"] = log.status
                result["http_status"] = log.http_status
                result["error"] = log.error
                # The schedule can disappear during the POST. Use the last checked
                # row, before the bookkeeping read below, and never a replay.
                if log.status == "ok" and reviewed and reviewed.content == "alert_summary":
                    from pramanyx.govern.departure_store import retain_alert_summary_creator
                    retain_alert_summary_creator(
                        departure_id=verdict.record_id, action_log_id=getattr(log, "id", ""),
                        subscription_id=reviewed.id, conn_id=reviewed.conn_id, trigger_id=reviewed.trigger_id,
                        workspace=reviewed.workspace_id, scheduled_by=reviewed.scheduled_by)
        except delivery_access.Held as exc:
            result.update(status="held", error=str(exc), summary=None, markdown=None, sent=False)
            delivery_access.record_hold(result.get("departure_id"), exc)
        except Exception as exc:  # digest build / delivery crash — non-fatal
            logger.error("Brief delivery for sub %s crashed: %s", sub.id, exc)
            result["error"] = str(exc)

    if persist:
        previous = None
        if sub.content in ("briefing", "alert_summary", "dashboard"):
            from fastapi import HTTPException
            from pramanyx.briefing.store import review_row
            try:
                previous = review_row(sub.id)
            except HTTPException:
                return result
            if previous is None or previous.get("content", "alert_summary") != sub.content:
                return result
            submitted = sub
            sub = BriefSubscription(**previous)
        elif sub.workspace_wide and sub.id:
            # A pause or edit during a long model run must survive completion.
            from pramanyx.briefing.store import get_subscription
            saved = get_subscription(sub.id)
            if saved is None:
                return result
            sub = saved
        if sub.content == "dashboard":
            sub.last_delivery = result.get("access")
        sub.last_sent_at = _now()
        sub.last_status = result["status"]
        sub.last_error = result["error"]
        if result["status"] == "ok":
            sub.delivered = int(sub.delivered or 0) + 1
            result["superseded"] = _supersede(sub)
        try:
            if previous is not None:
                from pramanyx.briefing.store import replace_reviewed
                replace_reviewed(previous, sub)
                submitted.delivered = sub.delivered
            else:
                save_subscription(sub)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "persisting last_sent/last_status is best-effort; the delivery already happened and is retried next cycle",
                     counter="briefs.delivery.persist", conn_id=sub.conn_id)

    # T3 kernel-leverage: a delivered brief lands on the event spine so the
    # scheduled-subsystem activity is observable (status incl. failures) instead
    # of living only in the subscription's last_status.
    try:
        from pramanyx.kernel.ledger import Ledger
        Ledger.default().emit(
            "brief.delivered",
            {"subscription_id": sub.id, "name": sub.name, "period": sub.period,
             "status": result["status"], "error": result["error"],
             # The general journal can be read outside the schedule's workspace.
             **({"delivery_actor": _delivery_actor(sub)} if sub.content != "dashboard" else {}),
             **({"departure_id": result["departure_id"]} if result.get("departure_id") else {})},
            conn_id=sub.conn_id,
        )
    except Exception:
        logger.debug("brief.delivered emit failed", exc_info=True)

    return result


def _book_delivery(sub: BriefSubscription, built: dict, verdict, result: dict, *, to: str, to_kind: str) -> None:
    """A Briefing that left is signed and dated as a delivery: which version, to whom, when, under
    which receipt (`pramanyx.briefing.deliveries`). A send that did not leave books nothing."""
    if result.get("status") != "ok":
        return
    from pramanyx.briefing.deliveries import record_delivery
    actors = {"scheduled_by": getattr(sub, "scheduled_by", "") or None, "delivery_actor": _delivery_actor(sub)}
    if built.get("parts"):
        for source, _, entry in built["parts"]:
            recorded = record_delivery(
                conn_id=source.connection, scope_key=entry["scope"][2], briefing=entry, to=to, to_kind=to_kind,
                **actors,
                subscription_id=sub.id, subscription_name=sub.name, departure_id=verdict.record_id,
                receipt_line=verdict.receipt_line(), held_lines=len(built["held_lines"]))
            result.setdefault("delivery_id", recorded)
        return
    scope_key = f"{sub.conn_id}:{sub.schema_name}" if sub.schema_name else sub.conn_id
    result["delivery_id"] = record_delivery(
        conn_id=sub.conn_id, scope_key=scope_key, briefing=built.get("brief") or {}, to=to, to_kind=to_kind,
        **actors,
        subscription_id=sub.id, subscription_name=sub.name, departure_id=verdict.record_id,
        receipt_line=verdict.receipt_line(), held_lines=len(built.get("held_lines") or []))


def _paused_on_ended_data(sub: BriefSubscription) -> str:
    """Why a scheduled Briefing is not sent, when its data has ENDED before the period it would send — "" when it
    should go. Its period is counted from today (`kernel/clock.py`), so it holds no rows; the first such Briefing goes
    and says so, and the later ones pause: "no data" every morning is noise. The send resumes by itself when new rows
    move the edge. Read before building: a paused send spends no model call."""
    from datetime import timedelta

    from pramanyx.briefing import ranges
    from pramanyx.briefing.deliveries import last_sent
    try:
        spec, _why = ranges.resolve_for(sub.conn_id, ranges.PERIOD_PRESET.get(sub.period, "yesterday"),
                                        workspace_id=sub.workspace_id or None, schema=sub.schema_name or None)
    except Exception as exc:  # noqa: BLE001 — not known: the send goes, as it did before the pause existed
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "whether the data has ended could not be read; the Briefing is sent",
                 counter="briefs.delivery.pause", conn_id=sub.conn_id)
        return ""
    if spec is None or not spec.no_data:
        return ""
    # A Briefing sent once the data read as ended already said so — the one before this rule, of the data's last
    # period, and the one after it, of a period with no rows.
    read_as_ended = spec.data_through + timedelta(days=ranges.STOPPED_DAYS + 1)
    sent = last_sent(sub.conn_id, sub.id)
    if not sent or sent[:10] < read_as_ended.isoformat():
        return ""
    return (f"paused: the data ended on {ranges._d(spec.data_through)}, so there is no data for "
            f"{ranges.phrases(spec)['covers']}; the Briefing sent on {sent[:10]} said the data had ended, and sending "
            "resumes when new rows arrive")


def _deliver_dashboard(sub: BriefSubscription, trigger, result: dict, *, delivery_key: str = "",
                       stored: bool = False) -> None:
    from pramanyx.automations.email import DeliveryUncertain
    from pramanyx.dashboards.delivery_access import Held
    from pramanyx.govern import departure_store
    from pramanyx.notifications import sent_once
    from pramanyx.org.context import current_org_id

    # Reserve the entire report, including its file, before making a new receipt.
    scope = f"dashboard:{current_org_id()}:{sub.id}"
    try:
        prior = sent_once.claim(scope, delivery_key, required=True)
    except RuntimeError as exc:
        result.update(status="held", error=str(exc))
        return
    if prior is not None:
        result.update(duplicate=True, status="ok" if prior["state"] == sent_once.DELIVERED else "timeout",
                      departure_id=(prior.get("result") or {}).get("departure_id", ""),
                      error=sent_once.why_not_sent(prior))
        return

    outcome = sent_once.UNCERTAIN
    try:
        _send_dashboard(sub, trigger, result, delivery_key=delivery_key, stored=stored)
        if result["status"] == "ok":
            outcome = sent_once.DELIVERED
        elif result["status"] != "timeout" and not result.get("partial"):
            outcome = sent_once.NOT_DELIVERED
    except Held as exc:
        result.update(status="held", error=str(exc), summary=None, markdown=None)
        outcome = sent_once.NOT_DELIVERED
        if result.get("access"):
            result["access"].pop("send", None)
            result["access"].update(checked_at=_now(), decision=str(exc))
        if result.get("departure_id"):
            departure_store.hold_before_transport(result["departure_id"], str(exc))
    except DeliveryUncertain:
        result.update(status="timeout", error=sent_once.MAY_HAVE_ARRIVED)
    finally:
        record_id = result.get("departure_id") or ""
        sent_once.settle(scope, delivery_key, outcome, result={"departure_id": record_id})
        if record_id:
            departure_store.record_delivery(record_id, outcome)
            # A cancellation during transport can already have removed the subscription.
            if stored and result.get("access"):
                departure_store.retain_dashboard_authorization(
                    subscription_id=sub.id, conn_id=sub.conn_id, dashboard_id=sub.dashboard, access=result["access"])


def _send_dashboard(sub: BriefSubscription, trigger, result: dict, *, delivery_key: str, stored: bool) -> None:
    """Send a published dashboard (the dashboards study's R21) through the same departure gate as the Briefing: as a file by
    email or to a Slack channel, or as its words through a trigger, which carries no file. Fills *result* in place."""
    import datetime as _dt
    from pramanyx.dashboards.subscribe import build_departure
    from pramanyx.govern.departure import gate_departure
    from pramanyx.notifications.executor import fire_action
    from pramanyx.notifications.models import ActionPayload
    from pramanyx.org.context import current_org_id
    from pramanyx.dashboards.delivery_access import Held, recheck
    from pramanyx.automations.email import DeliveryUncertain
    from pramanyx.notifications import delivery_access
    from copy import deepcopy

    try:
        bot = None
        if sub.bot_id and not sub.email_to:
            from pramanyx.slackbots.store import get_bot_decrypted
            bot = deepcopy(get_bot_decrypted(sub.bot_id))
        trigger = deepcopy(trigger)
        built = build_departure(sub)
        before = built["access"]
        result["access"] = {"calculation": before.record(), "calculated_at": _now()}
        if not before.signed:
            result["summary"], result["markdown"] = built["summary"], built["markdown"]
        target = f"email:{sub.email_to}" if sub.email_to else sub.channel or sub.trigger_id
        verdict = gate_departure(
            kind="briefing", org_id=current_org_id(), conn_id=sub.conn_id, text=built["markdown"], target=target,
            actor=f"briefing:{sub.id}", source_kind="dashboard", source_id=sub.dashboard, source_name=sub.name,
            measurement=built["measurement"], declared_definition="each card's own statement, read for the period it says",
            held_lines=built["held_lines"])
        result["departure_id"] = verdict.record_id
        access = result["access"]
        access["departure_id"] = verdict.record_id
        if not verdict.record_id:
            raise Held("A delivery receipt could not be recorded. Nothing was sent.")
        if verdict.held:
            result["status"] = "held"
            result["error"] = ("The departure checks held this file." if before.signed else
                               f"held at departure — {verdict.reason_sentence()}")
            return

        def authorize():
            after = recheck(sub, before, scheduled=stored or bool(delivery_key))
            try:
                if sub.bot_id and not sub.email_to:
                    if not bot or not bot.enabled:
                        raise Held("The Slack bot is unavailable.")
                    delivery_access.check_bot(sub.bot_id, bot)
                elif trigger is not None and not sub.email_to:
                    delivery_access.check_trigger(trigger)
            except delivery_access.Held as exc:
                raise Held(str(exc)) from exc
            except Held:
                raise
            except Exception as exc:
                raise Held("Cannot verify the dashboard destination.") from exc
            access.update(send=after.record(), checked_at=_now(), decision="Current access and published version verified.")

        authorize()
        receipt = verdict.receipt_line()
        text = f"{built['markdown']}\n\n{receipt}" if receipt else built["markdown"]
        data, filename, media = built["file"]
        if sub.email_to:
            from pramanyx.automations.email import send_email
            ok, said = send_email(sub.email_to, built["summary"][:200], text,
                                  attachment=(data, filename, media), before_send=authorize)
            if not ok:
                access["decision"] = "Email delivery failed."
            result["status"], result["error"] = "ok" if ok else "failed", None if ok else said
            return
        if sub.bot_id:
            from pramanyx.slackbots.post import post_as_bot, upload_file
            ok, info = post_as_bot(bot.bot_token, sub.channel, text, delivery_key=delivery_key,
                                   departure_id=verdict.record_id, before_send=authorize)
            result["status"], result["http_status"], result["error"] = _bot_outcome(ok, info)
            if info.get("uncertain") or info.get("not_sent_again"):
                result.update(status="timeout", error="The Slack post may already have arrived. Check before retrying.")
                return
            if ok:
                result["partial"] = True
                try:
                    authorize()
                    sent, told = upload_file(bot.bot_token, str(info.get("channel") or sub.channel), data=data,
                                             filename=filename, title=built["summary"], thread_ts=info.get("ts"),
                                             before_send=authorize)
                except Held:
                    # checked_at remains the last successful authorization of an actual hop.
                    access.update(decision="The message arrived. Access changed during file delivery.")
                    result.update(status="timeout", error=access["decision"], summary=None, markdown=None)
                    return
                if not sent:
                    result["status"], result["error"] = "timeout", f"the words were posted and the file was not: {told.get('error')}"
                else:
                    result.pop("partial", None)
            return
        if trigger is None:
            result["error"] = "Delivery trigger not found"
            return
        log = fire_action(trigger, ActionPayload(
            investigation_id=f"brief:{sub.id}", rec_index=0, recommendation=built["summary"], metric_name=sub.conn_id,
            headline=built["markdown"][:_HEADLINE_CAP], trigger_id=sub.trigger_id,
            triggered_at=_dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z"), delivery_key=delivery_key,
            context={"receipt": verdict.receipt, "receipt_line": receipt}), before_send=authorize)
        result["status"], result["http_status"], result["error"] = log.status, log.http_status, log.error
    except (Held, DeliveryUncertain):
        raise
    except ValueError as exc:
        result["error"] = f"not sent — {exc}"
    except Exception as exc:  # the build or the send crashed: said on the subscription, as the Briefing's is
        logger.error("Dashboard delivery for sub %s crashed: %s", sub.id, exc)
        result["error"] = str(exc)


def _deliver_edition_once(sub, trigger, result, *, delivery_key: str) -> None:
    """Reserve the scheduled occurrence across restarts, including its receipts and counter.

    The transport's separate claim survives older workers and is scoped to a destination.
    A newly approved destination must not receive a second copy of an occurrence.
    """
    from pramanyx.notifications import sent_once
    from pramanyx.org.context import current_org_id

    if not delivery_key or not (sub.trigger_id or sub.bot_id):
        return _deliver_period(sub, trigger, result, delivery_key=delivery_key)
    scope = f"briefing:{current_org_id()}:{sub.id}"
    try:
        prior = sent_once.claim(scope, delivery_key, required=True)
    except RuntimeError as exc:
        raise approval.Held(str(exc)) from exc
    if prior is not None:
        ids = prior.get("result") or {}
        result.update(duplicate=True, sent=False, error=sent_once.why_not_sent(prior),
                      status="ok" if prior["state"] == sent_once.DELIVERED else "timeout",
                      **{k: ids[k] for k in ("departure_id", "delivery_id") if ids.get(k)})
        return

    outcome = sent_once.UNCERTAIN
    try:
        _deliver_period(sub, trigger, result, delivery_key=delivery_key)
        if result["status"] == "ok":
            outcome = sent_once.DELIVERED
        elif result["status"] not in ("timeout", "uncertain"):
            outcome = sent_once.NOT_DELIVERED
    except approval.Held:
        outcome = sent_once.NOT_DELIVERED
        raise
    finally:
        ids = {k: result[k] for k in ("departure_id", "delivery_id") if result.get(k)}
        sent_once.settle(scope, delivery_key, outcome, result=ids)


def _authorize_edition(sub, *, trigger=None, bot=None) -> None:
    """The job may have lost its grant since the message was judged."""
    from pramanyx.govern.departure import job_authority_holds_delivery
    from pramanyx.org.context import current_org_id

    approval.recheck(transport=sub, trigger=trigger, bot=bot)
    try:
        if job_authority_holds_delivery(current_org_id()):
            raise approval.Held("The job no longer has permission to send this Briefing.")
        # Enabled is an operating switch, independent of the approved address.
        if bot is not None:
            from pramanyx.slackbots.store import get_bot
            live = get_bot(sub.bot_id)
        else:
            from pramanyx.notifications.store import get_trigger
            live = get_trigger(sub.trigger_id)
        if not live or not live.enabled:
            raise approval.Held("The Briefing destination is unavailable or disabled.")
    except approval.Held:
        raise
    except Exception as exc:
        raise approval.Held("Cannot verify permission to send this Briefing.") from exc


def _prior_transport(result, reason) -> bool:
    """A transport receipt from before occurrence tracking is not a new delivery."""
    from pramanyx.govern import departure_store
    from pramanyx.notifications import sent_once

    if not sent_once.stopped(reason):
        return False
    departure_store.record_delivery(result.get("departure_id", ""), sent_once.NOT_DELIVERED)
    result.pop("departure_id", None)
    result.update(duplicate=True, sent=False, summary=None, markdown=None, error=reason)
    return True


def _deliver_period(sub: BriefSubscription, trigger, result: dict, *, delivery_key: str = "") -> None:
    """Send the Briefing written for *sub*'s period through the same departure gate and
    trigger as the alert summary. A period that does not exist is refused — and said: a
    subscription saved as "briefing" never silently degrades into the alert summary. Fills
    *result* in place."""
    import datetime as _dt
    from pramanyx.govern.departure import gate_departure
    from pramanyx.knowledge import period_brief
    from pramanyx.notifications.executor import fire_action
    from pramanyx.notifications.models import ActionPayload
    from pramanyx.org.context import current_org_id

    why = period_brief.refusal(sub.period)
    if why:
        result["error"] = f"not sent — {why}"
        return
    try:
        off = _turned_off(sub)
        if off:
            result["error"] = f"not sent — {off}"
            return
        paused = "" if sub.workspace_wide else _paused_on_ended_data(sub)
        if paused:
            result["status"], result["error"] = "paused", f"not sent — {paused}"
            return
        built = _workspace_departure(sub) if sub.workspace_wide else build_period_departure(sub)
        approval.recheck()
        result["summary"], result["markdown"] = built["summary"], built["markdown"]
        if sub.workspace_wide and not (sub.trigger_id or sub.bot_id):
            result.update(status="ok", sent=False)
            return
        verdict = gate_departure(
            kind="briefing", org_id=current_org_id(), conn_id=sub.conn_id,
            text=built["markdown"], target=sub.trigger_id, actor=f"briefing:{sub.id}",
            source_kind="briefing", source_id=sub.id, source_name=sub.name,
            # law 1 ran per line on the measured lines and the narrative (above); the rest are
            # dated records, as in the alert summary
            dated_records=True,
            declared_definition=("each headline metric's own trend query cut to the period; "
                                 "dated monitor alerts and recorded findings"),
            held_lines=built["held_lines"])
        result["departure_id"] = verdict.record_id
        if verdict.held:
            result["status"] = "held"
            result["error"] = f"held at departure — {verdict.reason_sentence()}"
            return
        if sub.bot_id:
            # Arc BR-5 — AS the bot, the way an automation's slack_post posts, the receipt on the
            # message (HB-2 law 8); sent here, in the function that asked the gate above
            from pramanyx.slackbots.post import post_as_bot
            from pramanyx.slackbots.store import get_bot_decrypted
            bot = get_bot_decrypted(sub.bot_id)
            if bot is None or not bot.enabled:
                result["error"] = (f"unknown Slack bot: {sub.bot_id}" if bot is None
                                   else f"Slack bot '{bot.name}' is disabled")
                return
            receipt = verdict.receipt_line()
            text = built["markdown"]
            _authorize_edition(sub, bot=bot)
            ok, info = post_as_bot(bot.bot_token, sub.channel, f"{text}\n\n{receipt}" if receipt else text,
                                   delivery_key=delivery_key, departure_id=verdict.record_id,
                                   before_send=lambda: _authorize_edition(sub, bot=bot))
            result["status"], result["http_status"], result["error"] = _bot_outcome(ok, info)
            if result["status"] == "uncertain" and delivery_key:
                result["status"] = "timeout"  # The scheduler's uncertain outcome.
            if delivery_key and _prior_transport(result, info.get("not_sent_again") if ok else info.get("error")):
                return
            _book_delivery(sub, built, verdict, result, to=f"{sub.channel} as {bot.name}", to_kind="slack")
            return
        _authorize_edition(sub, trigger=trigger)
        log = fire_action(trigger, ActionPayload(
            investigation_id=f"brief:{sub.id}", rec_index=0, recommendation=built["summary"],
            metric_name=sub.conn_id, headline=built["markdown"][:_HEADLINE_CAP],
            trigger_id=sub.trigger_id,
            triggered_at=_dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            delivery_key=delivery_key,
            context={"receipt": verdict.receipt, "receipt_line": verdict.receipt_line()}),
            before_send=lambda: _authorize_edition(sub, trigger=trigger))
        result["status"], result["http_status"], result["error"] = log.status, log.http_status, log.error
        if delivery_key and _prior_transport(result, log.error if log.status == "timeout"
                                             else getattr(log, "not_sent_again", "")):
            return
        _book_delivery(sub, built, verdict, result, to=str(getattr(trigger, "name", "") or sub.trigger_id),
                       to_kind="trigger")
    except approval.Held:
        raise
    except Exception as exc:  # the period build / delivery crash — non-fatal, as the alert summary's
        logger.error("Period briefing delivery for sub %s crashed: %s", sub.id, exc)
        result["error"] = str(exc)

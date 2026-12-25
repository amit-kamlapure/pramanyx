"""Brief delivery — build a connection's digest and push it through an Action Hub
trigger (Slack / webhook / Jira), then record the outcome on the subscription.

Reuses pramanyx.notifications.executor.fire_action so delivery retry/logging is shared
with recommendation execution and finding-sharing.
"""
from __future__ import annotations

import logging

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


def build_period_departure(sub: BriefSubscription, *, runner=None) -> dict:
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
                          reader_id=reader, runner=runner, may_start_analysis=allows("scheduled_model_work"))
        sections = W.sheet_lines(brief)
        measurement = W.departure_measurement(sub.conn_id, brief, runner=runner)
    else:
        brief = ranges.build_range_briefing(sub.conn_id, spec, scope_key=scope_key, domain_data=domain_data,
                                            profile=profile, workspace_id=sub.workspace_id or None,
                                            runner=runner)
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
    parts = workspace.generate(sub.workspace_id, ranges.PERIOD_PRESET[sub.period], reader, scheduled=True)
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
            built = build_departure(sub)
        except Exception as exc:  # noqa: BLE001 — a preview that fails says why
            return {"status": "failed", "error": str(exc), "sent": False}
        return {"status": "preview", "sent": False, "summary": built["summary"], "markdown": built["markdown"],
                "held_lines": built["held_lines"], "note": "not sent: built and judged line by line; the whole-message gate runs at the send"}
    off = _turned_off(sub)
    if off:
        return {"status": "failed", "error": off, "sent": False}
    try:
        built = _workspace_departure(sub, preview=True) if sub.workspace_wide else build_period_departure(sub)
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
    from pramanyx.notifications.executor import fire_action
    from pramanyx.briefing.store     import save_subscription

    result = {"status": "failed", "http_status": None, "error": None,
              "summary": None, "markdown": None}

    trigger = None if sub.bot_id else get_trigger(sub.trigger_id)
    if sub.content == "dashboard":
        _deliver_dashboard(sub, trigger, result, delivery_key=delivery_key)
    elif sub.bot_id and sub.content != "briefing":
        result["error"] = "a Slack-bot subscription sends the Briefing (content 'briefing')"
    elif trigger is None and not sub.bot_id and (not sub.workspace_wide or sub.trigger_id):
        result["error"] = "Delivery trigger not found"
    elif sub.content == "briefing":
        _deliver_period(sub, trigger, result, delivery_key=delivery_key)
    else:
        try:
            from pramanyx.govern.departure import gate_departure
            from pramanyx.org.context import current_org_id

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
                log = fire_action(trigger, payload)
                result["status"] = log.status
                result["http_status"] = log.http_status
                result["error"] = log.error
        except Exception as exc:  # digest build / delivery crash — non-fatal
            logger.error("Brief delivery for sub %s crashed: %s", sub.id, exc)
            result["error"] = str(exc)

    if persist:
        if sub.workspace_wide and sub.id:
            # A pause or edit during a long model run must survive completion.
            from pramanyx.briefing.store import get_subscription
            saved = get_subscription(sub.id)
            if saved is None:
                return result
            sub = saved
        sub.last_sent_at = _now()
        sub.last_status = result["status"]
        sub.last_error = result["error"]
        if result["status"] == "ok":
            sub.delivered = int(sub.delivered or 0) + 1
            result["superseded"] = _supersede(sub)
        try:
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
             "status": result["status"], "error": result["error"]},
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
    if built.get("parts"):
        for source, _, entry in built["parts"]:
            recorded = record_delivery(
                conn_id=source.connection, scope_key=entry["scope"][2], briefing=entry, to=to, to_kind=to_kind,
                subscription_id=sub.id, subscription_name=sub.name, departure_id=verdict.record_id,
                receipt_line=verdict.receipt_line(), held_lines=len(built["held_lines"]))
            result.setdefault("delivery_id", recorded)
        return
    scope_key = f"{sub.conn_id}:{sub.schema_name}" if sub.schema_name else sub.conn_id
    result["delivery_id"] = record_delivery(
        conn_id=sub.conn_id, scope_key=scope_key, briefing=built.get("brief") or {}, to=to, to_kind=to_kind,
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


def _deliver_dashboard(sub: BriefSubscription, trigger, result: dict, *, delivery_key: str = "") -> None:
    """Send a published dashboard (the dashboards study's R21) through the same departure gate as the Briefing: as a file by
    email or to a Slack channel, or as its words through a trigger, which carries no file. Fills *result* in place."""
    import datetime as _dt
    from pramanyx.dashboards.subscribe import build_departure
    from pramanyx.govern.departure import gate_departure
    from pramanyx.notifications.executor import fire_action
    from pramanyx.notifications.models import ActionPayload
    from pramanyx.org.context import current_org_id

    try:
        built = build_departure(sub)
        result["summary"], result["markdown"] = built["summary"], built["markdown"]
        target = f"email:{sub.email_to}" if sub.email_to else sub.channel or sub.trigger_id
        verdict = gate_departure(
            kind="briefing", org_id=current_org_id(), conn_id=sub.conn_id, text=built["markdown"], target=target,
            actor=f"briefing:{sub.id}", source_kind="dashboard", source_id=sub.dashboard, source_name=sub.name,
            measurement=built["measurement"], declared_definition="each card's own statement, read for the period it says",
            held_lines=built["held_lines"])
        result["departure_id"] = verdict.record_id
        if verdict.held:
            result["status"] = "held"
            result["error"] = f"held at departure — {verdict.reason_sentence()}"
            return
        receipt = verdict.receipt_line()
        text = f"{built['markdown']}\n\n{receipt}" if receipt else built["markdown"]
        data, filename, media = built["file"]
        if sub.email_to:
            from pramanyx.automations.email import send_email
            ok, said = send_email(sub.email_to, built["summary"][:200], text, attachment=(data, filename, media))
            result["status"], result["error"] = "ok" if ok else "failed", None if ok else said
            return
        if sub.bot_id:
            from pramanyx.slackbots.post import post_as_bot, upload_file
            from pramanyx.slackbots.store import get_bot_decrypted
            bot = get_bot_decrypted(sub.bot_id)
            if bot is None or not bot.enabled:
                result["error"] = (f"unknown Slack bot: {sub.bot_id}" if bot is None else f"Slack bot '{bot.name}' is disabled")
                return
            ok, info = post_as_bot(bot.bot_token, sub.channel, text, delivery_key=delivery_key, departure_id=verdict.record_id)
            result["status"], result["http_status"], result["error"] = _bot_outcome(ok, info)
            if ok:
                sent, told = upload_file(bot.bot_token, str(info.get("channel") or sub.channel), data=data, filename=filename,
                                         title=built["summary"], thread_ts=info.get("ts"))
                if not sent:
                    result["status"], result["error"] = "failed", f"the words were posted and the file was not: {told.get('error')}"
            return
        if trigger is None:
            result["error"] = "Delivery trigger not found"
            return
        log = fire_action(trigger, ActionPayload(
            investigation_id=f"brief:{sub.id}", rec_index=0, recommendation=built["summary"], metric_name=sub.conn_id,
            headline=built["markdown"][:_HEADLINE_CAP], trigger_id=sub.trigger_id,
            triggered_at=_dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z"), delivery_key=delivery_key,
            context={"receipt": verdict.receipt, "receipt_line": receipt}))
        result["status"], result["http_status"], result["error"] = log.status, log.http_status, log.error
    except ValueError as exc:
        result["error"] = f"not sent — {exc}"
    except Exception as exc:  # the build or the send crashed: said on the subscription, as the Briefing's is
        logger.error("Dashboard delivery for sub %s crashed: %s", sub.id, exc)
        result["error"] = str(exc)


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
            ok, info = post_as_bot(bot.bot_token, sub.channel, f"{text}\n\n{receipt}" if receipt else text,
                                   delivery_key=delivery_key, departure_id=verdict.record_id)
            result["status"], result["http_status"], result["error"] = _bot_outcome(ok, info)
            _book_delivery(sub, built, verdict, result, to=f"{sub.channel} as {bot.name}", to_kind="slack")
            return
        log = fire_action(trigger, ActionPayload(
            investigation_id=f"brief:{sub.id}", rec_index=0, recommendation=built["summary"],
            metric_name=sub.conn_id, headline=built["markdown"][:_HEADLINE_CAP],
            trigger_id=sub.trigger_id,
            triggered_at=_dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            delivery_key=delivery_key,
            context={"receipt": verdict.receipt, "receipt_line": verdict.receipt_line()}))
        result["status"], result["http_status"], result["error"] = log.status, log.http_status, log.error
        _book_delivery(sub, built, verdict, result, to=str(getattr(trigger, "name", "") or sub.trigger_id),
                       to_kind="trigger")
    except Exception as exc:  # the period build / delivery crash — non-fatal, as the alert summary's
        logger.error("Period briefing delivery for sub %s crashed: %s", sub.id, exc)
        result["error"] = str(exc)

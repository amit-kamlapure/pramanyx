"""Review a completed, governed rate comparison. No background jobs or external sends."""
from __future__ import annotations

from decimal import Decimal
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.govern import actions, departure
from pramanyx.kernel.job_auth import job_auth_context
from pramanyx.record import buzz, collab_hub


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["inspect", "preview", "share", "draft"]
    destination: str = Field(default="", max_length=128)
    confirm: str = Field(default="", max_length=64)


def evidence(run, row, inv, room):
    from pramanyx.semantic.metrics import list_metrics

    data = row["payload"]
    report = (inv or {}).get("report") or {}
    rate = report.get("rate_change")
    receipt = room.ledger.artifact_latest(f"ada:{room.connection}:{run}")
    corrected = data["state"] == "applied"
    if (not rate or inv["status"] != "complete" or data["connection"] != room.connection
            or data["state"] not in ("applied", "closed", "withdrawn")
            or any(report.get(k) for k in ("withheld", "stopped", "answered_early", "evidence_status"))
            or data["periods"] != rate["periods"] or not receipt
            or receipt["payload"].get("investigation_id") != run
            or (corrected and report.get("scope_update", {}).get("command") != data["command"])):
        raise HTTPException(409, "A completed, verified comparison and its receipt are required.")
    metric = next((m for m in list_metrics(connection_id=room.connection, schema_name=data.get("schema"))
                   if m.name == data.get("metric_key") and m.status == "approved"
                   and m.version == data["metric_version"]), None)
    if not metric:
        raise HTTPException(409, "The approved definition changed. Run the comparison again.")
    scope = data["metric"]
    if corrected and data.get("action") == "exclude":
        scope += " · " + report["scope_update"]["instruction"]
    a, b, c, d = rate["periods"]
    rows = [[f"{a} – {b}", rate["before"]], [f"{c} – {d}", rate["after"]]]
    warnings = list(dict.fromkeys(x for x in [metric.caveats, *(report.get("data_gaps") or [])] if x))
    snapshot = dict(scope=scope, at=receipt["created_at"], columns=["Period", "Rate (%)"], rows=rows,
                    revision=row["version"], versions={"metric": metric.version, "receipt": receipt["id"]},
                    warnings=warnings, figures=[])
    # Only this allowlisted projection may cross the private conversation boundary.
    text = f"{scope}\n{rate['headline']}. {rate['summary']}"
    review_key = source_fingerprint([room.audience, run, row["version"], receipt["id"], report, snapshot])
    return dict(text=text, snapshot=snapshot, revision=review_key,
                can_save=corrected and data.get("action") == "exclude")


def method(data, rate, receipt):
    from pramanyx.cloud_workers import studio
    from pramanyx.evals.agent_benchmark import normalized_values
    from pramanyx.evals.evaluator import EvalObservation

    expected = [[rate["before"], rate["after"]]]
    counts = [[sum(x[t + field] for x in rate["drivers"]) for field in ("Count", "Base")]
              for t in ("previous", "current")]
    observed = [[float(100 * Decimal(n) / d) for n, d in counts]]
    if normalized_values(EvalObservation(rows=expected)) != normalized_values(EvalObservation(rows=observed)) or expected != observed:
        raise HTTPException(409, "The example no longer reproduces the saved result.")
    # Studio supports a numeric threshold, not arbitrary warehouse queries.
    rule = studio.plan("latest below 0")
    test = studio._test_rule(rule, [str(rate["change"])], receipt)
    if test["flagged"] != (expected[0][1] < expected[0][0]):
        raise HTTPException(409, "The change direction did not reconcile.")
    return dict(status="draft", metric=data["metric_key"], metric_version=data["metric_version"],
                dimension=data["dimension"], parameters=["prior_period", "current_period", "excluded_value"],
                operation="exclude from both periods and compare weighted rates", source_receipt=receipt,
                example=dict(counts=counts, rates=expected[0]), studio_rule=rule, evaluation=test)


def decision(room, run, view, channel, scheduled, *, authorize=None):
    if scheduled and authorize:
        raise HTTPException(409, "Weekly delivery is preview only.")
    trigger = "weekly" if scheduled else "manual"
    scope = source_fingerprint([view["revision"], channel, trigger, room.scope])
    action = "collab.schedule" if scheduled else "collab.snapshot"
    guard = actions.classify(action)
    approval = actions.approval_enabled() and guard == actions.ActionRisk.HIGH and not actions.is_allowed(action, scope)
    fields = dict(kind="collab_snapshot", org_id=room.org, conn_id=room.connection, actor=room.who,
                  target=channel, investigation_id=run, source_kind="answer", source_id=run,
                  origin=departure.UNATTENDED if scheduled else departure.PERSON,
                  text=view["text"] + "\n" + "\n".join(view["snapshot"]["warnings"]))
    if authorize:
        authorize(scope, room.who)
        verdict = departure.gate_departure(**fields)
    else:
        verdict = departure.preview_departure(auth=job_auth_context("schedule") if scheduled else {}, **fields)
    return dict(trigger=trigger, actor=room.who, delegator=None, recipient=channel, rule=action,
                requires_approval=approval, allowed=not approval and not verdict.held,
                checks=verdict.guards, reason=verdict.reason_sentence())


def review(run, body, load, authorize=None):
    """load rechecks session membership, permissions, workspace, metric and receipt on each use."""
    room, row, inv = load()
    view = evidence(run, row, inv, room)
    key = "method:" + view["revision"]
    if body.action == "inspect":
        saved = room.ledger.artifact_latest(key)
        return dict(**view, channels=room.discussion()["channels"], draft=saved["payload"] if saved else None)
    if body.action == "draft":
        if body.confirm != view["revision"] or not view["can_save"]:
            raise HTTPException(409, "Reopen the corrected answer before saving a method.")
        with collab_hub.locked(room, key) as claim:
            saved = room.ledger.artifact_latest(key)
            if saved:
                return dict(draft=saved["payload"])
            draft = method(row["payload"], inv["report"]["rate_change"], view["snapshot"]["versions"]["receipt"])
            room.ledger.artifact_write("analysis_method", key, draft, conn_id=room.connection, claim=claim,
                                       lineage=[("receipt", draft["source_receipt"], "example")])
            return dict(draft=draft)
    target = next((c for c in room.discussion()["channels"] if c["id"] == body.destination), None)
    if not target:
        raise HTTPException(409, "Choose a current team channel.")
    name = target["name"]
    collab_hub.check_post(room, name)
    review_key = source_fingerprint([view["revision"], target, collab_hub.policy(room, name)])
    if body.action == "preview":
        return dict(**view, review_key=review_key, manual=decision(room, run, view, name, False),
                    scheduled=decision(room, run, view, name, True))
    if review_key != body.confirm:
        raise HTTPException(409, "The audience or evidence changed. Review the snapshot again.")
    key = "share-" + review_key
    with collab_hub.locked(room, key) as claim:
        existing = room.ledger.artifact_latest(room._prefix("mission_post") + key)
        if existing:
            return dict(post=existing["id"])
        if not authorize or not decision(room, run, view, name, False, authorize=authorize)["allowed"]:
            raise HTTPException(409, "Current policy held the snapshot.")
        current, row, inv = load()
        if (current.audience != room.audience or target not in current.discussion()["channels"]
                or source_fingerprint([evidence(run, row, inv, current)["revision"], target,
                                       collab_hub.policy(current, name)]) != review_key):
            raise HTTPException(409, "Review the current answer and channel again.")
        post = current._write("mission_post", key, dict(sender=current.who, channel=name, text=view["text"],
                              shared=dict(snapshot=view["snapshot"])), current.subject, claim=claim)
        buzz.changed(current.scope)
        return dict(post=post)

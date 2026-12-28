"""Signed retail investigations over a migrated net-sales report. No scheduler or delivery."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta, datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import cache
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException, Response
from pydantic import Field

from pramanyx.intake import portable
from pramanyx.intake.report_package import Layout
from pramanyx.metastore import store
from pramanyx.pipeline import fabric
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.record import collab_watch, outcome_evidence
from pramanyx.semantic.portable import (
    Period,
    PortableDefinition,
    Strict,
    canonical_hash,
    meaning,
)


class CaseAction(Strict):
    action: Literal[
        "start", "finding", "offer", "accept", "cancel", "decide", "recheck", "review"
    ]
    case: str = Field(default="", pattern=r"^retail_[a-f0-9]{32}$")
    version: int = Field(default=0, ge=0)
    text: str = Field(default="", max_length=1000)
    period: Period | None = None
    price_revision: int | None = Field(default=None, ge=0)


def require(ok, message="This case is unavailable.", status=404):
    if not ok:
        raise HTTPException(
            status, message, headers={"Cache-Control": "private, no-store"}
        )


def subject(request, cid, write=False):
    reader, ws = outcome_evidence._reader(request, Response())
    dest, actor = portable.destination(request, cid)
    required = [Permission.RESOURCE_READ, Permission.ANALYSIS_RUN]
    if write:
        required.append(Permission.RESOURCE_WRITE)
    require(
        dest[1] == ws
        and actor.user_id == reader.principal.user_id
        and all(has_permission(actor, p) for p in required)
    )
    return "retail:" + canonical_hash({"dest": dest}), actor.user_id


@cache
def _reference() -> PortableDefinition:
    """The wheel embeds the same report that the source and pilot UI import."""
    path = Path(__file__).with_name("portableExample.json")
    if not path.is_file():
        path = Path(__file__).resolve().parents[2] / "web" / "lib" / "portableExample.json"
    try:
        return PortableDefinition.model_validate_json(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "The installed report template is unavailable.") from exc


def contract(d, layout):
    """Require the shipped arithmetic and date rules while allowing local labels and mappings."""
    reference = _reference()
    require(
        d.root == reference.root
        and d.currency == reference.currency
        and not d.joins
        and d.sources[d.root].grain == reference.sources[reference.root].grain
        and layout.dashboard.metric == "net_sales"
    )
    for key in ("gross_sales", "posted_refunds", "completed_orders", "net_sales"):
        require(
            key in d.metrics
            and d.metrics[key].calculation == reference.metrics[key].calculation
        )


def restrictions(rules):
    """Reasons name the viewer. Compare every enforced constraint, not its wording."""
    return sorted(
        canonical_hash(
            dict(
                table=r.table,
                schema=r.schema,
                entity=r.entity,
                predicate=r.predicate,
                masked=sorted(name for name, _ in r.masked),
                refused=bool(r.refused),
            )
        )
        for r in rules
    )


def approved(request, cid, p):
    """Compare effective row and field restrictions, never just a role label."""
    from pramanyx.db.connection import row_policy_for_actor
    from pramanyx.ontology.security_sql import rules_for
    from pramanyx.rbac.row_policy import resolve_row_filters
    from pramanyx.semantic.report_routes import local_engine, Held
    from pramanyx.sql.rls import apply_entity_rules

    dest, actor = portable.destination(request, cid)
    row = store.current_definitions(*dest).get(p.id)
    require(row and row["report_json"] and row["revision"] == p.revision)
    layout = Layout.model_validate_json(row["report_json"])
    d = PortableDefinition.model_validate_json(row["definition"])
    contract(d, layout)
    sql, _ = portable.statement(request, cid, p, verify_fields=False)
    principal = row_policy_for_actor(dest[0], actor.user_id)
    require(principal is not None)
    try:
        engine = local_engine(cid)
        rules = rules_for(cid)
        apply_entity_rules(sql, rules, engine)
        rows = resolve_row_filters(principal[2], *principal[:2])
    except Held as exc:
        raise HTTPException(
            409, "Investigation requires a supported local source."
        ) from exc
    except Exception as exc:
        raise HTTPException(403, "Could not verify current data permissions.") from exc
    return dict(
        revision=p.revision,
        query=layout.query.id,
        meaning=meaning(d),
        reviewer=row["reviewer"],
        policy=canonical_hash(
            dict(
                sql=sql,
                generation=row["generation"],
                rules=restrictions(rules),
                rows=rows,
                engine=engine,
            )
        ),
    )


def preceding(p):
    start = date.fromisoformat(p.start)
    end = date.fromisoformat(p.end)
    require(
        start <= end < datetime.now(timezone.utc).date(), "Choose a closed period.", 422
    )
    return p.model_copy(
        update={
            "start": (start - (end - start) - timedelta(days=1)).isoformat(),
            "end": (start - timedelta(days=1)).isoformat(),
        }
    )


def observation(data):
    error = "No complete signed reading. Review the source, grain and query history."
    require(
        data.get("receipt_id")
        and not data.get("cached")
        and not data.get("error")
        and len(data.get("rows") or []) == 1,
        error,
        409,
    )
    raw = dict(zip(data["columns"], data["rows"][0], strict=True))
    require(str(raw.get("grain_ok")).lower() in ("true", "1"), error, 409)
    values = {}
    for name in ("net_sales", "gross_sales", "posted_refunds", "completed_orders"):
        try:
            x = Decimal(str(raw.get(name)))
            require(
                x.is_finite() and x == x.to_integral_value() and abs(x) < 2**52,
                error,
                409,
            )
        except InvalidOperation as exc:
            raise HTTPException(409, error) from exc
        values[name] = int(x)
    require(
        values["gross_sales"] - values["posted_refunds"] == values["net_sales"],
        error,
        409,
    )
    return dict(values=values, receipt=data["receipt_id"])


async def read(request, response, cid, p, price):
    from pramanyx.routers.query import run_report_query

    sql, schema = await asyncio.to_thread(portable.statement, request, cid, p)
    result = await run_report_query(
        request,
        response,
        conn_id=cid,
        sql=sql,
        schema_name=schema,
        price_revision=price,
    )
    return observation(result)


def last(events, kind):
    return next((e for e in reversed(events) if e["kind"] == kind), None)


def project(key, events, who):
    head = events[0]
    control = last(events, "Handoff accepted") or head
    offer = next(
        (e.get("offer") for e in reversed(events) if e["kind"].startswith("Handoff ")),
        None,
    )
    decision = last(events, "Decision recorded")
    own = decision and decision["actor"] == who
    member = who == offer or any(e["actor"] == who for e in events)
    require(member)
    controller = who == control["actor"]
    public = []
    private = []
    for e in events:
        if e["kind"] in {
            "Decision recorded",
            "Outcome checked",
            "Correction",
            "Reviewed",
        }:
            if own:
                private.append(e)
        else:
            public.append({k: v for k, v in e.items() if k != "authority"})
    result = dict(
        case=key,
        incident=head["incident"]["id"],
        period=head["period"],
        version=len(events),
        controller=control["actor"],
        canControl=controller,
        canAccept=offer == who,
        offered=bool(offer),
        events=public,
        definition={k: v for k, v in head["authority"].items() if k != "policy"},
        canDecide=who == head["actor"]
        and bool(last(events, "Finding"))
        and not decision,
    )
    if own:
        change = last(private, "Correction")
        review = last(private, "Reviewed")
        result.update(
            decision=decision["decision"],
            history=private,
            pending=bool(
                change and (not review or review["revision"] < change["revision"])
            ),
        )
    return result


def next_event(view, action, text, reading=None):
    clean = text.strip()
    if action == "finding" and view["canControl"] and clean:
        return dict(kind="Finding", text=clean)
    if action == "decide" and view["canDecide"] and clean:
        return dict(
            kind="Decision recorded", text=clean, decision="decision_" + uuid4().hex
        )
    if (
        action == "offer"
        and view["canControl"]
        and not view["offered"]
        and clean
        and clean != view["controller"]
    ):
        return dict(kind="Handoff offered", offer=clean)
    if action == "cancel" and view["canControl"] and view["offered"]:
        return dict(kind="Handoff cancelled")
    if action == "accept" and view["canAccept"]:
        return dict(kind="Handoff accepted")
    if action == "review" and view.get("pending") and clean:
        return dict(kind="Reviewed", text=clean)
    if action == "recheck" and view.get("decision") and reading:
        prior = last(view["history"], "Correction") or view["events"][0]
        changed = reading["values"] != prior["current"]["values"]
        return dict(
            kind="Correction" if changed else "Outcome checked", current=reading
        )
    raise HTTPException(
        403, "Action unavailable. Check your access and the current investigation."
    )


def load(request, cid, owner, key, who):
    events = fabric.history(owner, key)
    require(events)
    view = project(key, events, who)
    p = Period.model_validate(view["period"])
    require(approved(request, cid, p) == events[0]["authority"])
    return events, view, p


def view_case(request, cid, key):
    owner, who = subject(request, cid)
    return load(request, cid, owner, key, who)[1]


def list_cases(request, cid, owner, who):
    for key in fabric.review_candidates(owner):
        try:
            _, view, _ = load(request, cid, owner, key, who)
        except HTTPException as exc:
            if exc.status_code in (403, 404):
                continue
            raise
        yield view


def summaries(request, cid):
    owner, who = subject(request, cid)
    return [
        dict(
            case=v["case"],
            period=v["period"],
            pending=v.get("pending", False),
            canAccept=v["canAccept"],
        )
        for v in list_cases(request, cid, owner, who)
    ]


def inbox(request, scope):
    from pramanyx.record.needs_you_pages import row

    if not scope.connections:
        return []
    try:
        _, ws = outcome_evidence._reader(request, Response())
    except HTTPException:
        return []
    if scope.workspace_id and ws != scope.workspace_id:
        return []
    result = []
    for cid in scope.connections:
        try:
            owner, who = subject(request, cid)
        except HTTPException:
            continue
        for view in list_cases(request, cid, owner, who):
            if not view.get("pending"):
                continue
            correction = last(view["history"], "Correction")
            oid = view["decision"] + "_" + str(correction["revision"])
            item = row(
                "outcome_review",
                oid,
                "A decision outcome changed",
                tab="record",
                connection_id=cid,
                since=correction["received"],
                layer="decisions",
                workspace_id=ws,
                conn=cid,
                id=view["case"],
            )
            result.append(
                dict(
                    item,
                    key="outcome_review:" + oid,
                    lane="for_you",
                    connection_name="",
                )
            )
    return result


async def change(request, response, cid, body):
    response.headers["Cache-Control"] = "private, no-store"
    owner, who = await asyncio.to_thread(subject, request, cid, True)
    key = body.case
    if body.action == "start":
        p = body.period
        require(p and not key and body.version == 0, "Choose a report period.", 422)
        authority = await asyncio.to_thread(approved, request, cid, p)
        baseline = preceding(p)
        prior = await read(request, response, cid, baseline, body.price_revision)
        current = await read(request, response, cid, p, body.price_revision)
        delta = current["values"]["net_sales"] - prior["values"]["net_sales"]
        require(delta < 0, "Net sales did not decline. No incident was opened.", 409)
        key = "retail_" + uuid4().hex
        events = []
        event = dict(
            kind="Watch started",
            period=p.model_dump(),
            baseline=baseline.model_dump(),
            prior=prior,
            current=current,
            reading=dict(change=delta, crossed=True),
            authority=authority,
        )
    else:
        events, view, p = await asyncio.to_thread(load, request, cid, owner, key, who)
        require(
            body.version == len(events),
            "History changed. Reopen the case.",
            409,
        )
        authority = events[0]["authority"]
        current = None
        if body.action == "recheck":
            require(view.get("decision"))
            current = await read(request, response, cid, p, body.price_revision)
        event = next_event(view, body.action, body.text, current)

    def commit():
        require(
            (owner, who) == subject(request, cid, True)
            and approved(request, cid, p) == authority
        )
        with fabric.journal() as db:
            updated = collab_watch._record(db, owner, key, events, event, who)
        return project(key, updated, who)

    return await asyncio.to_thread(commit)

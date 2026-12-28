"""Manual, single-table route comparisons. Only policy-filtered aggregates leave each engine."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hmac
from pathlib import Path
import re
import time
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, model_validator

from pramanyx.db.registry import get_dsn
from pramanyx.govern import sql_budget
from pramanyx.govern.route_estimates import rank_paths
from pramanyx.govern.run_cost import Plan, PriceCard
from pramanyx.intake import portable
from pramanyx.kernel.ledger import Ledger
from pramanyx.metastore import store
from pramanyx.rbac.groups import groups_of
from pramanyx.semantic.portable import (
    Key,
    Period,
    PortableBinding,
    PortableDefinition,
    Strict,
    canonical_hash,
    meaning,
)
from pramanyx.semantic.route_probe import probe_sql
from pramanyx.trust.receipt import sign_text


class RouteProfile(Strict):
    id: Key
    revision: int = Field(ge=1)
    peer_connection_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    snapshot: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    captured_at: str = Field(max_length=35)
    expires_at: str = Field(max_length=35)
    allow_summary: bool
    card: PriceCard | None = None
    expected_bytes: int = Field(ge=0, le=10**15)

    @model_validator(mode="after")
    def validate_window(self):
        start, end = map(datetime.fromisoformat, [self.captured_at, self.expires_at])
        if not start.tzinfo or not end.tzinfo or end <= start:
            raise ValueError(
                "Supply an ordered snapshot interval with explicit UTC offsets."
            )
        return self

    def check_freshness(self, now):
        if (
            not datetime.fromisoformat(self.captured_at)
            <= now
            < datetime.fromisoformat(self.expires_at)
        ):
            raise Held("Snapshot is stale or not yet valid.")
        if not self.allow_summary:
            raise Held("Aggregate movement is disabled.")


class RouteRegistration(Strict):
    previous: int = Field(ge=0)
    profile: RouteProfile


class RouteChoice(Period):
    choose: str = Field(default="", max_length=100)
    review: str = Field(default="", pattern=r"^(?:[a-f0-9]{128})?$")


class Held(Exception):
    """Reasons safe to display without exposing source errors or identifiers."""


def register(request, conn_id, body: RouteRegistration):
    dest, actor = portable.destination(request, conn_id, admin=True)
    profile = body.profile
    if conn_id == profile.peer_connection_id:
        raise HTTPException(422, "Select a different copy.")
    if profile.allow_summary:
        portable.destination(request, profile.peer_connection_id, admin=True)
    row = store.current_definitions(*dest).get(profile.id)
    if not row or row["revision"] != profile.revision:
        raise HTTPException(
            409, "Reload the approved definition before registering a route."
        )
    if not store.append_profile(
        *dest,
        profile.id,
        previous=body.previous,
        definition_generation=row["generation"],
        profile=profile.model_dump_json(),
        reviewer=actor.user_id,
    ):
        raise HTTPException(409, "The route changed. Reload and review it again.")
    return {"generation": body.previous + 1}


def local_engine(conn):
    """Restrict this pilot to an existing local DuckDB file or Unix-socket PostgreSQL."""
    kind, dsn = get_dsn(conn)
    if kind == "duckdb" and Path(dsn).is_absolute() and Path(dsn).is_file():
        return kind
    if kind == "postgres":
        from psycopg2.extensions import parse_dsn

        params = parse_dsn(dsn)
        host = params.get("host", "")
        if (
            host.startswith("/")
            and "," not in host
            and not params.keys() & {"hostaddr", "service"}
        ):
            return kind
    raise Held(
        "Only local DuckDB files and socket PostgreSQL are qualified for comparison."
    )


def registered(dest, package):
    record = store.route_profile(*dest, package)
    if not record:
        raise Held("No approved route registration.")
    return record, RouteProfile.model_validate_json(record["profile"])


def inspect(request, cid, period, peer=None):
    dest, actor = portable.destination(request, cid)
    row = store.current_definitions(*dest).get(period.id)
    if not row or not (rights := portable.scopes(dest[0], actor.user_id, row)):
        raise Held("Reader access unavailable.")
    d = PortableDefinition.model_validate_json(row["definition"])
    b = PortableBinding.model_validate_json(row["binding"])
    if b.groups[d.owner_requirement] not in groups_of(dest[0], "user:" + actor.user_id):
        raise Held("The mapped owner group is required.")
    registration, profile = registered(dest, d.id)
    if (
        registration["definition_generation"] != row["generation"]
        or d.revision != period.revision
    ):
        raise Held("Definition revision changed. Review the route again.")
    profile.check_freshness(datetime.now(timezone.utc))
    if (
        datetime.fromisoformat(profile.captured_at)
        .astimezone(timezone.utc)
        .date()
        .isoformat()
        < period.as_of
    ):
        raise Held("Snapshot predates the requested cutoff.")
    if d.joins:
        raise Held("Joined reports require a separate equivalence check.")
    if peer:
        if profile.peer_connection_id != peer["connection"]:
            raise Held("Destination has not approved this source.")
        if profile.snapshot != peer["snapshot"]:
            raise Held("Snapshot versions differ.")
        if meaning(d) != peer["meaning"] or sorted(rights) != peer["requirements"]:
            raise Held("Approved meaning or reader scope differs.")
    engine = local_engine(cid)
    try:
        sql = probe_sql(d, b, period, rights, engine)
    except ValueError as exc:
        raise Held("Unsupported calculation or date range.") from exc
    # The normal query runner enforces these rules again. Refuse a masked
    # column before opening either physical report, even for a hash-only use.
    from pramanyx.ontology.security_sql import rules_for
    from pramanyx.sql.rls import apply_entity_rules

    try:
        rules = rules_for(cid)
        apply_entity_rules(sql, rules, engine)
    except Exception as exc:
        raise Held("Field or row policy cannot be verified.") from exc
    return dict(
        connection=cid,
        engine=engine,
        definition=d.revision,
        meaning=meaning(d),
        generation=registration["generation"],
        binding=row["generation"],
        snapshot=profile.snapshot,
        captured=profile.captured_at,
        expires=profile.expires_at,
        requirements=sorted(rights),
        profile=profile,
        sql=sql,
        schema_name=b.schema_name,
        policy=canonical_hash({"rules": [str(r) for r in rules]}),
    )


def routes(request, cid, p):
    current = inspect(request, cid, p)
    peer = current["profile"].peer_connection_id
    try:
        other = inspect(request, peer, p, current)
        return [current, other]
    except Held as exc:
        return [current, dict(connection="", reason=str(exc))]
    except (HTTPException, KeyError):
        return [
            current,
            dict(
                connection="", reason="Destination is unavailable under current access."
            ),
        ]


def exact_report(result):
    cols, rows = result.get("columns") or [], result.get("rows") or []
    if (
        result.get("error")
        or result.get("cached")
        or result.get("truncated")
        or len(cols) < 3
        or cols[0] != "grain_ok"
        or len(set(cols)) != len(cols)
        or len(rows) != 1
        or not cols
        or cols[-1] != "row_proof"
        or len(rows[0]) != len(cols)
    ):
        raise Held("The governed read failed or the engine is unavailable.")
    row = rows[0]
    if str(row[0]).lower() not in ("true", "1") or not re.fullmatch(
        r"[0-9a-f]{64}", str(row[-1])
    ):
        raise Held("No visible rows, invalid grain or missing row proof.")
    try:
        values = {}
        for key, value in zip(cols[1:-1], row[1:-1], strict=True):
            if value is None or str(value).lower() == "null":
                values[key] = None
                continue
            number = Decimal(str(value))
            if not number.is_finite():
                raise Held("A result is not finite.")
            values[key] = number
    except InvalidOperation as exc:
        raise Held("A value was masked or could not be verified.") from exc
    return row[-1], values


def evaluate(path, result, elapsed, current, reference=None):
    base = dict(
        connection=path["connection"],
        current=current,
        eligible=False,
        reason="",
        elapsed_ms=None,
        plan=None,
    )
    if path.get("reason"):
        return dict(base, reason=path["reason"])
    profile = path["profile"]
    base.update(
        {
            k: path[k]
            for k in (
                "engine",
                "snapshot",
                "captured",
                "expires",
                "definition",
                "generation",
                "meaning",
                "binding",
            )
        }
    )
    row_hash, values = exact_report(result)
    if reference:
        if reference[0] != row_hash:
            raise Held("Visible input rows differ.")
        if reference[1] != values:
            raise Held("Aggregate values differ at source precision.")
    plan = (
        Plan(card=profile.card, expected_bytes=profile.expected_bytes)
        if profile.card
        else None
    )
    return dict(base, eligible=True, plan=plan, elapsed_ms=elapsed)


def checked_routes(request, conn, p):
    base = routes(request, conn, p)
    price = sql_budget.policy()["revision"]
    return base, price


async def compare(request, response, conn, p: RouteChoice):
    from pramanyx.routers.query import _QueryRunRequest, query_run

    dest, actor = await asyncio.to_thread(portable.destination, request, conn)
    period = Period.model_validate(p.model_dump(exclude={"choose", "review"}))
    try:
        paths, price = await asyncio.to_thread(checked_routes, request, conn, period)
    except Held as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            409, "Source unavailable. No alternative was selected."
        ) from exc
    if bool(p.choose) != bool(p.review) or (
        p.choose
        and p.choose
        not in {path["connection"] for path in paths if not path.get("reason")}
    ):
        raise HTTPException(409, "Compare approved copies before selecting a route.")
    # Check the reviewed registrations and the budget *before* dispatching any
    # metered confirmations. The second signature covers the observed results.
    scope = dict(
        destination=dest,
        actor=actor.user_id,
        period=period.model_dump(),
        price=price,
        paths=[{k: v for k, v in path.items() if k != "profile"} for path in paths],
    )
    approval = sign_text("route-terms:" + canonical_hash(scope))
    if p.choose and not hmac.compare_digest(approval, p.review[:64]):
        raise HTTPException(409, "Route, permission or price changed. Compare again.")
    candidates = []
    results = {}
    reference = None
    for i, path in enumerate(paths):
        cid = path["connection"]
        try:
            if path.get("reason"):
                raise Held(path["reason"])
            await asyncio.to_thread(portable.statement, request, cid, period)
            if await asyncio.to_thread(checked_routes, request, conn, period) != (
                paths,
                price,
            ):
                raise Held("Route eligibility changed. Compare again.")
            started = time.monotonic()
            data = await query_run(
                _QueryRunRequest(
                    conn_id=cid,
                    sql=path["sql"],
                    schema_name=path["schema_name"],
                    price_revision=price,
                    source="query_workbench",
                    format="legacy",
                    use_cache=False,
                    limit=2,
                ),
                request,
                response,
            )
            elapsed = round((time.monotonic() - started) * 1000, 2)
            candidate = evaluate(path, data, elapsed, not i, reference)
            if not data.get("receipt_id"):
                raise Held("Missing query receipt.")
            if not i:
                reference = exact_report(data)
            results[cid] = data
        except Exception as exc:
            reason = (
                str(exc)
                if isinstance(exc, Held)
                else "Read unavailable. Check access, mapping and budget."
            )
            if not i:
                raise HTTPException(
                    409, reason + " No alternative was selected."
                ) from exc
            candidate = evaluate(dict(connection=cid, reason=reason), {}, None, False)
        candidates.append(candidate)
    try:
        again = await asyncio.to_thread(checked_routes, request, conn, period)
    except Exception as exc:
        raise HTTPException(409, "Route eligibility changed. Compare again.") from exc
    if again != (paths, price):
        raise HTTPException(409, "Route or price changed. Compare again.")
    ranked = rank_paths(candidates)
    # Never bind the user's approval to a timing sample or volatile rank.
    scope.update(
        results={
            cid: dict(zip(v["columns"], v["rows"][0], strict=True))
            for cid, v in results.items()
        },
        estimates=[
            {k: v for k, v in c.items() if k not in ("elapsed_ms", "rank")}
            for c in ranked
        ],
    )
    token = approval + sign_text("report-route:" + canonical_hash(scope))
    if not p.choose:
        return dict(candidates=ranked, review=token, revision=price)
    if p.choose not in results:
        # Retain the same safe reason visible during comparison. No driver details.
        reason = next(
            (c["reason"] for c in candidates if c["connection"] == p.choose), ""
        )
        raise HTTPException(
            409,
            (reason or "Selected route unavailable.")
            + " No alternative was selected. Compare again.",
        )
    if not hmac.compare_digest(token, p.review):
        raise HTTPException(
            409, "Results, permission, price or snapshot changed. Compare again."
        )
    selected = results[p.choose]
    public = dict(
        current=conn,
        selected=p.choose,
        candidates=ranked,
        period=period.model_dump(),
        price_revision=price,
        query_receipt=selected["receipt_id"],
    )
    rid = await asyncio.to_thread(record, dest, actor.user_id, public, list(results))
    return dict(
        receipt=rid,
        route=public,
        columns=selected["columns"][:-1],
        rows=[selected["rows"][0][:-1]],
        caveats=selected.get("caveats") or [],
    )


def record(dest, reader, decision, sources):
    return Ledger.default().artifact_write(
        "report_route",
        "report-route:" + uuid4().hex,
        dict(
            reader=reader,
            answer_workspace=dest[1],
            source_connection_ids=sources,
            question="Manual report route",
            path=decision,
        ),
        conn_id=dest[2],
        org_id=dest[0],
    )


def previous_decisions(request, cid, package):
    from pramanyx.routers.receipt import require_receipt_sources

    dest, actor = portable.destination(request, cid)
    latest = Ledger.default().artifacts_of_kind(
        "report_route", conn_id=cid, org_id=dest[0]
    )
    items = []
    for art in latest:
        payload = art.get("payload") or {}
        if (
            payload.get("reader") != actor.user_id
            or payload["path"]["period"]["id"] != package
        ):
            continue
        try:
            require_receipt_sources({"artifact": art})
        except HTTPException:
            continue
        items.append(dict(id=art["id"], at=art["created_at"], route=payload["path"]))
        if len(items) == 10:
            break
    return items


def history_permitted(artifact):
    from pramanyx.org.context import current_user_id, current_org_id
    from pramanyx.workspace.context import current_workspace_id
    from pramanyx.metastore.sync import require_visible

    payload = artifact.get("payload") or {}
    org, ws, user = current_org_id(), current_workspace_id(), current_user_id()
    if (
        not ws
        or not user
        or payload.get("reader") != user
        or payload.get("answer_workspace") != ws
    ):
        return False
    package = payload["path"]["period"]["id"]
    if not payload.get("source_connection_ids"):
        return False
    for cid in payload["source_connection_ids"]:
        require_visible(cid)
        row = store.current_definitions(org, ws, cid).get(package)
        if not row or not portable.scopes(org, user, row):
            return False
        d = PortableDefinition.model_validate_json(row["definition"])
        b = PortableBinding.model_validate_json(row["binding"])
        if b.groups[d.owner_requirement] not in groups_of(org, "user:" + user):
            return False
    return True


def route_info_for(request, conn, package):
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission
    import json

    dest, actor = portable.destination(request, conn)
    admin = has_permission(actor, Permission.ADMIN_MANAGE_ORG)
    row = store.current_definitions(*dest).get(package)
    if not row or not (admin or portable.scopes(dest[0], actor.user_id, row)):
        raise HTTPException(404, "Report unavailable.")
    entry = store.route_profile(*dest, package)
    info = dict(admin=admin, history=previous_decisions(request, conn, package))
    if admin:
        info.update(
            previous=entry["generation"] if entry else 0,
            profile=json.loads(entry["profile"]) if entry else None,
        )
    return info

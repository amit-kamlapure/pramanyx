"""Interactive /ask dispatch. One bounded run, no second model attempt on failure."""

from __future__ import annotations

import asyncio
import logging
import re
from decimal import Decimal

from fastapi import HTTPException

from pramanyx.agent import group_match, team_metrics, workflow
from pramanyx.db import admission
from pramanyx.semantic.metric_engine import NotCompiled
from pramanyx.routers import work_identities, work_scopes
from pramanyx.rbac import Permission
from pramanyx.rbac.deps import require_permission
from pramanyx.routers import goal_teams as teams

logger = logging.getLogger(__name__)


def qualifies(question, catalog):
    """Require independent work on named approved measures, not just 'compare'."""

    def words(text):
        return " " + " ".join(re.findall(r"[^\W_]+", text.casefold())) + " "

    text = words(question)

    # Match business phrasing such as "how many items were returned and
    # how many were completed?" without relying on canonical word order.
    def terms(value):
        return {
            word.removesuffix("s")
            for word in words(value).split()
            if word
            not in {"the", "of", "a", "count", "number", "total", "sum", "approved"}
        }

    asked = terms(question)

    def matches(m):
        if words(m["label"]) in text or words(m["id"].split(".")[-1]) in text:
            return True
        needed = terms(m["label"])
        return len(needed) >= 2 and needed <= asked

    hits = [m for m in catalog if matches(m)]
    if not hits:
        return False
    # Don't count a nested name twice (e.g. 'Sales' inside 'Net sales').
    names = {words(m["label"]) for m in hits}
    if sum(not any(n != other and n in other for other in names) for n in names) >= 2:
        return True
    # Complexity selects the planner *after* dispatch. A ranking, grouping or
    # time window over one measure is still one query. In particular an empty
    # set of requested operations must never be evidence for a team.
    if re.search(r"\b(?:independently|in parallel|separately|reconcile|cross check)\b", text):
        return True
    if re.search(r"\b(?:approved|certified|governed)\b", text) and workflow.complex_request(question):
        # Keep an explicit request for governed evidence in the bounded planner.
        return True
    cuts = re.findall(
        r"[<>]|\b(?:above|below|under|over|at least|at most|greater than|less than|more than|up to)\b",
        question,
        re.I,
    )
    return any(m["fields"] for m in hits) and bool(
        re.search(r"\d", question)
        and (
            len(cuts) >= 2
            or (
                cuts
                and re.search(r"\b(?:reconcile|total|rest|remainder|remaining)\b", text)
            )
        )
    )


def prepare(req, request, connection):
    forced = req.work_mode == "teams"
    single = req.work_mode == "agent"
    matching = group_match.requested(req.question)
    if matching and single:
        raise HTTPException(
            409, "Remove /agent to match approved groups across sources."
        )
    if single:
        from pramanyx.agent.metric_agent import available

        if not available(connection):
            return None
    if (
        not request
        or req.agent_id
        or req.focus
        or req.principal_ref
        or req.brief_period
        or req.insight_id
        or req.seed_sql
        or req.seed_context
        or req.keep_going
        or req.skip_clarify
        or req.clarify_reading
        or req.purpose
        or req.mode
        or req.depth != ("deep" if single else "auto")
        or req.escalate
        or req.hitl
    ):
        if forced or matching:
            raise HTTPException(
                409,
                "Start a plain question without a pinned agent or page to use a team.",
            )
        return None
    if not 4 <= len(req.question.strip()) <= 1100:
        if forced or matching:
            raise HTTPException(422, "Describe the checks in 4 to 1,100 characters.")
        return None
    require_permission(Permission.ANALYSIS_RUN)(request)
    require_permission(Permission.RESOURCE_READ)(request)
    scopes = work_scopes.resolve(req, request, connection)
    ctx = scopes[0]
    named_canvas = bool(ctx.get("canvas_id") and ctx["canvas_id"] != req.canvas_id)
    if single:
        if len(scopes) > 1 or named_canvas:
            raise HTTPException(
                409, "Remove /agent to investigate another source or canvas."
            )
        return (
            scopes
            if ctx["catalog"] and teams.team_inference.personal(ctx["model"])
            else None
        )
    if (
        len(scopes) == 1
        and not named_canvas
        and not forced
        and (not matching or group_match.join_audit(req.question))
        and not ctx.get("identity")
        and not qualifies(req.question, ctx["catalog"])
    ):
        return None
    if isinstance(ctx.get("identity"), work_identities.Command):
        return scopes
    if not ctx["catalog"]:
        raise HTTPException(
            409, "No approved team metrics are available in this scope."
        )
    if not ctx["model"] and not ctx.get("identity"):
        raise HTTPException(409, "Check model access in Settings.")
    return scopes


def present(run):
    if run["state"] != "complete":
        return (
            run.get("message") or "The team stopped before it could verify the answer.",
            [],
            [],
        )
    tables, rows = [], []
    for task in run["tasks"]:
        read, evidence = task["reading"], task["evidence"]
        label = task["label"]
        if read["field"]:
            label += (
                f" · {read['field'].replace('_', ' ')} {read['op']} {read['value']:g}"
            )
        rows.append([label, evidence["value"], evidence["unit"]])
        tables.extend(evidence["tables"])
    checks = run["review"]["checks"]
    headline = ""
    if not any(row[2] for row in rows):
        rows = [row[:2] for row in rows]
    if "gap" in checks:
        headline = f"The two groups add up to {rows[0][1]:,}."
    elif "difference" in checks:
        delta = Decimal(str(checks["difference"]))
        larger = rows[1 if delta > 0 else 0][0].split(" · ")[-1]
        headline += (
            f"{larger} is higher by {abs(delta).normalize():,f}."
            if delta
            else "Both readings match."
        )
    elif "same_number" in checks:
        headline = ("The reported numbers match. Their definitions may differ."
                    if checks["same_number"] else "The reported numbers differ.")
    else:
        headline += "Verified each measure separately."
    return headline, rows, list(dict.fromkeys(tables))


async def stream(req, request, connection):
    from pramanyx.routers.investigations import encode_sse as _sse, save_chat_turn

    rows, tables, reasons = [], [], []
    team_run = ""
    dispatched = False
    registry_result = False
    private = group_match.requested(req.question)
    try:
        scopes = await asyncio.to_thread(prepare, req, request, connection)
        if scopes is None:
            return
        dispatched = True
        ctx = scopes[0]
        private = len(scopes) > 1 or bool(
            ctx.get("canvas_id") and ctx["canvas_id"] != req.canvas_id
        )
        if private or (
            req.work_mode != "agent" and workflow.complex_request(req.question)
        ):
            identity = ctx.get("identity")
            management = isinstance(identity, work_identities.Command)
            why = (
                "Private shared identities"
                if management
                else "Available matching fields"
                if identity == "fields"
                else "Matching groups across sources"
                if identity
                else "Independent source checks"
                if len(scopes) > 1
                else "Multi-step metric investigation"
            )
            yield _sse(
                "route",
                {
                    "depth": "deep",
                    "mode": "investigate",
                    "tier": "complex",
                    "body": "team",
                    "why": why,
                },
            )
            yield _sse(
                "status",
                {
                    "text": "Checking both scopes and your private identities…"
                    if management
                    else "Matching the question to approved measures…"
                },
            )
            async for frame in investigate(req, request, connection, scopes, _sse):
                if isinstance(frame, tuple):
                    headline, rows, tables, steps = frame
                    reasons = [why, *steps]
                    if identity != "fields" and not management:
                        reasons.append(
                            "Checked scope, definitions and execution plans before returning results."
                        )
                else:
                    yield frame
            if management:
                columns = ["Identity", "Field", "Status", "Source"]
                registry_result = True
            else:
                columns = (
                    ["Reading", "Field", "Type"]
                    if identity == "fields"
                    else ["Reading", "Value", "Unit"]
                )
                if len(scopes) > 1:
                    columns.append("Source")
                if len(rows[0]) > len(columns):
                    columns.append("Group")
                if isinstance(identity, group_match.Identity):
                    columns.append("Identity")
        elif req.work_mode == "agent":
            from pramanyx.agent import metric_agent

            yield _sse(
                "route",
                {
                    "depth": "deep",
                    "mode": "investigate",
                    "tier": "complex",
                    "body": "metric_agent",
                    "why": "Single approved metric investigation",
                },
            )
            yield _sse(
                "status",
                {"text": "Checking the metric and available dimensions…"},
            )
            selection = await asyncio.to_thread(metric_agent.select, req.question, ctx)
            yield _sse("status", {"text": "Verifying the approved metric…"})
            headline, columns, rows, tables = await asyncio.to_thread(
                metric_agent.read, selection, ctx
            )
            reasons = [
                "One approved metric",
                "Checked the selected fields and definition against the executed plan.",
            ]
        else:
            async for frame in run_team(req, ctx, _sse):
                if isinstance(frame, tuple):
                    headline, rows, tables, reasons, team_run = frame
                else:
                    yield frame
            columns = ["Reading", "Value", "Unit"][: len(rows[0])] if rows else []
    except (workflow.Hold, teams.team_inference.TeamInferenceUnavailable) as exc:
        headline = str(exc)
        columns = []
    except HTTPException as exc:
        if not dispatched and exc.status_code in (403, 404):
            headline = work_scopes.UNAVAILABLE
        else:
            headline = (
                exc.detail if isinstance(exc.detail, str) else "Access unavailable."
            )
        columns = []
    except Exception:
        logger.warning("Interactive analysis failed", exc_info=True)
        headline = "I couldn't verify that answer. Check the approved metrics and model access."
        columns = []
    if not rows and not registry_result:
        yield _sse(
            "guard_receipt",
            {
                "guard": "approved_measures",
                "action": "not_answered",
                "detail": headline,
            },
        )
    if rows or registry_result:
        yield _sse("analysis", {"intent": reasons[0], "steps": reasons[1:]})
        yield _sse("columns", {"columns": columns, "doors": []})
        yield _sse("rows", {"rows": rows})
        yield _sse("chart_type", {"chart_type": "table"})
        yield _sse("tables_used", {"tables": tables})
    else:
        yield _sse("mode", {"query_mode": "final_text"})
    yield _sse("headline", {"headline": headline})
    if private or req.work_context:
        # Never copy another scope's figures to a conversation stored under the first.
        yield _sse("done", {"inv_id": "", "has_receipt": False})
        return
    inv = await asyncio.to_thread(
        save_chat_turn,
        question=req.question,
        connection_id=connection,
        headline=headline,
        sql="",
        session_id=req.session_id or "",
        columns=columns,
        rows=rows,
        chart_type="table" if rows else "none",
        tables_used=tables,
        intent="Analyst" if req.work_mode == "agent" else "Agent team",
        approach=reasons,
        canvas_id=req.canvas_id,
        **({"team_run": team_run} if team_run else {}),
    )
    yield _sse("done", {"inv_id": inv, "has_receipt": False, **({"team_run": team_run} if team_run else {})})


async def run_team(req, ctx, _sse):
    why = (
        "Team requested"
        if req.work_mode == "teams"
        else "Independent approved metric readings"
    )
    yield _sse(
        "route",
        {
            "depth": "deep",
            "mode": "investigate",
            "tier": "complex",
            "body": "team",
            "why": why,
            "alternatives": ["quick", "deep"],
        },
    )
    launch = teams.Launch(
        goal=req.question,
        revision=ctx["revision"],
        model=ctx["model"],
        request_limit=7,
    )
    yield _sse("status", {"text": "Planning independent checks…"})
    run = await asyncio.to_thread(teams.plan, launch, ctx)
    if run["state"] == "planned":
        rid = run["id"]
        progress = ""
        yield _sse(
            "status",
            {"text": f"Checking {len(run['tasks'])} readings in parallel…"},
        )

        # Start and schedule as a unit, so cancellation cannot strand a worker slot.
        def execute():
            teams.claim(rid, ctx)
            teams.coordinate(ctx, rid)

        job = asyncio.create_task(asyncio.to_thread(execute))
        try:
            while not job.done():
                await asyncio.wait([job], timeout=2)
                if not job.done():
                    live = await asyncio.to_thread(teams.detail, rid, ctx)
                    label = (
                        "Combining verified readings…"
                        if live["lead"]["state"] == "running"
                        else "Reviewing the team’s readings…"
                        if live["review"]["state"] == "running"
                        else ""
                    )
                    if label and label != progress:
                        progress = label
                        yield _sse("status", {"text": label})
            await job
            run = await asyncio.to_thread(teams.detail, rid, ctx)
        finally:
            if not job.done():
                await asyncio.shield(asyncio.to_thread(teams.stop, rid, ctx))
    headline, rows, tables = present(run)
    reasons = [why]
    if rows:
        reasons.extend(
            f"{task['role']} · {row[0]}" for task, row in zip(run["tasks"], rows)
        )
        reasons.append(
            "Reviewed against the question and checked for distinct execution plans."
        )
    yield headline, rows, tables, reasons, run["id"] if rows and run["state"] == "complete" else ""


async def investigate(req, request, connection, scopes, sse):
    # Share the team budget. Each task gets a copy of the actor and policy context.
    from contextvars import copy_context

    if not teams._slots.acquire(blocking=False):
        raise workflow.Hold(
            "Two investigations are already running. Try again shortly."
        )
    try:
        expected = work_scopes.signature(scopes)

        def recheck():
            require_permission(Permission.ANALYSIS_RUN)(request)
            require_permission(Permission.RESOURCE_READ)(request)
            current = work_scopes.resolve(req, request, connection)
            if expected != work_scopes.signature(current):
                raise workflow.Hold(
                    "Source access or definitions changed. Ask again for a fresh result."
                )
            return current

        identity = scopes[0].get("identity")
        if isinstance(identity, work_identities.Command):

            def manage():
                return work_identities.apply(recheck(), identity)

            yield await asyncio.to_thread(manage)
            return
        if identity == "fields":
            await asyncio.to_thread(recheck)
            yield group_match.choices(scopes)
            return

        def assigned(stage, *args):
            # Acquire and release on the worker, including when the stream disconnects.
            with admission.assignment(scopes[0]["connection"]):
                return stage(*args)

        proposal, payload = await asyncio.to_thread(
            assigned, workflow.plan, req.question, scopes, req.work_context
        )
        yield sse("status", {"text": "Checking coverage, dates and filters…"})
        if payload is not None:
            await asyncio.to_thread(
                assigned, workflow.review, proposal, payload, scopes[0]["model"]
            )
        await asyncio.to_thread(recheck)
        yield sse(
            "status", {"text": f"Running {len(proposal.tasks)} approved readings…"}
        )
        items = workflow.index(scopes)
        loop = asyncio.get_running_loop()
        results = await asyncio.gather(
            *(
                loop.run_in_executor(
                    teams._workers,
                    copy_context().run,
                    workflow.execute,
                    t,
                    *items[t.key],
                    proposal.action == "match",
                )
                for t in proposal.tasks
            ),
            return_exceptions=True,
        )
        failures = [r for r in results if isinstance(r, BaseException)]
        if failures:
            logger.warning("Investigation withheld results: %s", [type(r).__name__ for r in failures])
            for message in (
                "The source did not return month boundaries.",
                "Cannot verify the grouping column.",
                "The executed plan does not match the approved reading.",
                "Metric access or definition changed during the read. Refresh the team plan.",
            ):
                if any(type(r) is ValueError and str(r) == message for r in failures):
                    raise workflow.Hold(message + " No partial results shown.")
            if all(isinstance(r, team_metrics.IncompleteGroups) for r in failures):
                raise workflow.Hold(
                    "A breakdown reached the source or 240-group limit. Narrow the dates or filters. No groups were matched."
                )
            if all(isinstance(r, team_metrics.NoObservations) for r in failures):
                raise workflow.Hold(
                    "No matching values for one or more measures. Try another period or filter."
                )
            if all(isinstance(r, NotCompiled) for r in failures):
                if any("not a date or timestamp" in str(r) for r in failures):
                    raise workflow.Hold(
                        "The approved time column isn’t typed as a date. Check the ontology before filtering by period."
                    )
                raise workflow.Hold(
                    "The approved definition cannot apply this grouping or period. Check its fields in Metrics."
                )
            raise workflow.Hold(
                "A reading could not be verified. Check the filters, dates and group sizes. No partial results shown."
            )
        if proposal.action == "match":
            yield sse(
                "status",
                {"text": "Verifying both sources and matching exact group values…"},
            )
        await asyncio.to_thread(recheck)
        yield workflow.render(proposal, scopes, results)
    finally:
        teams._slots.release()

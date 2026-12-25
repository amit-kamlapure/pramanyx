"""Request-private projections of existing schedules. Never register a second clock."""
import logging
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from urllib.parse import urlencode

from fastapi import HTTPException, Response


def _date(value):
    if not value:
        return ""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return str(value)


def _item(kind, sid, cid, name, path, cadence, enabled, *, due=None, last_at=None, outcome="", problem=False):
    state = "failed" if problem else "on" if enabled else "paused"
    return dict(kind="operation", category=kind, kind_words=kind, id=str(sid), connection_id=cid, name=name,
                state=state, state_words=("On" if enabled else "Paused") + (" · Needs attention" if problem else ""),
                said=cadence, timezone="UTC",
                next_run=_date(due) if enabled else "", last_run_at=_date(last_at), last_status=outcome or "",
                last_error="", goes_to=kind, origin="Your schedule", edit=path, edit_words="Review", enabled=enabled)


def _teams(request, scope):
    from pramanyx.routers import goal_teams as teams
    identity = teams.benchmark_history.access(request).scope
    with teams.storage() as db:
        for cid in scope.connections:
            owner = teams.digest([identity, cid])
            ids = db.execute("SELECT DISTINCT team_id FROM coworker_team_schedules WHERE owner=?", (owner,)).fetchall()
            if not ids:
                continue
            ctx = teams.access(cid, request, Response())
            visible = {r["id"]: r for r in teams.roster_list(db, ctx) if r["mine"]}
            for (tid,) in ids:
                team = visible.get(tid)
                if not team or not (s := team.get("schedule")):
                    continue
                yield _item("Department", s["id"], cid, team["name"], "/team?" + urlencode(dict(conn=cid, team=tid)),
                            f'Every {s["hours"]} h', s["enabled"], due=s["due"], last_at=s["last_at"],
                            outcome=s["outcome"], problem=s["outcome"] in {"failed", "missed", "blocked", "interrupted"})


def _production(request, scope):
    from pramanyx.evals import benchmark_history as history, continuous, store
    reader = history.access(request)
    with closing(store._connect()) as db:
        ids = db.execute(f"SELECT connection_id,agent_id FROM eval_production_schedule WHERE {history._WHERE}",
                         reader.scope).fetchall()
    for cid, aid in ids:
        if cid not in scope.connections or not (s := continuous.state(reader, cid, aid)):
            continue
        yield _item("Production evaluation", s["id"], cid, f"Evaluate {aid}",
                    "/?" + urlencode(dict(tab="evals", layer="suites", conn=cid, productionAgent=aid)),
                    f'Every {s["hours"]} h', s["enabled"], due=s["due"], last_at=s["last_at"],
                    outcome=s["outcome"], problem=bool(s["outcome"] and s["outcome"] != "Passed"))


def _watch(request, scope):
    from pramanyx.evals.enterprise import lab
    owner = lab.access(request, Response())
    with lab.connection() as db:
        watch = lab.watch(db, owner)
    if watch:
        yield _item("Enterprise evaluation", "watch", "", "Evaluate new runs", "/?tab=evals&layer=enterprise",
                    f'On new runs · {watch["remaining"]} left until {_date(watch["until_time"])}', True)


def _refresh(request, scope):
    from pramanyx.routers import fabric as reviews
    owner = reviews.review_session(request, Response())
    with reviews.fabric.journal() as db:
        ids = db.execute("SELECT DISTINCT object_id FROM fabric_refresh WHERE owner=?", (owner,)).fetchall()
    for (key,) in ids:
        try:
            events = reviews._events(request, owner, key)
        except HTTPException as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "Review history unavailable for this refresh")
            continue
        sources = {e["source"]["conn_id"] for e in events if e.get("source", {}).get("conn_id")}
        if not sources.issubset(scope.connections):
            continue
        for token, s in reviews.fabric_refresh.status(owner, key).items():
            sid = sha256(f"{key}:{token}".encode()).hexdigest()[:24]
            cid = next(iter(sorted(sources)), "")
            yield _item("Fabric refresh", sid, cid, events[0]["name"], "/?" + urlencode(dict(tab="catalog", conn=cid, fabricReview=key)),
                        "Last fresh " + (_date(s["succeeded"]) or "unknown"), s["enabled"], due=s["due"],
                        last_at=s["checked"], outcome="Refresh failed" if s["error"] else "",
                        problem=bool(s["error"] and not s["enabled"]))


def _pipelines(request, scope):
    from pramanyx.pipeline import incremental as pipeline
    for cid in scope.connections:
        try:
            owner = pipeline._owner(request, cid)
            saved = pipeline.pipelines(cid, owner)
        except HTTPException as exc:
            if exc.status_code not in (403, 404):
                raise
            continue
        if not saved:
            continue
        with pipeline._store() as db:
            clocks = {run["id"]: pipeline.runner.status(db, owner, run["id"]) for run in saved}
        for run in saved:
            clock = clocks[run["id"]]
            if not clock["generation"]:
                continue
            seconds = clock.get("poll_seconds")
            cadence = f"Stream · every {seconds} s" if seconds else f'Every {clock["minutes"]} min'
            checkpoint = run.get("cursor")
            point = f'Batch {run["batches"]}' + (f" · checkpoint {checkpoint}" if checkpoint is not None else "")
            yield _item("Pipeline", run["id"], cid, run["name"],
                        "/pipelines?" + urlencode(dict(conn=cid, view="ingest", pipeline=run["id"])),
                        cadence, clock["enabled"], due=clock.get("due"), last_at=clock.get("checked"),
                        outcome=f'{run["status"]} · {point}', problem=bool(clock.get("error") and not clock["enabled"]))


def inventory(request, scope):
    from pramanyx.routers.profiles import allowed_tools
    from pramanyx.workspace.context import current_workspace_id
    from pramanyx.rbac.agent_gate import is_agent_request
    from pramanyx.security.service_principals import headers_present

    from pramanyx.rbac.deps import require_permission
    from pramanyx.rbac.permissions import Permission
    try:
        require_permission(Permission.RESOURCE_READ)(request)
        require_permission(Permission.ANALYSIS_RUN)(request)
    except HTTPException:
        return [], []
    workspace = current_workspace_id()
    if (scope.workspace_id and scope.workspace_id != workspace) or is_agent_request(request) or headers_present(request):
        return [], []
    tools = allowed_tools(request, workspace)
    records, missing = [], []
    if "schedules" in tools:
        for tool, label, read in (("conversations", "Department", _teams), ("evals", "Production checks", _production),
                                  ("evals", "Enterprise watches", _watch), ("catalog", "Fabric refresh", _refresh),
                                  ("catalog", "Pipelines", _pipelines)):
            if tool not in tools:
                continue
            try:
                for item in read(request, scope):
                    records.append(dict(item, connection_name=scope.connections.get(item["connection_id"], "")))
            except HTTPException as exc:
                if exc.status_code not in (401, 403, 404):
                    missing.append(label)
            except Exception:
                logging.getLogger(__name__).warning("Unable to read %s", label, exc_info=True)
                missing.append(label)
    return records, missing


def incidents(request, scope):
    from pramanyx.record.needs_you_pages import row
    results = []
    for item in inventory(request, scope)[0]:
        if item["state"] != "failed":
            continue
        sid = item["id"]
        key = f'operation:{item["category"]}:{sid}:{item["last_run_at"]}'
        task = row("operation", sid, item["name"], tab="schedules", conn=item["connection_id"], id=sid,
                   connection_id=item["connection_id"], since=item["last_run_at"] or None,
                   detail=item["category"] + " · " + item["last_status"])
        results.append(dict(task, lane="alerts", key=key, connection_name=item["connection_name"]))
    return results

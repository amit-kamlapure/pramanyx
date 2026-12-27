"""Custom apps' doors (Arc CA; docs/CUSTOM_APPS_ARC_2026-12-02.md).

- ``GET  /apps/host``: what a host puts around a page — the `Pramanyx` SDK and the frame's content policy. One SDK, for the
  web app and the test alike.
- ``POST /apps/call``: one call a page made, answered as the person reading it (`apps/calls.py`). Behind the object
  doors' own dependencies, so a page reads through the same row policies a person's own query does.
- ``PUT  /apps/custom/{app_id}``: keep a custom app — its page, its name, its prompt — as the next version in the Apps area's one
  store (`dashboards/versions.keep_app`). Reading it, publishing it and retiring it go through the dashboards' doors.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from pramanyx.ontology.security import acting_agent_from_request
from pramanyx.ontology.security_sql import object_door_from_request
from pramanyx.routers.ontology import refuse_organisation_scope
from pramanyx.security.authz import connection_owner_guard

router = APIRouter(tags=["apps"], dependencies=[Depends(refuse_organisation_scope), Depends(connection_owner_guard),
                                                Depends(object_door_from_request), Depends(acting_agent_from_request)])

_STATUS_CODE = {"refused": 422, "not_checked": 503, "failed": 500}


@router.get("/apps/host")
def apps_host() -> dict:
    """The SDK a host injects into every custom app's frame, and the content policy the frame runs under."""
    from pramanyx.apps import page, sdk
    return {"sdk": sdk.source(), "web": sdk.web_source(), "policy": page.content_policy(), "sandbox": "allow-scripts"}


@router.get("/apps/catalog")
def apps_catalog(connection_id: str, schema_name: Optional[str] = None) -> dict:
    """What a model writing a custom app reads first: the page's contract (how to ask the platform, the rules a page is held
    to, how to work) and what this connection offers — entities, properties, links, segments, governed metrics. One text
    for both builders: the in-app box hands it to the platform's model, the Coworker reads it through `app_catalog`."""
    from datetime import date

    from pramanyx.apps.build import SYSTEM, catalog_words
    return {"contract": SYSTEM, "catalog": catalog_words(connection_id, schema_name), "today": date.today().isoformat()}


class CallBody(BaseModel):
    connection_id: str
    schema_name: Optional[str] = None
    op: str
    args: dict = Field(default_factory=dict)


@router.post("/apps/call")
def apps_call(body: CallBody) -> dict:
    """Answer one call a page made: ``{"ok": true, "result"}`` or ``{"ok": false, "error"}`` — a page is never sent an
    HTTP error for a call it got wrong, it is told what was wrong."""
    from pramanyx.apps.calls import dispatch
    return dispatch(body.connection_id, body.op, body.args, schema_name=body.schema_name)


class KeepAppBody(BaseModel):
    connection_id: str
    html: str
    title: str
    description: str = ""
    prompt: str = ""
    built_by: dict[str, Any] = Field(default_factory=dict)
    note: str = ""


@router.put("/apps/custom/{app_id}")
def keep_custom_app(request: Request, app_id: str, body: KeepAppBody) -> dict:
    """Keep a custom app's page as the next version, or say why not. A test's verdict is never taken from a caller: the
    platform's own test writes it."""
    from pramanyx.dashboards.home import Home, person_of, valid_id
    if not valid_id(app_id):
        raise HTTPException(status_code=422, detail="An app's id is lowercase letters, digits and dashes, at most 48.")
    from pramanyx.apps import page
    home = Home(body.connection_id, person_of(request), app_id)
    app = {"html": body.html, "title": body.title, "description": body.description, "prompt": body.prompt,
           "built_by": body.built_by}
    seen = page.read(body.html)
    if not seen.accepted:                      # refused by reading: no browser is opened for a page that cannot be kept
        raise HTTPException(status_code=422, detail={"status": "refused", "sentences": list(seen.refused)})
    return _kept(request, home, {**app, "test": _test(body.connection_id, body.html)}, source="a custom app written",
                 note=body.note)


class EditsBody(BaseModel):
    connection_id: str
    #: What a person changed by hand in Edit (`pramanyx/apps/edits.py`): queries, charts, settings, added parts.
    edits: dict
    note: str = ""


@router.post("/apps/custom/{app_id}/edits")
def keep_app_edits(request: Request, app_id: str, body: EditsBody) -> dict:
    """Keep what a person changed by hand in Edit as the app's next version — laid over its page as it stands, read,
    tested as the person keeping it, and kept only when it passes. A change that fails is said, with what failed, and
    nothing is kept: the version before stands."""
    from pramanyx.apps import edits, page
    from pramanyx.dashboards import versions
    from pramanyx.dashboards.home import Home, person_of
    home = Home(body.connection_id, person_of(request), app_id)
    kept = versions.latest(home)
    if kept is None or kept.get("kind") != versions.CUSTOM_APP or kept.get("retired") or not (kept.get("app") or {}).get("html"):
        raise HTTPException(status_code=404, detail="No such custom app")
    said = edits.check(body.edits)
    if said:
        raise HTTPException(status_code=422, detail={"status": "refused", "sentences": said})
    app = {k: v for k, v in kept["app"].items() if k in versions.APP_FIELDS}
    html = edits.with_edits(app["html"], body.edits)
    if html == app["html"]:
        raise HTTPException(status_code=409, detail={"status": "unchanged", "sentences": ["Nothing was changed."]})
    seen = page.read(html)
    if not seen.accepted:
        raise HTTPException(status_code=422, detail={"status": "refused", "sentences": list(seen.refused)})
    verdict = _test(body.connection_id, html)
    if verdict.get("status") != "passed":
        raise HTTPException(status_code=422, detail={"status": "failed", "sentences": [
            "The page with these changes did not pass its test, so nothing was kept."], "findings": verdict.get("findings") or []})
    return _kept(request, home, {**app, "html": html, "test": verdict}, source="edited by hand",
                 note=body.note or "changed by hand in Edit")


@router.get("/apps/custom/{app_id}/release")
def app_release(request: Request, response: Response, app_id: str, connection_id: str, version: int,
                compare_version: Optional[int] = None) -> dict:
    """Inspect the saved app against an earlier publication in the caller's own history."""
    from pramanyx.apps.release import changes, sheet_check
    from pramanyx.dashboards import versions
    from pramanyx.dashboards.home import Home, person_of, valid_id
    from pramanyx.metastore.sync import require_visible
    from pramanyx.security.authz import acting_person, get_principal

    response.headers["Cache-Control"] = "private, no-store"
    if not connection_id or not valid_id(app_id):
        raise HTTPException(404, "No such custom app")
    require_visible(connection_id)
    home = Home(connection_id, person_of(request), app_id)
    kept = versions.latest(home)
    if not kept or kept["kind"] != versions.CUSTOM_APP or kept["retired"] or not kept.get("app"):
        raise HTTPException(404, "No such custom app")
    if kept["version"] != version:
        raise HTTPException(409, "The app changed. Read it again before comparing versions.")
    actor = acting_person(get_principal(request))
    earlier = None
    if compare_version is not None:
        earlier = versions.version(home, compare_version)
        if (not earlier or compare_version >= version or earlier["kind"] != versions.CUSTOM_APP
                or earlier["state"] != "published" or not earlier.get("app")):
            raise HTTPException(404, "No such earlier publication")
    return {
        "owner": kept["publication_owner"] or versions.publication_owner(home.owner, ""),
        "version": version,
        "published_version": kept["published_version"],
        "sheet": sheet_check(kept["app"]["html"], actor=actor, person=home.owner),
        "comparison": {
            "version": compare_version,
            "sheet": sheet_check(earlier["app"]["html"], actor=actor),
            "changes": changes(earlier, kept),
        } if earlier else None,
    }


class TestBody(BaseModel):
    connection_id: str


@router.post("/apps/custom/{app_id}/test")
def test_custom_app(request: Request, app_id: str, body: TestBody) -> dict:
    """Test the app's page as it stands, as the person asking, and keep the verdict with it."""
    from pramanyx.dashboards import versions
    from pramanyx.dashboards.home import Home, person_of
    home = Home(body.connection_id, person_of(request), app_id)
    kept = versions.latest(home)
    if kept is None or kept.get("kind") != versions.CUSTOM_APP or kept.get("retired") or not kept.get("app"):
        raise HTTPException(status_code=404, detail="No such custom app")
    app = {k: v for k, v in kept["app"].items() if k in versions.APP_FIELDS}
    return _kept(request, home, {**app, "test": _test(body.connection_id, app.get("html") or "")}, source="tested")


def _test(connection_id: str, html: str) -> dict:
    from pramanyx.apps import test
    return test.run(connection_id, html)


def _kept(request: Request, home, app: dict, *, source: str, note: str = "") -> dict:
    from pramanyx.dashboards import versions
    from pramanyx.security.authz import acting_person, caller, get_principal
    # who approves a version, as the dashboards' doors say it: the person signed in, else the one the request acts for
    approved_by = acting_person(get_principal(request)) or f"user:{caller()}"
    kept = versions.keep_app(home, app, approved_by=approved_by, source=source, note=note)
    code = _STATUS_CODE.get(kept.status)
    if code:
        raise HTTPException(status_code=code, detail=kept.as_dict())
    latest = (versions.latest(home) or {}).get("app") or {}
    test = app.get("test")
    return {**kept.as_dict(), **home.as_params(), "app": {k: v for k, v in latest.items() if k != "html"},
            # the test's picture is the keeper's preview (`previews.py`), not part of the answer
            "test": {k: v for k, v in test.items() if k != "preview"} if isinstance(test, dict) else test}


class BuildBody(BaseModel):
    connection_id: str
    prompt: str
    #: An app to change: its page is handed to the model with the words. Empty for a new app.
    app_id: str = ""
    #: One block of it the change is about, by its data-pramanyx-block id (picked in Inspect's Structure).
    target: str = ""
    schema_name: Optional[str] = None


@router.post("/apps/custom/build/stream")
def build_custom_app(request: Request, body: BuildBody):
    """⚑ Spends model calls. A custom app written whole by the platform's model from the person's words — or a change to one,
    of the app or one block of it — each page it writes tested in a headless browser and kept as a draft with its verdict,
    told as it happens. The build is the person's until it is done or they stop it: leaving the page stops the telling, not
    the build (`apps/running.py`). A second ask while one runs on the same app joins it."""
    from fastapi.responses import StreamingResponse

    from pramanyx.apps import running
    from pramanyx.apps.build import build
    from pramanyx.dashboards.home import person_of, valid_id
    from pramanyx.security.authz import acting_person, caller, get_principal
    if body.app_id and not valid_id(body.app_id):
        raise HTTPException(status_code=422, detail="An app's id is lowercase letters, digits and dashes, at most 48.")
    owner = person_of(request)
    approved_by = acting_person(get_principal(request)) or f"user:{caller()}"
    # the model writes the whole page in the platform's house, and a change is asked for in words, of the app or one
    # block of it (the user, 2026-12-02, after anfra: the model composes; the platform governs and tests)
    b = running.start(body.connection_id, owner, body.app_id, body.target,
                      lambda hear, stop: build(body.connection_id, owner, body.prompt, approved_by=approved_by,
                                               app_id=body.app_id or None, schema=body.schema_name, hear=hear, stop=stop,
                                               target=body.target))
    return StreamingResponse(running.told(b), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/apps/custom/{app_id}/building")
def app_building(request: Request, app_id: str, connection_id: str) -> dict:
    """Whether this app is being written or changed now — its build, the frames so far — or how the last build ended."""
    from pramanyx.apps import running
    from pramanyx.dashboards.home import person_of
    return running.said_now(running.of_app(connection_id, person_of(request), app_id))


@router.get("/apps/custom/build/{build_id}/stream")
def follow_build(build_id: str, since: int = 0):
    """Follow a build already running — a page that came back picks up where it is."""
    from fastapi.responses import StreamingResponse

    from pramanyx.apps import running
    b = running.get(build_id)
    if b is None:
        raise HTTPException(status_code=404, detail="No such build, or it ended a while ago.")
    return StreamingResponse(running.told(b, since=since), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/apps/custom/build/{build_id}/stop")
def stop_build(build_id: str) -> dict:
    """Stop a build at its next step, at the person's word. What was kept stays as it was kept."""
    from pramanyx.apps import running
    b = running.get(build_id)
    if b is None:
        raise HTTPException(status_code=404, detail="No such build.")
    return {"stopped": running.stop(b)}


class LineageBody(BaseModel):
    connection_id: str
    schema_name: Optional[str] = None
    #: each call as the page made it: {name, op, args}
    calls: list[dict] = Field(default_factory=list)


@router.post("/apps/lineage")
def apps_lineage(body: LineageBody) -> dict:
    """Inspect's Lineage for the calls a custom app's page made: each governed metric's own definition, and every path a
    call names walked across the ontology's links to the table and column it is read from."""
    from pramanyx.apps.lineage import lineage_for
    return {"lineage": lineage_for(body.connection_id, body.calls, schema=body.schema_name)}



@router.post("/apps/compose")
def compose_app(request: Request, body: BuildBody) -> dict:
    """⚑ Spends model calls. The same builder as the Apps area's New app, answered once it is done — the Coworker's door
    (`app_build`): the page written whole in the platform's house, tested before it is kept, changed later by asking."""
    from pramanyx.apps.build import build
    from pramanyx.dashboards.home import person_of, valid_id
    from pramanyx.security.authz import acting_person, caller, get_principal
    if body.app_id and not valid_id(body.app_id):
        raise HTTPException(status_code=422, detail="An app's id is lowercase letters, digits and dashes, at most 48.")
    return build(body.connection_id, person_of(request), body.prompt, schema=body.schema_name,
                 approved_by=acting_person(get_principal(request)) or f"user:{caller()}", app_id=body.app_id or None,
                 target=body.target, door="the Coworker")

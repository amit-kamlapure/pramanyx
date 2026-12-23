"""One personal installation per review. Its observation *is* the grant receipt.

The manifest and source observation share a single encrypted journal append,
including on upgrade. Fabric withdrawal closes both doors and all revisions.
"""

from uuid import uuid4

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pramanyx.connectors import bundles, extensions
from pramanyx.connectors.extensions import ConnectorManifest, parse_manifest, releases
from pramanyx.db.admission import reserve
from pramanyx.db.registry import get_conn_type
from pramanyx.pipeline import fabric
from pramanyx.rbac.deps import gate_permission, require_permission
from pramanyx.rbac.permissions import Permission
from pramanyx.routers import fabric as reviews
from pramanyx.secretvault import vault_cipher
from pramanyx.security.authz import caller, connection_owner_guard
from pramanyx.workspace.context import current_workspace_id

router = APIRouter(
    prefix="/marketplace",
    tags=["Connector marketplace"],
    dependencies=[
        Depends(connection_owner_guard),
        gate_permission(Permission.RESOURCE_READ),
        gate_permission(Permission.ANALYSIS_RUN),
    ],
)
_WRITE = gate_permission(Permission.RESOURCE_WRITE)


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document: str = Field(min_length=1, max_length=8192)

    def parse(self):
        try:
            return parse_manifest(self.document)
        except ValidationError as exc:
            error = exc.errors()[0]
            label = ".".join(map(str, error["loc"])) or "Manifest"
            raise HTTPException(422, f"{label} · {error['msg']}") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None


class Grant(Document):
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    revision: int = Field(strict=True, ge=0)
    conn_id: str = Field(min_length=1, max_length=80)
    external_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=90)


class Revocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(strict=True, ge=1)


def _current(events, revision):
    if not events or "connector" not in events[0]:
        raise HTTPException(404, "Installation unavailable.")
    if events[-1]["kind"] == "Withdrawn":
        raise HTTPException(410, "Installation revoked.")
    if len(events) != revision:
        raise HTTPException(409, "Review changed. Reload before continuing.")


def _summary(key, events):
    first = events[0]
    return dict(
        id=key,
        name=first["name"],
        revision=len(events),
        conn_id=first["source"]["conn_id"],
        external_id=first["source"]["external_id"],
        approval=first.get("administrator"),
        bundle=bundles.status(events) if "bundle" in first else None,
        grants=[
            dict(
                manifest=e["connector"], revision=e["revision"], received=e["received"]
            )
            for e in events
            if "connector" in e
        ],
    )


@router.get("")
def catalog(request: Request, owner: str = Depends(reviews.review_session)) -> dict:
    with fabric.journal() as db:
        ids = db.execute(
            "SELECT object_id FROM fabric_events WHERE owner=? AND revision=1 AND object_id LIKE 'ext-%'",
            (owner,),
        ).fetchall()
    installed, withheld = [], []
    for (key,) in ids:
        events = fabric.history(owner, key)
        if not events or events[-1]["kind"] == "Withdrawn":
            continue
        try:
            events = reviews._events(request, owner, key)
        except HTTPException as exc:
            if exc.status_code != 410:
                withheld.append(dict(id=key, revision=len(events)))
            continue
        installed.append(_summary(key, events))
    installed.sort(key=lambda row: row["grants"][-1]["received"], reverse=True)
    try:
        _admin(request)
        admin = True
    except HTTPException:
        admin = False
    return dict(
        installed=installed, withheld=withheld, releases=releases(), admin=admin
    )


@router.post("/inspect")
def inspect_manifest(body: Document, owner: str = Depends(reviews.review_session)) -> dict:
    manifest = body.parse()
    return dict(manifest=manifest, fingerprint=manifest.fingerprint)


@router.post("/installations/{key}", dependencies=[_WRITE, Depends(reserve)])
def install(
    key: str, body: Grant, request: Request, owner: str = Depends(reviews.review_session)
) -> dict:
    manifest = body.parse()
    if manifest.package.startswith("generated-"):
        raise HTTPException(
            403,
            "Generated connectors require isolated tests and administrator approval.",
        )
    if manifest.fingerprint != body.fingerprint:
        raise HTTPException(409, "Manifest changed. Inspect it again.")
    events = []
    if key == "new":
        if body.revision or not body.name.strip():
            raise HTTPException(422, "Name the new review and start at revision zero.")
        key = "ext-" + uuid4().hex
    else:
        events = reviews._events(request, owner, key)
        _current(events, body.revision)
        first = events[0]
        if first.get("administrator"):
            raise HTTPException(409, "Test a new installation for a different mapping.")
        source = first["source"]
        if (body.conn_id, body.external_id, body.name) != (
            source["conn_id"],
            source["external_id"],
            first["name"],
        ):
            raise HTTPException(409, "Keep the installed record and connection.")
        try:
            manifest.check_upgrade(
                [
                    ConnectorManifest.model_validate(e["connector"])
                    for e in events
                    if "connector" in e
                ]
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    change = reviews.Change(
        op="observe",
        revision=body.revision,
        conn_id=body.conn_id,
        table=manifest.table,
        key=manifest.key,
        column=manifest.column,
        field=manifest.field,
        external_id=body.external_id,
    )
    if (
        not change.external_id
        or change.conn_id != body.conn_id
        or change.external_id != body.external_id
    ):
        raise HTTPException(422, "Use an exact record ID and connection.")
    reviews.pipeline_scope(body.conn_id, reviews.get_principal(request), fabric=True)
    if get_conn_type(body.conn_id) != manifest.engine:
        raise HTTPException(422, "Select a connection matching this engine.")
    event = reviews._snapshot(request, events, change)
    if event["kind"] == "Held":
        raise HTTPException(409, event["issue"] + " Installation unchanged.")
    if events and event["source"]["record"] != events[0]["source"]["record"]:
        raise HTTPException(409, "Source changed. Review the connection.")
    event["connector"] = manifest.model_dump()
    if not events:
        event.update(name=body.name.strip(), object_type=manifest.object_type)
    return _summary(key, fabric.append(owner, key, events, event, caller()))


@router.post("/installations/{key}/revoke", dependencies=[_WRITE])
def revoke(key: str, body: Revocation, owner: str = Depends(reviews.review_session)) -> dict:
    # A lost field grant must not prevent its owner from closing the review.
    events = fabric.history(owner, key)
    _current(events, body.revision)
    fabric.append(owner, key, events, {"kind": "Withdrawn"}, caller())
    return {"revoked": True}


_admin = require_permission(Permission.ADMIN_MANAGE_ORG)


class Goal(bundles.Definition):
    conn_id: str = Field(min_length=1, max_length=80)
    table: str = Field(min_length=1, max_length=200)
    subject: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9 -]{0,49}$")
    field: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9 -]{0,79}$")


@router.post("/generate", dependencies=[_WRITE, Depends(reserve)])
def generate(
    body: Goal, request: Request, owner: str = Depends(reviews.review_session)
) -> dict:
    return _proposal(body, request)


def _proposal(body, request):
    conn = body.conn_id
    scope = reviews.pipeline_scope(conn, reviews.get_principal(request), fabric=True)
    with reviews.open_source(conn) as db:
        columns = reviews.visible_columns(db, conn, body.table)
    visible = [
        name
        for name in columns
        if reviews.SOURCE_IDENTIFIER.fullmatch(name)
        and reviews.source_visible(conn, dict(table=body.table, key=name, measure=name))
    ]
    try:
        m = extensions.propose(
            get_conn_type(conn), body.table, visible, body.subject, body.field
        )
    except ValidationError:
        raise HTTPException(
            422, "Use short ASCII schema, table and column names."
        ) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    reviews._check(
        request,
        dict(conn_id=conn, table=m.table, key=m.key, measure=m.column, scope=scope),
    )
    return dict(
        manifest=m,
        fingerprint=m.fingerprint,
        columns=len(visible),
        types=[columns[m.key], columns[m.column]],
    )


class PackageDocument(bundles.Definition):
    document: str = Field(min_length=1, max_length=16384)

    def package(self):
        try:
            package = bundles.parse(self.document)
            checks = package.evaluate()
        except ValueError:
            raise HTTPException(
                422,
                "Invalid package. Use a Fabric review with both review and clear cases.",
            ) from None
        if not all(c["passed"] for c in checks):
            raise HTTPException(
                422, "Evaluation failed. Check the rule and expected decisions."
            )
        return package


@router.post("/packages/inspect")
def inspect_package(
    body: PackageDocument, owner: str = Depends(reviews.review_session)
) -> dict:
    package = body.package()
    return dict(
        package=package, fingerprint=package.fingerprint, evaluation=package.evaluate()
    )


class Recipe(bundles.Definition):
    revision: int = Field(ge=1)
    equals: str = Field(min_length=1, max_length=100)
    clear: str = Field(min_length=1, max_length=100)
    app: bundles.ReviewApp


@router.post(
    "/packages/{key}/export", dependencies=[gate_permission(Permission.RESOURCE_EXPORT)]
)
def export_package(
    key: str, body: Recipe, request: Request, owner: str = Depends(reviews.review_session)
) -> dict:
    events = reviews._events(request, owner, key)
    _current(events, body.revision)
    connector = next(e["connector"] for e in reversed(events) if "connector" in e)
    package = bundles.Bundle(
        format="fabric-review/1",
        connector=connector,
        equals=body.equals,
        app=body.app,
        workflow="reread-compare-inbox",
        evaluation=[
            bundles.Case(value=body.equals, review=True),
            bundles.Case(value=body.clear, review=False),
        ],
    )
    return inspect_package(PackageDocument(document=package.model_dump_json()), owner)


class Trial(PackageDocument):
    conn_id: str = Field(min_length=1, max_length=80)
    external_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=90)
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    portable: bool

    def read(self, request):
        if not current_workspace_id():
            raise HTTPException(403, "Select a workspace first.")
        package = self.package() if self.portable else None
        if package:
            manifest = package.connector
        else:
            if len(self.document) > 8192:
                raise HTTPException(422, "Manifest exceeds 8192 characters.")
            manifest = Document(document=self.document).parse()
            if not manifest.package.startswith("generated-"):
                raise HTTPException(422, "Choose a generated mapping.")
            goal = Goal(
                conn_id=self.conn_id,
                table=manifest.table,
                subject=manifest.object_type,
                field=manifest.field,
            )
            if _proposal(goal, request)["manifest"] != manifest:
                raise HTTPException(409, "The mapping changed. Generate it again.")
        if (package or manifest).fingerprint != self.fingerprint:
            raise HTTPException(409, "Definition changed. Inspect it again.")
        reviews.pipeline_scope(
            self.conn_id, reviews.get_principal(request), fabric=True
        )
        if get_conn_type(self.conn_id) != manifest.engine:
            raise HTTPException(422, "Select a connection matching this engine.")
        change = reviews.Change(
            op="observe",
            revision=0,
            conn_id=self.conn_id,
            table=manifest.table,
            key=manifest.key,
            column=manifest.column,
            field=manifest.field,
            external_id=self.external_id,
        )
        event = reviews._snapshot(request, [], change)
        if event["kind"] != "Observed":
            raise HTTPException(409, event["issue"] + " No access granted.")
        return package, manifest, event

    def binding(self, owner):
        return reviews.source_digest(
            [
                "marketplace-trial/v1",
                owner,
                current_workspace_id(),
                self.fingerprint,
                self.portable,
                self.name,
                self.conn_id,
                self.external_id,
            ]
        )


class Approval(Trial):
    ticket: str = Field(min_length=1, max_length=1024)
    confirm: bool


@router.post("/test", dependencies=[_WRITE, Depends(reserve)])
def trial(
    body: Trial, request: Request, owner: str = Depends(reviews.review_session)
) -> dict:
    _, manifest, first = body.read(request)
    _, _, second = body.read(request)
    try:
        checks = extensions.test_mapping(manifest, first, second)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    token = uuid4().hex + body.binding(owner) + first["signature"]
    return dict(
        ticket=vault_cipher().encrypt(token.encode()).decode(),
        schema=first["schema"],
        checks=checks,
    )


@router.post("/approve", dependencies=[_WRITE, Depends(_admin), Depends(reserve)])
def approve(
    body: Approval, request: Request, owner: str = Depends(reviews.review_session)
) -> dict:
    if not body.confirm:
        raise HTTPException(422, "Confirm the new grant.")
    try:
        token = vault_cipher().decrypt(body.ticket.encode(), ttl=600).decode()
    except (InvalidToken, UnicodeError):
        raise HTTPException(409, "Test missing or expired. Run it again.") from None
    if len(token) != 160 or token[32:96] != body.binding(owner):
        raise HTTPException(409, "Grant changed. Run the tests again.")
    package, manifest, event = body.read(request)
    if token[96:] != event["signature"]:
        raise HTTPException(409, "Grant or source changed. Run the tests again.")
    key = "ext-" + token[:32]
    event.update(
        name=body.name,
        object_type=manifest.object_type,
        connector=manifest.model_dump(),
        administrator=caller(),
        tested=body.fingerprint,
    )
    if package:
        events = bundles.activate(owner, key, event, package, caller())
    else:
        events = fabric.append(owner, key, [], event, caller())
    return _summary(key, events)


class WorkflowRun(Revocation):
    conn_id: str = Field(min_length=1, max_length=80)


@router.post("/packages/{key}/run", dependencies=[_WRITE, Depends(reserve)])
def run_package(
    key: str,
    body: WorkflowRun,
    request: Request,
    owner: str = Depends(reviews.review_session),
) -> dict:
    events = reviews._events(request, owner, key)
    _current(events, body.revision)
    first = events[0]
    if body.conn_id != first["source"]["conn_id"]:
        raise HTTPException(409, "Choose the granted connection.")
    if "bundle" not in first or not bundles.status(events)["intact"]:
        raise HTTPException(409, "Review changed. Check the package and reinstall.")
    event = reviews._change(
        request,
        events,
        reviews.Change(
            op="refresh",
            revision=body.revision,
            record=first["token"],
            conn_id=first["source"]["conn_id"],
        ),
    )
    event["workflow_run"] = True
    return _summary(key, fabric.append(owner, key, events, event, caller()))

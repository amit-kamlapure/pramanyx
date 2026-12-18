"""Private, resumable evaluation queues. Every batch requires a fresh authenticated UI request."""

from __future__ import annotations

import json
import time
import uuid
from collections import defaultdict
from contextlib import closing, contextmanager
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from pramanyx.evals import benchmark_history, store
from pramanyx.rbac import Permission
from pramanyx.rbac.deps import gate_permission

from pramanyx.security.authz import require_identity_enabled
from pramanyx.orgsettings.allows import allows
from . import engine as e
from . import provider, replay

router = APIRouter(prefix="/evals/enterprise")
WRITE = [gate_permission(Permission.RESOURCE_WRITE)]


def access(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    if provider.personal(provider.model()):
        from pramanyx.security.exposure import on_this_machine

        if not request.client or not on_this_machine(request.client.host):
            raise HTTPException(403, "Local evaluation requires a loopback client.")
    return e.digest(benchmark_history.access(request).scope)


@contextmanager
def connection():
    with closing(store._connect()) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS enterprise_runs (
          owner TEXT NOT NULL, id TEXT PRIMARY KEY, started DOUBLE PRECISION NOT NULL,
          state TEXT NOT NULL, meta TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS enterprise_work (
          owner TEXT NOT NULL, run TEXT NOT NULL, id TEXT PRIMARY KEY, batch TEXT NOT NULL,
          lease TEXT NOT NULL DEFAULT '', claimed DOUBLE PRECISION NOT NULL DEFAULT 0,
          result TEXT, usage TEXT)""")
        db.execute(
            "CREATE INDEX IF NOT EXISTS enterprise_work_run ON enterprise_work(owner, run)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS enterprise_watch (
           owner TEXT PRIMARY KEY, until_time DOUBLE PRECISION NOT NULL, model TEXT NOT NULL,
           fingerprint TEXT NOT NULL, remaining INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS enterprise_review (
           owner TEXT NOT NULL, run TEXT NOT NULL, trial TEXT NOT NULL, verdict TEXT NOT NULL,
           PRIMARY KEY(owner,run,trial))""")
        db.execute("""CREATE TABLE IF NOT EXISTS enterprise_local_watch (
           owner TEXT PRIMARY KEY, org TEXT NOT NULL, workspace TEXT NOT NULL)""")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS enterprise_one_run
            ON enterprise_runs(owner) WHERE state='running'""")
        db.commit()
        yield db
        db.commit()


def current(db, owner, run=""):
    stmt = "SELECT * FROM enterprise_runs WHERE owner=?"
    if run:
        row = db.execute(stmt + " AND id=?", (owner, run)).fetchone()
        if not row:
            raise HTTPException(404, "Unknown evaluation")
    else:
        row = db.execute(stmt + " ORDER BY started DESC LIMIT 1", (owner,)).fetchone()
    return dict(row) if row else None


def report(db, owner, row, details=False):
    run = row["id"]
    meta = json.loads(row["meta"])
    trials, calls = [], []
    for result, usage in db.execute(
        "SELECT result,usage FROM enterprise_work WHERE owner=? AND run=? "
        "AND result IS NOT NULL",
        (owner, run),
    ):
        trials.extend(json.loads(result))
        calls.extend(json.loads(usage))
    reviews = dict(
        db.execute(
            "SELECT trial,verdict FROM enterprise_review WHERE owner=? AND run=?",
            (owner, run),
        ).fetchall()
    )
    answers = defaultdict(set)
    for x in trials:
        answers[x["key"]].add(
            e.digest([x["outcome"], [(z["tool"], z["value"]) for z in x["evidence"]]])
        )
        x["review"] = reviews.get(x["id"])
    metrics = {}
    for label, threshold in e.TARGETS.items():
        values = (
            [len(v) == 1 for v in answers.values()]
            if label == "Consistency"
            and meta["mode"] in ("Full", "Department")
            and row["state"] == "complete"
            else [x["checks"][label] for x in trials if label in x["checks"]]
        )
        good = sum(values)
        metrics[label] = dict(
            passed=good,
            total=len(values),
            target=threshold,
            met=bool(values) and good * 100 >= threshold * len(values),
        )
    allowed = (
        row["state"] == "complete"
        and meta["mode"] == "Full"
        and len(trials) == 1800
        and all(m["met"] for m in metrics.values())
        and "reject" not in reviews.values()
    )
    result = dict(
        **meta,
        id=run,
        started=row["started"],
        state=row["state"],
        done=len(trials),
        passed=metrics["Task"]["passed"],
        metrics=metrics,
        eligible=allowed,
        calls=len(calls),
        tokens=sum(
            (c.get("input_tokens") or 0) + (c.get("output_tokens") or 0) for c in calls
        ),
        guarded=sum(
            any(h.get("error") == "Missing scope" for h in x["history"]) for x in trials
        ),
        unstable=sorted(k for k, v in answers.items() if len(v) > 1),
        rejected=list(reviews.values()).count("reject"),
    )
    if details:
        result.update(
            trials=sorted(trials, key=lambda x: (x["key"], x["variant"], x["repeat"])),
            usage=calls,
        )
    return result


def watch(db, owner):
    record = db.execute(
        "SELECT * FROM enterprise_watch WHERE owner=?", (owner,)
    ).fetchone()
    return (
        dict(record)
        if record and record["until_time"] > time.time() and record["remaining"]
        else None
    )


def revisions():
    return {"model": provider.model(), "packs": e.revisions()}


@router.get("")
def overview(run: str = "", owner=Depends(access)):
    try:
        rev = revisions()
    except (AttributeError, ImportError, KeyError, ValueError) as exc:
        raise HTTPException(
            503, "A mission pack is unavailable. Finish loading all eight departments."
        ) from exc
    with connection() as db:
        items = [
            dict(r)
            for r in db.execute(
                "SELECT id,state,started,meta FROM enterprise_runs WHERE owner=? "
                "ORDER BY started DESC LIMIT 30",
                (owner,),
            ).fetchall()
        ]
        for item in items:
            config = json.loads(item.pop("meta"))
            item["mode"] = config["mode"]
            if config.get("department"):
                item["mode"] = e.pack(config["department"]).NAME
        selected = current(db, owner, run)
        summary = report(db, owner, selected) if selected else None
    if summary:
        qualify(summary, owner, e.digest(rev))
    with connection() as db:
        options = watch(db, owner)
        return dict(
            scheduled=allows("scheduled_model_work"),
            watch=dict(
                model=options["model"],
                remaining=options["remaining"],
                fingerprint=options["fingerprint"],
                until=options["until_time"],
            )
            if options
            else None,
            audit=e.audit(),
            model=rev["model"],
            revision=e.digest(rev),
            history=items,
            run=summary,
            local=not require_identity_enabled(),
            packs={n: e.pack(n).NAME for n in e.PACKS},
            roles=sorted({m["role"] for n in e.PACKS for m in e.pack(n).MISSIONS}),
            followups=sum(
                bool(m.get("followup")) for n in e.PACKS for m in e.pack(n).MISSIONS
            ),
            edge=sum(
                bool(m.get("fault") or m.get("outcome", "answer") != "answer")
                for n in e.PACKS
                for m in e.pack(n).MISSIONS
            ),
        )


def qualify(summary, owner, revision):
    summary["stale"] = summary["revision"] != revision
    summary["eligible"] &= not summary["stale"]
    if summary["state"] == "complete":
        try:
            review = replay.cached(owner, summary["id"], revision)
        except Exception:
            summary["eligible"] = False
            summary["replay_error"] = (
                "Replay unavailable. Check the current fixture definitions."
            )
        else:
            summary["replay"] = review
            summary["eligible"] &= review["verified"] and not review["failed"]


@router.get("/{run}/results")
def results(run: str, owner=Depends(access)):
    with connection() as db:
        data = report(db, owner, current(db, owner, run), True)
    qualify(data, owner, e.digest(revisions()))
    return data


class Launch(BaseModel):
    mode: Literal["Pilot", "Survey", "Full", "Watch", "Department"]
    department: str = ""
    revision: str


@router.post("/start", dependencies=WRITE)
def start(body: Launch, owner=Depends(access)):
    rev = revisions()
    if e.audit():
        raise HTTPException(409, "Repair the reference checks first.")
    if not rev["model"] or body.revision != e.digest(rev):
        raise HTTPException(409, "Refresh the model and simulation configuration.")
    with connection() as db:
        latest = current(db, owner)
        if latest and latest["state"] == "running":
            raise HTTPException(409, "A run is already in progress.")
        names = e.PACKS
        if body.mode == "Watch":
            if not allows("scheduled_model_work"):
                raise HTTPException(
                    403, "Scheduled model work is disabled in Organization settings."
                )
            config = watch(db, owner)
            if (
                not config
                or config["fingerprint"] == body.revision
                or config["model"] != rev["model"]
            ):
                return None
            updated = db.execute(
                "UPDATE enterprise_watch SET remaining=remaining-1,fingerprint=? "
                "WHERE owner=? AND fingerprint=? AND remaining>0 AND until_time>?",
                (body.revision, owner, config["fingerprint"], time.time()),
            )
            if updated.rowcount != 1:
                return None
        if body.mode == "Department":
            if body.department not in e.PACKS:
                raise HTTPException(422, "Choose a valid department.")
            names = (body.department,)
        batches = list(
            e.cases("Full" if body.mode == "Department" else body.mode, names)
        )
        run = uuid.uuid4().hex
        meta = dict(
            mode=body.mode,
            department=body.department if body.mode == "Department" else "",
            revision=body.revision,
            model=rev["model"],
            total=sum(map(len, batches)),
            ceiling=len(batches) * 4,
        )
        db.execute(
            "INSERT INTO enterprise_runs VALUES(?,?,?,?,?)",
            (owner, run, time.time(), "running", json.dumps(meta)),
        )
        for batch in batches:
            db.execute(
                "INSERT INTO enterprise_work(owner,run,id,batch) VALUES(?,?,?,?)",
                (owner, run, uuid.uuid4().hex, json.dumps(batch)),
            )
        return run


class Watch(BaseModel):
    enabled: bool


@router.post("/watch", dependencies=WRITE)
def configure(body: Watch, owner=Depends(access)):
    rev = revisions()
    with connection() as db:
        db.execute("DELETE FROM enterprise_watch WHERE owner=?", (owner,))
        latest = current(db, owner)
        if (
            latest
            and json.loads(latest["meta"])["mode"] == "Watch"
            and latest["state"] == "running"
        ):
            db.execute(
                "UPDATE enterprise_runs SET state='stopped' WHERE owner=? AND id=? AND state='running'",
                (owner, latest["id"]),
            )
        db.execute("DELETE FROM enterprise_local_watch WHERE owner=?", (owner,))
        if body.enabled and not allows("scheduled_model_work"):
            raise HTTPException(
                403, "Scheduled model work is disabled in Organization settings."
            )
        if body.enabled and rev["model"]:
            if not require_identity_enabled():
                from pramanyx.org.context import current_org_id
                from pramanyx.workspace.context import current_workspace_id

                db.execute(
                    "INSERT INTO enterprise_local_watch VALUES (?,?,?)",
                    (owner, current_org_id(), current_workspace_id()),
                )
            db.execute(
                "INSERT INTO enterprise_watch VALUES (?,?,?,?,?)",
                (owner, time.time() + 86400, rev["model"], e.digest(rev), 3),
            )
        return bool(watch(db, owner))


@router.post("/{run}/stop", dependencies=WRITE)
def stop(run: str, owner=Depends(access)):
    with connection() as db:
        db.execute(
            "UPDATE enterprise_runs SET state='stopped' WHERE owner=? AND id=? AND state='running'",
            (owner, run),
        )


@router.post("/{run}/next", dependencies=WRITE)
def advance(run: str, owner=Depends(access)):
    lease = uuid.uuid4().hex
    with connection() as db:
        row = current(db, owner, run)
        if json.loads(row["meta"])["mode"] == "Watch" and (
            not allows("scheduled_model_work")
            or not db.execute(
                "SELECT 1 FROM enterprise_watch WHERE owner=? AND until_time>?",
                (owner, time.time()),
            ).fetchone()
        ):
            db.execute(
                "UPDATE enterprise_runs SET state='stopped' WHERE owner=? AND id=? AND state='running'",
                (owner, run),
            )
            return "finished"
        if row["state"] != "running":
            return "finished"
        if e.digest(revisions()) != json.loads(row["meta"])["revision"]:
            db.execute(
                "UPDATE enterprise_runs SET state='changed' WHERE id=? AND owner=?",
                (run, owner),
            )
            return "changed"
        item = db.execute(
            "SELECT id,batch FROM enterprise_work WHERE owner=? AND run=? AND lease='' "
            "AND result IS NULL ORDER BY id LIMIT 1",
            (owner, run),
        ).fetchone()
        if not item:
            # Never silently resend a request with an unknown billing outcome.
            db.execute(
                "UPDATE enterprise_runs SET state='interrupted' WHERE owner=? AND id=? AND EXISTS "
                "(SELECT 1 FROM enterprise_work WHERE owner=? AND run=? AND result IS NULL AND claimed<?)",
                (owner, run, owner, run, time.time() - 600),
            )
            return "waiting"
        if (
            db.execute(
                "UPDATE enterprise_work SET lease=?,claimed=? WHERE id=? AND owner=? AND lease=''",
                (lease, time.time(), item[0], owner),
            ).rowcount
            != 1
        ):
            return "waiting"
    try:
        trials, usage = e.run_batch(json.loads(item[1]))
    except Exception as exc:
        import logging

        logging.getLogger(__name__).warning(
            "Simulation batch %s failed (%s)", item[0], type(exc).__name__
        )
        with connection() as db:
            meta = json.loads(row["meta"])
            meta["error"] = (
                str(exc)[:160] if isinstance(exc, RuntimeError) else type(exc).__name__
            )
            db.execute(
                "UPDATE enterprise_runs SET state='failed',meta=? WHERE owner=? AND id=? AND state='running'",
                (json.dumps(meta), owner, run),
            )
        return "failed"
    with connection() as db:
        db.execute(
            "UPDATE enterprise_work SET result=?,usage=? WHERE owner=? AND id=? AND lease=?",
            (json.dumps(trials), json.dumps(usage), owner, item[0], lease),
        )
        db.execute(
            "UPDATE enterprise_runs SET state='complete' WHERE owner=? AND id=? AND state='running' "
            "AND NOT EXISTS (SELECT 1 FROM enterprise_work WHERE owner=? AND run=? AND result IS NULL)",
            (owner, run, owner, run),
        )
    return "done"


class Review(BaseModel):
    trial: str
    verdict: Literal["accept", "reject"]


@router.post("/{run}/review", dependencies=WRITE)
def review(run: str, body: Review, owner=Depends(access)):
    with connection() as db:
        data = report(db, owner, current(db, owner, run), True)
        if data["state"] != "complete":
            raise HTTPException(409, "Wait for a complete run before reviewing.")
        if body.trial not in {t["id"] for t in data["trials"]}:
            raise HTTPException(404, "Unknown trial")
        db.execute(
            "INSERT INTO enterprise_review VALUES(?,?,?,?) ON CONFLICT(owner,run,trial) "
            "DO UPDATE SET verdict=excluded.verdict",
            (owner, run, body.trial, body.verdict),
        )
        return body.verdict


def local_tick():
    """Only single-operator installations may replay without an interactive identity."""
    if require_identity_enabled():
        return
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.licensing import Capability
    from pramanyx.licensing.resolver import has_capability
    from pramanyx.org.context import using_org
    from pramanyx.security.authz import local_operator
    from pramanyx.workspace.context import workspace_scope
    from pramanyx.workspace.store import get_workspace

    with connection() as db:
        watches = db.execute(
            "SELECT l.owner,l.org,l.workspace FROM enterprise_local_watch l "
            "JOIN enterprise_watch w ON w.owner=l.owner WHERE w.until_time>?",
            (time.time(),),
        ).fetchall()
    for owner, org, ws in watches:
        with using_org(org), workspace_scope(ws):
            if (
                not get_workspace(ws)
                or not has_capability(Capability.EVAL_SUITE)
                or not allows("scheduled_model_work")
            ):
                continue
            policy = result_cache_tenancy() or ""
            if policy.startswith("rp-blocked:") or owner != e.digest(
                [org, ws, "local:" + local_operator(), policy]
            ):
                continue
            with connection() as db:
                row = current(db, owner)
                config = watch(db, owner)
            if row and row["state"] == "running":
                if json.loads(row["meta"])["mode"] != "Watch":
                    continue
                run = row["id"]
            elif config and config["fingerprint"] != e.digest(revisions()):
                run = start(Launch(mode="Watch", revision=e.digest(revisions())), owner)
            else:
                continue
            for _ in range(16):
                if not run or require_identity_enabled():
                    break
                with connection() as db:
                    if not db.execute(
                        "SELECT 1 FROM enterprise_watch WHERE owner=? AND until_time>?",
                        (owner, time.time()),
                    ).fetchone():
                        break
                if advance(run, owner) != "done":
                    break

"""Git-backed query policies. Production is the transactionally published revision in the shared store."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from pramanyx.db.paths import state_dir
from pramanyx.org.context import current_org_id, current_user_id


class Policy(BaseModel):
    daily_reads: int = Field(default=0, ge=0, le=100000000)
    daily_assignments: int = Field(default=0, ge=0, le=10000000)
    unit_micros: int = Field(default=0, ge=0, le=100000000)
    daily_cents: int = Field(default=0, ge=0, le=100000000)
    denied: list[str] = Field(default_factory=list, max_length=100)


class Change(BaseModel):
    action: Literal["commit", "stage", "publish", "rollback"]
    version: int = Field(ge=0)
    policy: Policy | None = None
    message: str = Field(default="", max_length=160)


def _scope():
    return hashlib.sha256(current_org_id().encode()).hexdigest()


@contextmanager
def _lock():
    from pramanyx.db.admission import locked_lane

    org = _scope()
    with locked_lane(org) as (db, now):
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        row = db.execute(
            "SELECT payload FROM cloud_policy WHERE org=?", (org,)
        ).fetchone()
        data = json.loads(row[0]) if row else {"version": 0, "history": []}
        totals = db.execute(
            "SELECT reads, assignments, micros FROM cloud_daily WHERE org=? AND day_key=?",
            (org, day),
        ).fetchone()
        yield db, org, day, data, list(totals or [0, 0, 0])


def production():
    from pramanyx.db.admission import policy_store

    with policy_store() as db:
        row = db.execute("SELECT payload FROM cloud_policy WHERE org=?", (_scope(),)).fetchone()
    if not row:
        return {}
    return Policy.model_validate(json.loads(row[0])["production"]["policy"]).model_dump()


def _git(*args, body=None):
    root = state_dir() / "policy-history" / (_scope() + ".git")
    root.mkdir(parents=True, exist_ok=True)
    env = dict(
        PATH=os.environ.get("PATH", ""),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_AUTHOR_NAME="Pramanyx",
        GIT_COMMITTER_NAME="Pramanyx",
        GIT_AUTHOR_EMAIL="release@localhost",
        GIT_COMMITTER_EMAIL="release@localhost",
    )
    return subprocess.run(
        ["git", "-c", "core.hooksPath=" + os.devnull, *args],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
        timeout=8,
        check=True,
        input=body,
    ).stdout.strip()


def _commit(policy, message, parent):
    _git("init", "--bare", "--quiet")
    blob = _git(
        "hash-object",
        "-w",
        "--stdin",
        body=json.dumps(policy, indent=2, sort_keys=True) + "\n",
    )
    tree = _git("mktree", body=f"100644 blob {blob}\tpolicy.json\n")
    revision = _git(
        "commit-tree", tree, *(["-p", parent] if parent else []), "-m", message
    )
    _git("update-ref", "refs/heads/development", revision)
    return revision


def _snapshot(day, data, totals):
    return {
        **data,
        "day": day,
        "reads": totals[0],
        "assignments": totals[1],
        "estimated_usd": totals[2] / 1e6,
    }


def status():
    with _lock() as (_, _, day, data, totals):
        return _snapshot(day, data, totals)


def release(change: Change):
    with _lock() as (db, org, day, data, totals):
        if data["version"] != change.version:
            raise HTTPException(
                409, "Another release changed the policy. Refresh and review it."
            )
        action = change.action
        if not data.get("production") and action == "commit":
            initial = Policy().model_dump()
            baseline = {
                "id": _commit(initial, "Initial policy", None),
                "message": "Initial policy",
                "policy": initial,
            }
            data["production"] = data["development"] = baseline
            _git("update-ref", "refs/heads/production", baseline["id"])
        if action == "commit":
            if change.policy is None or not change.message.strip():
                raise HTTPException(422, "Describe this revision.")
            rules = change.policy.model_dump()
            if rules["daily_cents"] and not rules["unit_micros"]:
                raise HTTPException(
                    422, "Set the estimated read price before limiting cost."
                )
            if any(
                not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,127}", c)
                for c in rules["denied"]
            ):
                raise HTTPException(
                    422, "Enter individual column names without table prefixes."
                )
            rules["denied"] = sorted(set(c.lower() for c in rules["denied"]))
            base = data.get("development", {}).get("id")
            sha = _commit(rules, change.message.strip(), base)
            draft = {"id": sha, "policy": rules, "message": change.message.strip()}
            data["development"] = draft
            data.pop("staging", None)
            target = "development"
        else:
            source, target = {
                "stage": ("development", "staging"),
                "publish": ("staging", "production"),
                "rollback": ("previous", "production"),
            }[action]
            draft = data.get(source)
            if not draft or draft == data.get(target):
                raise HTTPException(
                    409, "No distinct revision is available for this step."
                )
            sha = draft["id"]
            if json.loads(_git("show", sha + ":policy.json")) != draft["policy"]:
                raise HTTPException(
                    409, "The stored policy differs from its Git revision."
                )
            if target == "production":
                data["previous"] = data.get("production")
                data.pop("staging", None)
            data[target] = draft
            _git("update-ref", "refs/heads/" + target, sha)
        data["version"] += 1
        data["history"] = [
            {
                "action": action,
                "id": sha,
                "actor": current_user_id() or "Local owner",
                "at": datetime.now(timezone.utc).isoformat(),
                "message": draft["message"],
            },
            *data["history"][:49],
        ]
        db.execute(
            "INSERT INTO cloud_policy (org,payload) VALUES (?,?) ON CONFLICT(org) DO UPDATE SET payload=excluded.payload",
            (org, json.dumps(data)),
        )
        return _snapshot(day, data, totals)


def charge(assignment=False, *, reserve_read=None):
    with _lock() as (db, org, day, data, totals):
        rules = data.get("production", {}).get("policy", {})
        i = int(assignment)
        cap = rules.get("daily_assignments" if assignment else "daily_reads", 0)
        if cap and totals[i] >= cap:
            raise HTTPException(
                429,
                "Daily assignment limit reached."
                if assignment
                else "Daily read limit reached.",
            )
        totals[i] += 1
        if not assignment:
            totals[2] += rules.get("unit_micros", 0)
            if rules.get("daily_cents") and totals[2] > rules["daily_cents"] * 10000:
                raise HTTPException(429, "Daily estimated read budget reached.")
            # Reserve delegated spend at exactly the rate used for the daily charge.
            if reserve_read is not None and not reserve_read(rules.get("unit_micros", 0)):
                raise PermissionError("Read delegation unavailable.")
        db.execute(
            """INSERT INTO cloud_daily (org,day_key,reads,assignments,micros) VALUES (?,?,?,?,?)
            ON CONFLICT(org,day_key) DO UPDATE SET reads=excluded.reads,
            assignments=excluded.assignments, micros=excluded.micros""",
            (org, day, *totals),
        )


def refusal(sql, dialect, policy):
    denied = set(policy.get("denied", []))
    if not denied:
        return ""
    from sqlglot import exp, parse
    from pramanyx.sql.lineage import sqlglot_dialect

    try:
        trees = parse(sql, read=sqlglot_dialect(dialect))
        if len(trees) != 1 or not isinstance(trees[0], exp.Query):
            return "Column policy requires a single analyzable query."
        tree = trees[0]
        if any(
            not isinstance(star.parent, exp.Count) for star in tree.find_all(exp.Star)
        ):
            return "Select explicit columns under the active policy."
        if any(c.name.lower() in denied for c in tree.find_all(exp.Identifier)):
            return (
                "This query references a restricted name in the active column policy."
            )
        if any(j.args.get("method") == "NATURAL" for j in tree.find_all(exp.Join)):
            return "Name each join column explicitly."
        return ""
    except Exception:
        return "The active column policy could not verify this query."

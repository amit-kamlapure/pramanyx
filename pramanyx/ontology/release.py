"""Arc OC-2 — the release: what a scope's consumers read is what a person published (ROADMAP §3.56).

Until now a declaration was served the moment its door wrote it, so the explorer's proposals reached the agent before
anyone confirmed them, and moving a promise from two days to three silently changed what every claim computed under
it meant. So:

* **A change waits in the draft.** The declaration store routes a write by what it says (`overrides._route`): a
  verdict written back stays where it was measured, a change waits in the draft layer, a withdrawal waits as a marker.
  The agent, the Briefing, metrics and automations read the published declarations; the ontology's own editing doors
  and screens read the draft laid over them (`overrides.viewing("draft")`).
* **The draft is read as a diff.** Each change carries its class from the compatibility catalogue
  (`ontology.compatibility`) — ERR, MEANING, WARN or SAFE — what changed field by field, and what it touches: the
  automations, the Record's claims and the dashboard cards that name it.
* **Publishing is a person's act.** It is refused while an ERR stands. It moves each change into the published tree
  (each a version in the declaration's history), records the release — every element and the version it pins, and a
  hash of the whole — and restates every claim a MEANING change touches, so a number computed under the old meaning says so.
* **Claims pin their release.** A claim names the release in force in `definition_version`
  (`<connection>/<schema>@<n>`).

The first release of a scope is recorded at its first change: the declarations in force before anything waited. An
organisation's ontology stays outside releases for now — its declarations are written as before.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Optional

from pramanyx.ontology.edit_lock import assurance_write, serialized_edit

logger = logging.getLogger(__name__)

#: The lifecycle kind a scope's releases are kept under — one artifact per scope, one version per release.
KIND = "ontology_release"


class ReleaseRefused(ValueError):
    """Publishing was refused — the reason is the message."""


def _key(conn: str, schema: str) -> str:
    return f"ontology-release:{conn}/{schema or 'default'}"


def release_id(conn: str, schema: str, number: int) -> str:
    return f"{conn}/{schema or 'default'}@{number}"


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _published(conn: str, schema: str) -> list:
    from pramanyx.ontology.overrides import load_overrides, viewing
    with viewing("published"):
        return load_overrides(conn, schema)


def _snapshot(conn: str, schema: str) -> dict:
    """Every published declaration of the scope, with the history version it is and a hash of what it says."""
    from pramanyx.kernel import lifecycle
    from pramanyx.ontology import history
    from pramanyx.ontology.overrides import declaration_content
    out = {}
    for ov in _published(conn, schema):
        key = history.element_key(conn, schema, ov.target_kind, ov.target_id)
        kept = [r for r in lifecycle.history(history.KIND, key, limit=50) if r.state != "draft"]
        out[key] = {"kind": ov.target_kind, "target_id": ov.target_id, "hash": _hash(declaration_content(ov)),
                    "version": kept[0].version if kept else None}
    return out


def _integrity(conn: str, schema: str, manifest: dict) -> dict:
    """Compare authored content only. Live counts and timestamps may legitimately move."""
    from pramanyx.ontology.history import element_key
    from pramanyx.ontology.overrides import declaration_content
    expected = manifest.get("elements") or {}
    actual = {element_key(conn, schema, ov.target_kind, ov.target_id): _hash(declaration_content(ov))
              for ov in _published(conn, schema)}
    differences = []
    for key in sorted(set(expected) | set(actual)):
        if key not in expected:
            reason = "unrecorded"
        elif key not in actual:
            reason = "missing"
        elif actual[key] != expected[key]["hash"]:
            reason = "changed"
        else:
            continue
        differences.append({"element": key, "reason": reason})
    return {"matched": not differences and _hash(expected) == manifest.get("hash"),
            "count": len(expected), "differences": differences}


def releases(conn: str, schema: str, *, verify: bool = False) -> list[dict]:
    """The scope's releases, newest first."""
    from pramanyx.kernel import lifecycle
    out = []
    for rev in lifecycle.history(KIND, _key(conn, schema), limit=200):
        body = rev.body or {}
        integrity = _integrity(conn, schema, body) if verify and not out else None
        out.append({"number": rev.version, "id": release_id(conn, schema, rev.version), "at": rev.created_at,
                    "by": rev.by, "note": rev.note, "elements": len(body.get("elements") or {}),
                    "hash": body.get("hash", ""), "changes": body.get("changes", []),
                    "publication": body.get("publication", ""),
                    **({"integrity": integrity} if integrity is not None else {})})
    return out


def current(conn: str, schema: str) -> Optional[dict]:
    rows = releases(conn, schema)
    return rows[0] if rows else None


def current_id(conn: str, schema: str) -> str:
    row = current(conn, schema)
    return row["id"] if row else ""


def connection_scope(conn: str) -> str:
    """A connection's configured schema — the scope a read of it with no schema named is served from."""
    try:
        from pramanyx.db.registry import get_meta
        return (get_meta(conn) or {}).get("schema_name") or "default"
    except Exception:  # noqa: BLE001 — an unregistered connection has no configured schema; read as the default
        return "default"


def current_id_for_connection(conn: str) -> str:
    """The release in force on a connection's configured schema — what a claim booked on it pins. "" when none."""
    return current_id(conn, connection_scope(conn))


def _record(conn: str, schema: str, *, by: str, note: str, changes: list[dict], publication: str = "") -> dict:
    from pramanyx.kernel import lifecycle
    elements = _snapshot(conn, schema)
    body = {"elements": elements, "hash": _hash(elements), "changes": changes}
    if publication:
        body["publication"] = publication
    rev = lifecycle.record(KIND, _key(conn, schema), body, "published", by=by, note=note, conn_id=conn)
    return {"number": rev.version, "id": release_id(conn, schema, rev.version), "elements": len(elements),
            "hash": body["hash"]}


def ensure_first_release(conn: str, schema: str) -> None:
    """Record release 1 — the declarations in force before the scope's first change waited — once. A no-op when the
    scope already has one."""
    if current(conn, schema) is not None:
        return
    _record(conn, schema, by="", note="the declarations in force when releases were turned on", changes=[])


def _graph(conn: str, schema: str):
    from pramanyx.ontology.overrides import viewing
    from pramanyx.ontology.store import load_latest_ontology
    with viewing("published"):
        return load_latest_ontology(conn, schema)


def element_names(kind: str, target_id: str, fields: Optional[dict]) -> set[str]:
    """The names an element is read by — what a claim, a card or an automation names when it reads it: a process's
    derived segments, lags and breach rates; a rule's segment; a segment's, a metric's or an entity's id."""
    names = {target_id}
    if kind in ("object_set", "computed_property") and "::" in target_id:
        names.add(target_id.split("::", 1)[1])
    if kind == "link" and fields and fields.get("name"):
        names.add(str(fields["name"]))
    if kind == "process" and fields:
        try:
            from pramanyx.ontology.derived import process_derivations
            from pramanyx.ontology.processes import process_from_fields
            d = process_derivations(process_from_fields(target_id, fields))
            names |= {x.name for x in (*d.segments, *d.properties, *d.metrics)}
        except Exception as exc:  # noqa: BLE001
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, f"the names process '{target_id}' derives could not be read; its claims are matched by id",
                     counter="ontology.release")
    return names


def _touches(conn: str, names: set[str], automations: list[dict], metrics: list[dict] = ()) -> dict:
    """What names one of ``names``: the Record's current claims on the connection, dashboard cards, and the automations
    and keyed metrics (Arc OC-3) the dependents index found."""
    claims, cards = [], []
    try:
        from pramanyx.record.claims import list_claims
        for c in list_claims(conn_id=conn, limit=5000):
            refs = {c.statement.metric, c.statement.object_set} | (
                {c.about.key} if c.about.kind in ("type", "segment", "object") else set())
            if names & {r for r in refs if r}:
                claims.append({"id": c.id, "key": c.key, "text": c.statement.text[:200],
                               "definition_version": c.definition_version})
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the claims a change touches could not be read", counter="ontology.release")
    try:
        from pramanyx.cards.store import list_cards
        for card in list_cards(connection_id=conn):
            if card.provenance.metric and card.provenance.metric in names:
                cards.append({"id": card.id, "title": card.title})
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the cards a change touches could not be read", counter="ontology.release")
    out = {"claims": claims, "cards": cards,
           "automations": [{"id": a["id"], "name": a["name"], "how": a["how"]} for a in automations],
           "metrics": [{"id": m["id"], "name": m["name"], "how": m["how"]} for m in metrics]}
    # Arc OC-4 — a dashboard's pieces name the process, the entity, the segment and the action they read.
    try:
        from pramanyx.dashboards.pieces import dashboards_reading
        out["cockpits"] = dashboards_reading(conn, names)
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the dashboards a change touches could not be read", counter="ontology.release")
        out["cockpits"] = []
    return out


def _watched_promises(conn: str, process_id: str) -> set[str]:
    from pramanyx.automations.store import list_automations
    out = set()
    for a in list_automations(conn_id=conn):
        for c in a.conditions:
            if c.kind == "promise_breached" and str(c.config.get("process") or "") == process_id:
                out.add(str(c.config.get("promise") or "") or "*")
    return out


def review_id(conn, schema, published, rows):
    return _hash([conn, schema, (published or {}).get("id"), rows])


def changes(conn: str, schema: str, *, entries=None) -> list[dict]:
    """Every change waiting in the scope's draft, as a person reads it before publishing: the element, whether it is
    added, changed or withdrawn, its class and reasons, what changed field by field, and what it touches."""
    from pramanyx.kernel import lifecycle
    from pramanyx.ontology import history
    from pramanyx.ontology.compatibility import classify
    from pramanyx.ontology.dependents import dependents_of
    from pramanyx.ontology.overrides import draft_entries, find_override, viewing
    graph = _graph(conn, schema)
    out = []
    for kind, target_id, drafted, withdrawn in (draft_entries(conn, schema) if entries is None else entries):
        with viewing("published"):
            published = find_override(conn, schema, kind, target_id)  # type: ignore[arg-type]
        before = published.fields if published is not None else None
        after = drafted.fields if drafted is not None else None
        if before is not None and after is not None and before == after and \
                (published.source, published.note) == (drafted.source, drafted.note):
            continue                                            # a verdict copied up, nothing said differently
        deps = dependents_of(graph, conn, kind, target_id) if published is not None else []
        watched = _watched_promises(conn, target_id) if kind == "process" else set()
        if "*" in watched:                                      # a trigger on the whole process watches every promise
            watched |= {(s.get("promise") or {}).get("name") or s.get("name")
                        for s in (before or {}).get("stages") or [] if s.get("promise")}
        cls, reasons = classify(kind, before, after, dependents=deps, binding=drafted.binding if drafted else None,
                                watched_promises=watched)
        check = (drafted.binding.get("link") or {}).get("join_check") if kind == "link" and drafted else None
        if check and check["blocked"]:
            cls = "ERR"
            reasons = [*reasons, {"class": "ERR", "why": check["blocked"]}]
        elif check and (check["extra"] or check["orphans"] or check["nulls"]):
            if cls == "SAFE":
                cls = "WARN"
            reasons = [*reasons, {"class": "WARN", "why": "An inner join changes the source rows."}]
        if drafted is not None and "model" in (str((after or {}).get("origin") or ""), drafted.source):
            cls = "ERR"                                         # §6 item 50(f): the release holds what a person confirmed
            reasons = [{"class": "ERR", "why": "a model proposed it and no person has confirmed it — confirm it, or "
                                               "discard it from the draft"}] + reasons
        names = element_names(kind, target_id, before or after) | element_names(kind, target_id, after or before)
        out.append({
            "element": history.element_key(conn, schema, kind, target_id), "kind": kind, "target_id": target_id,
            "change": "withdrawn" if drafted is None else ("added" if published is None else "changed"),
            "class": cls, "reasons": reasons,
            "revision": _hash([before, after, (drafted or withdrawn).note if drafted or withdrawn else None]),
            **({"join_check": check} if check else {}),
            "fields": [c.describe() for c in lifecycle.changelog(before or {}, after or {})],
            "touches": _touches(conn, names, [d for d in deps if d["consumer"] == "automation"],
                                [d for d in deps if d["consumer"] == "metric"])
            if cls in ("ERR", "MEANING") else {"claims": [], "cards": [], "automations": [], "metrics": []},
            "by": (drafted or withdrawn).edited_by if (drafted or withdrawn) is not None else "",
        })
    order = {"ERR": 0, "MEANING": 1, "WARN": 2, "SAFE": 3}
    return sorted(out, key=lambda r: (order[r["class"]], r["kind"], r["target_id"]))


def _restate(conn: str, rows: list[dict], before_id: str, after_id: str, by: str) -> list[str]:
    """Restate every current claim a MEANING change touches: the same statement, marked as computed under the release
    before — and the inquiries and decisions that stood on it are told, the Record's own restatement path."""
    from pramanyx.record.claims import book, latest, restated_consequences
    restated = []
    for row in rows:
        if row["class"] != "MEANING":
            continue
        said = "; ".join(r["why"] for r in row["reasons"] if r["class"] == "MEANING")
        for c in row["touches"]["claims"]:
            prior = latest(c["key"])
            if prior is None or prior.extra.get("definition_changed", {}).get("to_release") == after_id:
                continue
            new = prior.model_copy(deep=True)
            new.confidence = None
            new.definition_version = prior.definition_version or before_id
            new.extra = {**prior.extra, "definition_changed": {
                "element": row["element"], "from_release": new.definition_version, "to_release": after_id,
                "what": said, "published_by": by}}
            try:
                new_id = book(new, key=prior.key, conn_id=conn)
                restated_consequences(prior.id, new_id, how=f"computed under {new.definition_version}, before {said}")
                restated.append(new_id)
            except Exception as exc:  # noqa: BLE001
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, f"claim {prior.id} could not be restated for release {after_id}; it still reads as it "
                              "was booked", counter="ontology.release")
    return restated


@serialized_edit
def review(conn: str, schema: str) -> dict:
    from pramanyx.ontology.release_journal import read
    job = read(conn, schema)
    pending = job and job["phase"] == "applying"
    history = releases(conn, schema, verify=not pending)[:50]
    published = history[0] if history else None
    rows = job["rows"] if pending else changes(conn, schema)
    token = job["id"] if pending else review_id(conn, schema, published, rows)
    status = None
    if job and (pending or token == job["review"]):
        status = {k: job[k] for k in ("phase", "at", "by")}
        status["committed"] = bool(published and published["publication"] == job["id"])
    return {"connection_id": conn, "schema_name": schema, "published": published,
            "releases": history, "draft": rows, "review_id": token, "checkpoint": status}


@serialized_edit
@assurance_write
def publish(conn: str, schema: str, *, by: str, reviewed: Optional[str] = None, prepare: bool = False,
            impact_review: str = "") -> dict:
    """Publish the scope's draft as its next release. Refused (ReleaseRefused) when the draft is empty, or while an ERR
    stands — with every reason."""
    from datetime import datetime, timezone
    from uuid import uuid4
    from pramanyx.ontology.overrides import draft_entries, organisation_scope
    from pramanyx.ontology import release_journal as journal
    if organisation_scope(conn):
        raise ReleaseRefused("an organisation's ontology is not released yet — its declarations apply when saved")
    job = journal.read(conn, schema)
    if job and job["phase"] == "applying":
        if reviewed != job["id"] or prepare:
            raise ReleaseRefused("A publication needs recovery. Refresh the draft and resume it.")
        from pramanyx.semantic.assurance import check
        from pramanyx.ontology.overrides import viewing
        if (current(conn, schema) or {}).get("publication") != job["id"]:
            with viewing("draft"):
                check(conn, "Ontology recovery", schema=schema, enforce=True)
        return _complete(conn, schema, job)
    entries = draft_entries(conn, schema)
    rows = changes(conn, schema, entries=entries)
    if reviewed is not None and reviewed != review_id(conn, schema, current(conn, schema), rows):
        raise ReleaseRefused("The draft or release has changed. Refresh and review the changes again.")
    errs = [r for r in rows if r["class"] == "ERR"]
    if errs:
        raise ReleaseRefused("not published — " + "; ".join(
            f"{r['kind']} '{r['target_id']}': " + "; ".join(x["why"] for x in r["reasons"] if x["class"] == "ERR")
            for r in errs))
    if not entries or not rows:
        raise ReleaseRefused("the draft holds no change to publish")
    latest = releases(conn, schema, verify=True)
    if latest and not latest[0]["integrity"]["matched"]:
        raise ReleaseRefused("Published declarations differ from release history. Resolve the differences before publishing.")
    from pramanyx.ontology.join_preview import check_release
    # Keep only an opaque challenge and the result hash in the checkpoint.
    # Re-simulate under the same editor's access before applying any edits.
    needs_impact = any(r.get("join_check") for r in rows)
    verified = check_release(conn, schema, entries, simulate=needs_impact)
    impacts = {name: check.pop("impact") for name, check in verified.items() if "impact" in check}
    if needs_impact and not prepare:
        if (not reviewed or not job or job["phase"] != "prepared" or job["review"] != reviewed
                or job["by"] != by or not impact_review or job["id"] != impact_review
                or job.get("impact_hash") != _hash([verified, impacts])):
            raise ReleaseRefused("The impact review is missing or has changed. Check the release again before publishing.")
    if reviewed is not None and reviewed != review_id(conn, schema, current(conn, schema), changes(conn, schema)):
        raise ReleaseRefused("The draft changed during verification. Refresh and review the changes again.")
    from pramanyx.semantic.assurance import check
    from pramanyx.ontology.overrides import viewing
    with viewing("draft"):
        assurance = check(conn, "Ontology check" if prepare else "Ontology publication", schema=schema, enforce=True)
    if not prepare:
        ensure_first_release(conn, schema)
    summary = [{"element": r["element"], "target_id": r["target_id"], "change": r["change"], "class": r["class"],
                **({"join_check": verified[r["target_id"]]} if r["kind"] == "link" and r["target_id"] in verified else {})}
               for r in rows]
    job = {"connection": conn, "schema": schema, "id": uuid4().hex, "by": by,
           "at": datetime.now(timezone.utc).isoformat(), "previous": current_id(conn, schema),
           "review": review_id(conn, schema, current(conn, schema), rows),
           "phase": "prepared" if prepare else "applying"}
    if prepare:
        if needs_impact:
            job["impact_hash"] = _hash([verified, impacts])
        journal.write(conn, schema, job)
        return {"prepared": True, "at": job["at"], "impacts": impacts, "answers_checked": len(assurance["rows"]),
                "impact_review": job["id"] if needs_impact else None}
    job.update(rows=rows, summary=summary, before=[ov.model_dump(mode="json") for ov in _published(conn, schema)],
               entries=[{"kind": kind, "target": target, "value": ov.model_dump(mode="json") if ov else None}
                        for kind, target, ov, _ in entries])
    journal.write(conn, schema, job)
    return _complete(conn, schema, job)


def _complete(conn, schema, job):
    """Redo the same approved batch. Never remove a draft before the release is durable."""
    from pramanyx.ontology import release_journal as journal
    from pramanyx.ontology.overrides import (
        OntologyOverride, clear_draft_entry, publish_override, publish_withdrawal,
    )
    latest = current(conn, schema)
    if latest and latest["publication"] == job["id"]:
        made = latest
    elif latest and latest["id"] == job["previous"]:
        for item in job["entries"]:
            if item["value"] is not None:
                publish_override(conn, schema, OntologyOverride.model_validate(item["value"]))
            else:
                publish_withdrawal(conn, schema, item["kind"], item["target"])
        n = len(job["rows"])
        made = _record(conn, schema, by=job["by"], note=f"{n} change{'s' if n != 1 else ''} published",
                       changes=job["summary"], publication=job["id"])
    else:
        raise ReleaseRefused("Release history changed during recovery. The checkpoint was preserved.")
    for item in job["entries"]:
        clear_draft_entry(conn, schema, item["kind"], item["target"])
    restated = _restate(conn, job["rows"], job["previous"], made["id"], job["by"])
    result = _refresh_graph(conn, schema)
    journal.finish(conn, schema)
    return {**made, "published": job["summary"], "restated_claims": restated, "previous": job["previous"],
            "graph": result}


def _refresh_graph(conn: str, schema: str) -> dict:
    """Arc FA, FA-1 — rebuild the connection graph the moment a release is published, so the graph search finds what
    the release holds and nothing it withdrew. Built as the published ontology whatever view the door reads.
    Best-effort: the publish stands, and a graph that did not rebuild says why."""
    from pramanyx.ontology.graph_freshness import refresh_context_graph
    from pramanyx.ontology.overrides import viewing
    with viewing("published"):
        result = refresh_context_graph(conn, schema or None, force=True)
    if result is None or not result.rebuilt:
        why = getattr(getattr(result, "verdict", None), "reason", "") if result is not None else ""
        return {"rebuilt": False, "why": why or "this scope has no built ontology to project the graph from"}
    return {"rebuilt": True, "indexed": result.indexed}


@serialized_edit
def discard(conn: str, schema: str, *, kind: str = "", target_id: str = "", reviewed: Optional[str] = None) -> int:
    """Drop changes from the scope's draft — every one, or the one ``kind``/``target_id`` names; the published
    declarations are untouched. Returns how many were dropped."""
    from pramanyx.ontology.overrides import clear_draft_entry, draft_entries
    from pramanyx.ontology.release_journal import require_idle
    require_idle(conn, schema)
    if reviewed is not None and reviewed != review_id(conn, schema, current(conn, schema), changes(conn, schema)):
        raise ReleaseRefused("The draft or release has changed. Refresh and review the changes again.")
    dropped = 0
    for k, t, _, _ in draft_entries(conn, schema):
        if (kind and k != kind) or (target_id and t != target_id):
            continue
        clear_draft_entry(conn, schema, k, t)  # type: ignore[arg-type]
        dropped += 1
    return dropped

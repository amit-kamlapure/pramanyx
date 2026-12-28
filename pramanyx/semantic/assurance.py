"""Release checks for explicitly protected governed scalar and grouped answers.

A protection is an encrypted copy of the original, policy-scoped evidence. It
outlives the comparison cache. No client supplies a baseline or a pass result.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from fractions import Fraction

from pramanyx.db import metric_snapshot as snapshots
from pramanyx.kernel.ledger import Ledger
from pramanyx.ontology.edit_lock import assurance_write as serialized
from pramanyx.ontology.release import ReleaseRefused
from pramanyx.semantic.answer_comparison import receipt_owner, visibility
from pramanyx.semantic.counterfactual import exact, materialize

LIMIT = 24
STORE = "protected_answers_v1"
HISTORY = "protected_answer_runs_v1"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _key(conn):
    from pramanyx.org.context import current_org_id
    return snapshots.source_fingerprint([current_org_id(), conn])


def _cases(conn):
    try:
        entries = Ledger.default().kv_get(STORE, _key(conn), [])
        if not isinstance(entries, list) or len(entries) > LIMIT:
            raise ValueError()
        return entries
    except Exception as exc:
        raise ReleaseRefused("Cannot read answer protections. Release blocked.") from exc


def _scope():
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.workspace.context import current_workspace_id
    return snapshots.source_fingerprint([receipt_owner(), current_workspace_id(), result_cache_tenancy()])


def _open(entry, conn):
    from pramanyx.secretvault import decrypt_secret
    if not snapshots.local_only() or entry["scope"] != _scope():
        raise ReleaseRefused("A protected answer needs its original workspace and access policy.")
    try:
        case = json.loads(decrypt_secret(entry["sealed"]) or "{}")
    except Exception as exc:
        raise ReleaseRefused("The protected snapshot could not be decrypted.") from exc
    if (not case or case.get("agent_id", "") != entry.get("agent_id", "")
            or entry.get("dependencies", []) != [d["metric"] for d in case["plan"].get("dependencies", [])]
            or case["id"] != entry["id"] or case["scope"] != entry["scope"] or case["connection"] != conn
            or case["metric"] != entry["metric"] or case["schema"] != entry["schema"]):
        raise ReleaseRefused("Answer protection integrity check failed.")
    return case


def _receipt(conn, receipt):
    row = Ledger.default().artifact_by_id(receipt)
    if (not snapshots.local_only() or not row or row.get("conn_id") != conn or not visibility()(row)
            or row["payload"].get("answer_owner") != receipt_owner()):
        raise ReleaseRefused("Receipt unavailable under the current workspace or access policy.")
    return row["payload"]


def _current(case):
    from pramanyx.semantic.metrics import definition_at
    return definition_at(case["metric"], case["connection"], case["plan"]["dataset"])


def _columns(metric, graph, needed):
    from pramanyx.semantic.metric_engine import entity_of
    entity = entity_of(metric, graph)
    properties = {p.name.casefold(): p.data_type for p in entity.properties.values()}
    return {column: properties[column] for column in needed if column in properties}


def _binding(case, metric, graph):
    from pramanyx.actions.overlay import accepted_object_edits
    from pramanyx.semantic.execution_plan import compile_plan, statement_plan
    plan = case["plan"]
    conn, schema, dialect = case["connection"], case["schema"], plan["dialect"]
    cut = plan.get("cut") or {}
    if plan.get("ontology") is not None or cut.get("filters") or cut.get("limit"):
        if graph is None:
            from pramanyx.ontology.store import load_latest_ontology
            graph = load_latest_ontology(conn, schema if schema != "*" else None)
        if graph is None:
            raise ReleaseRefused("Required ontology is unavailable.")
        needed = _parts(plan["sql"], plan)[3]
        actual = _columns(metric, graph, needed)
        # Older protections predate field signatures. Recover them from the live
        # graph while the proposed replacement is still outside the cache.
        expected = case.get("fields")
        if expected is None:
            from pramanyx.ontology.overrides import viewing
            from pramanyx.ontology.store import load_latest_ontology
            with viewing("published"):
                published = load_latest_ontology(conn, schema if schema != "*" else None)
            expected = _columns(metric, published, needed)
        if any(actual.get(k) != v for k, v in expected.items()):
            raise ReleaseRefused("A required source column was removed or changed type.")
        return compile_plan(metric, conn, schema, graph, dialect, overlay=accepted_object_edits(conn),
                            resolve=None, **cut).semantic_plan.sql
    return statement_plan(metric, conn, schema, dialect, **cut).sql


def _parts(sql, plan):
    try:
        return snapshots.parts(sql, period=bool(plan["cut"].get("start")))
    except Exception as exc:
        raise ReleaseRefused("This query cannot be replayed as a single-source numeric aggregate.") from exc


def _execute(case, metric, graph=None, *, framed=None):
    import duckdb
    from pramanyx.db.connection import security_pre
    from pramanyx.semantic.metrics import home_schema
    plan, src = case["plan"], case["source"]
    if (src["connection"] != case["connection"] or snapshots.source_fingerprint(src) != case["version"].split(".")[0]
            or not snapshots.permitted(case["connection"], src["projection"])
            or security_pre(case["connection"], "metrics.assurance", src["projection"])):
        raise ReleaseRefused("Snapshot is no longer authorized.")
    if not metric or metric.name != case["metric"] or home_schema(metric) != plan["dataset"]:
        raise ReleaseRefused("The protected definition would be removed or moved.")
    if metric.unit != plan.get("unit"):
        raise ReleaseRefused("The answer unit changed.")
    before = _parts(plan["sql"], plan)
    sql = (framed if framed is not None else
           _binding(case, metric.model_copy(update={"status": "approved"}), graph))
    after = _parts(sql, plan)
    if before[0] != after[0]:
        raise ReleaseRefused("The source table or alias changed. Review the binding.")
    missing = after[3] - {name.lower() for name, _ in src["fields"]}
    if missing:
        raise ReleaseRefused("Snapshot lacks " + ", ".join(sorted(missing)) + ".")
    with duckdb.connect(config={"enable_external_access": False, "threads": 1, "memory_limit": "128MB"}) as db:
        materialize(db, src, 0)

        def value(query):
            number = db.execute(f"SELECT {query[1]} FROM s0 {query[2]}").fetchone()[0]
            if number is None:
                raise ReleaseRefused("The replay returned NULL.")
            return Fraction(str(number))

        old = value(before)
        if old != Fraction(case["expected"]):
            raise ReleaseRefused("The original answer could not be reproduced.")
        new = value(after)
    reason = ""
    if old != new:
        reason = "The answer changed."
    elif metric.status != "approved":
        reason = "The approved definition would no longer be available."
    return {"actual": exact(new), "delta": exact(new - old), "reason": reason,
            "expression": after[1], "predicate": after[2]}


def _run(case, candidate=None, graph=None, *, agent=None):
    result = {"id": case["id"], "expected": case["expected"]}
    try:
        _receipt(case["connection"], case["id"])
        metric = candidate if candidate is not None and candidate.name == case["metric"] else _current(case)
        if "relations" in case["source"]:
            from pramanyx.semantic.grouped_assurance import replay
            if agent:
                raise ReleaseRefused("Agent framing is available only for scalar checks.")
            result.update(replay(case, metric, candidate, graph))
            result["status"] = "changed" if result["reason"] else "verified"
            return result
        if agent is not None:
            from pramanyx.custom_agents.quality import frame_protected_question
            if (agent.connection_id != case["connection"]
                    or agent.schema_scope and agent.schema_scope.casefold() != case["schema"].casefold()):
                raise ReleaseRefused("The agent would no longer cover this question.")
            sql = frame_protected_question(agent, case["agent_question"])
            result.update(_execute(case, metric, framed=sql))
        else:
            result.update(_execute(case, metric, graph))
    except ReleaseRefused as exc:
        result["status"] = "unverified"
        result["reason"] = str(exc)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "protected answer replay unavailable", counter="assurance.replay")
        result["status"] = "unverified"
        result["reason"] = ("Agent could not frame the protected question. Check model access and instructions."
                            if agent is not None else "Could not compile or reproduce the answer. Check the schema and formula.")
    return result


def _report(conn, event, rows, *, enforce=False, record=True, revision=""):
    blocked = sum(bool(r["reason"]) for r in rows)
    report = {"event": event, "at": _now(), "blocked": blocked, "rows": rows, "revision": revision}
    if rows and record:
        ledger = Ledger.default()
        key = snapshots.source_fingerprint([_key(conn), _scope()])
        history = ledger.kv_get(HISTORY, key, [])
        if any("changed_groups" in row for row in rows):
            from pramanyx.secretvault import encrypt_secret
            stored = {"sealed": encrypt_secret(json.dumps(report))}
        else:
            stored = report
        ledger.kv_put(HISTORY, key, [stored, *history[:29]])
    if enforce and blocked:
        why = next(r["reason"] for r in rows if r["reason"])
        raise ReleaseRefused(f"Release blocked by {blocked} of {len(rows)} protected answers. {why} Inspect the protected answer to review the failed checks.")
    return report


@serialized
def protect(conn, receipt):
    from pramanyx.secretvault import encrypt_secret
    from pramanyx.semantic.execution_plan import definition_digest
    from pramanyx.semantic.execution_plan import matches_receipt
    payload = _receipt(conn, receipt)
    plan = payload.get("semantic_plan") or {}
    if not matches_receipt(plan, payload, conn):
        raise ReleaseRefused("Run the approved metric again to verify the recorded plan.")
    ledger = Ledger.default()
    owner = receipt_owner()
    evidence = ledger.kv_get("answer_values_" + owner, receipt, {})
    value = evidence.get("groups", {}).get("[]")
    from pramanyx.semantic.metric_snapshot import load
    source = load(owner, evidence.get("version"))
    grouped = bool(source and "relations" in source and evidence.get("grouped"))
    if (not source or evidence.get("partial") or plan.get("owner_scope") != conn
            or plan.get("connection_id") != conn or plan.get("sql") != payload.get("sql")):
        raise ReleaseRefused("Choose a complete, verified metric answer with an accessible frozen source.")
    if grouped:
        if "selected_paths" not in plan or not plan.get("logical_plan") or any(
                dep["owner_scope"] != conn for dep in plan["dependencies"]):
            raise ReleaseRefused("The grouped answer needs scoped metric and relationship bindings.")
        value = f"{len(source['expected']['groups'])} groups"
    elif value is None or evidence.get("count") != 1 or plan.get("dependencies") or plan.get("links"):
        raise ReleaseRefused("Choose a current, single-table metric with a verified numeric result and snapshot.")
    key = snapshots.source_fingerprint([plan["metric"], plan["schema"], plan["cut"], _scope()])
    from pramanyx.ontology import release_journal
    release_journal.require_idle(conn, plan["schema"])
    entries = _cases(conn)
    if any(e["key"] == key for e in entries):
        raise ReleaseRefused("This question and filter are already protected.")
    if len(entries) >= LIMIT:
        raise ReleaseRefused("This connection has reached the protection limit.")
    meta = {"scope": _scope(), "schema": plan["schema"], "id": receipt, "metric": plan["metric"], "key": key}
    case = {**meta, "connection": conn, "source": source, "version": evidence["version"], "expected": value,
            "plan": plan, "question": payload.get("question") or plan["label"],
            "surface": payload.get("answer_surface"), "created": _now()}
    metric = _current(case)
    if not metric or metric.status != "approved" or definition_digest(metric) != plan["definition_digest"]:
        raise ReleaseRefused("The definition changed. Run the approved metric again.")
    if grouped:
        from pramanyx.semantic.metrics import approved_dependency
        from pramanyx.ontology.store import load_latest_ontology
        from pramanyx.semantic.grouped_assurance import field_contract
        graph = load_latest_ontology(conn, None if plan["schema"] == "*" else plan["schema"])
        if not graph:
            raise ReleaseRefused("The ontology is unavailable.")
        case["group_fields"] = field_contract(graph, source)
        for dep in plan["dependencies"]:
            current = approved_dependency(dep["metric"], conn, plan["schema"])
            if not current or definition_digest(current) != dep["definition_digest"]:
                raise ReleaseRefused("A dependency changed. Run the approved metric again.")
    result = _run(case)
    if result["reason"]:
        raise ReleaseRefused(result["reason"])
    if not grouped and (plan.get("ontology") is not None or plan["cut"].get("filters") or plan["cut"].get("limit")):
        from pramanyx.ontology.store import load_latest_ontology
        graph = load_latest_ontology(conn, plan["schema"] if plan["schema"] != "*" else None)
        case["fields"] = _columns(metric, graph, _parts(plan["sql"], plan)[3])
    sealed = encrypt_secret(json.dumps(case))
    dependencies = [d["metric"] for d in plan["dependencies"]]
    ledger.kv_put(STORE, _key(conn), [*entries, {**meta, "dependencies": dependencies, "sealed": sealed}])
    return _report(conn, "Protection added", [result])


@serialized
def retire(conn, receipt, reason):
    entries = _cases(conn)
    match = next((e for e in entries if e["id"] == receipt and e["scope"] == _scope()), None)
    if not match or not reason.strip():
        raise ReleaseRefused("Select a protected answer and provide a removal reason.")
    ledger = Ledger.default()
    ledger.emit("answer.protection_removed", {"connection": conn, "receipt": receipt,
                                             "by": receipt_owner(), "reason": reason.strip()}, conn_id=conn)
    ledger.kv_put(STORE, _key(conn), [e for e in entries if e != match])
    return {"removed": True}


def _impact(conn, schema, metric, case):
    """Only explicit references visible to the current reviewer. No scheduled or agent work is run."""
    from pramanyx.automations.schedules_view import metric_impact
    from pramanyx.dashboards import versions
    from pramanyx.dashboards.home import Home
    from pramanyx.kernel.ledger import RECEIPT_KINDS
    from pramanyx.security.authz import caller
    out = {"dashboards": [], "schedules": [], "questions": [], "incomplete": False}
    if case.get("agent_question"):
        out["questions"].append(case["agent_question"])
    try:
        links = metric_impact({"connection": conn, "metric": metric, "schema": schema}, {})
        out["schedules"] = [x["name"] for x in links["items"]]
        out["incomplete"] = bool(links["not_read"])
        owner = caller()
        for item in versions.of_person(conn, owner, summary=True):
            if item["retired"]:
                continue
            dashboard = versions.latest(Home(conn, owner, item["cockpit_id"])) or {}
            for element in ((dashboard.get("spec") or {}).get("elements") or {}).values():
                props = element.get("props") or {}
                if props.get("schema_name") not in (None, "", schema):
                    continue
                if (props.get("metric") == metric or metric in (props.get("pinned") or [])
                        or metric in (props.get("metrics") or [])):
                    out["dashboards"].append(item["title"])
                    break
        visible = visibility()
        recent = Ledger.default().artifacts_of_kind(list(RECEIPT_KINDS), conn_id=conn, limit=250, include_history=True)
        out["incomplete"] |= len(recent) >= 250
        for row in recent:
            if visible(row):
                p = row["payload"]
                plan = p.get("semantic_plan") or {}
                if (p.get("answer_surface") in ("Agent", "Coworker", "Ask") and plan.get("metric") == metric
                        and plan.get("schema") == schema and p.get("question") and p["question"] not in out["questions"]):
                    out["questions"].append(p["question"])
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "incomplete answer impact", counter="assurance.impact")
        out["incomplete"] = True
    return out


def dashboard(conn):
    from pramanyx.semantic.execution_plan import definition_digest
    items = []
    for e in _cases(conn):
        if e["scope"] != _scope():
            continue
        case = _open(e, conn)
        if "relations" in case["source"]:
            from pramanyx.semantic.grouped_assurance import authorized
            if not authorized(case["source"]):
                continue
        _receipt(conn, e["id"])
        m = _current(case)
        items.append({k: case[k] for k in ("metric", "schema", "expected", "id", "surface",
                                           "question", "created")} | {
            "grouped": "relations" in case["source"],
            "paired": "counterpart" in case["source"],
            "impact": _impact(conn, case["schema"], case["metric"], case),
            "predicates": m.filters if m and m.source else None,
            "versionId": case["version"], "cut": case["plan"]["cut"], "unit": case["plan"].get("unit"),
            "agent_id": case.get("agent_id"), "agent_question": case.get("agent_question"),
            "measure": m.measure if m else None, "label": m.label if m else "",
            "definition_digest": definition_digest(m) if m else "", "dataset": case["plan"]["dataset"]})
    visible = {item["id"] for item in items}
    history = Ledger.default().kv_get(HISTORY, snapshots.source_fingerprint([_key(conn), _scope()]), [])
    from pramanyx.secretvault import decrypt_secret
    reports = [json.loads(decrypt_secret(r["sealed"])) if "sealed" in r else r for r in history]
    return {"items": items, "history": [r for r in reports if all(x["id"] in visible for x in r["rows"])]}


@serialized
def check(conn, event, *, candidate=None, name=None, dataset=None, schema=None, graph=None,
          enforce=False, record=True, removed=False):
    from pramanyx.semantic.execution_plan import definition_digest
    results = []
    entries = _cases(conn)
    if graph is not None and entries:
        from pramanyx.ontology.overrides import apply_overrides, viewing
        graph = graph.model_copy(deep=True)
        with viewing("published"):
            apply_overrides(graph, conn, schema)
    for entry in entries:
        if name and entry["metric"] != name and name not in entry.get("dependencies", []):
            continue
        if schema and entry["schema"].lower() not in ("*", schema.lower()):
            continue
        if not enforce and entry["scope"] != _scope():
            continue
        case = _open(entry, conn)
        target = next((d for d in case["plan"]["dependencies"] if d["metric"] == name), case["plan"])
        if dataset and target["dataset"].lower() != dataset.lower():
            continue
        if removed:
            results.append({"id": entry["id"], "expected": case["expected"],
                            "reason": "The protected definition would be removed or moved."})
        else:
            results.append(_run(case, candidate, graph))
    return _report(conn, event, results, enforce=enforce, record=record,
                   revision=definition_digest(candidate) if candidate is not None else "")



@serialized
def link_agent(conn, receipt, agent_id, question):
    """Only an explicitly chosen, already passing agent is enrolled."""
    from pramanyx.custom_agents import get_agent
    from pramanyx.metastore import scoped_to_workspace
    from pramanyx.secretvault import encrypt_secret
    entries = _cases(conn)
    entry = next((e for e in entries if e["id"] == receipt and e["scope"] == _scope()), None)
    if not entry:
        raise ReleaseRefused("Protected question unavailable.")
    case = _open(entry, conn)
    _receipt(conn, receipt)
    if agent_id:
        agent = get_agent(agent_id)
        if (not agent or not agent.enabled or agent.connection_id != conn or not question.strip()
                or not scoped_to_workspace([agent], key="connection_id")):
            raise ReleaseRefused("Select a connected agent and provide a question.")
        if case.get("agent_id"):
            raise ReleaseRefused("Disconnect the previous check first.")
        case.update(agent_id=agent_id, agent_question=question.strip())
        _report(conn, "Agent enrolment", [_run(case, agent=agent)], enforce=True, revision=agent.config_rev)
    elif not question.strip():
        raise ReleaseRefused("A reason is required to disconnect this agent.")
    else:
        case.pop("agent_id", None)
        case.pop("agent_question", None)
    entry["sealed"] = encrypt_secret(json.dumps(case))
    entry["agent_id"] = agent_id
    ledger = Ledger.default()
    ledger.emit("answer.agent_protection", {"connection": conn, "receipt": receipt, "by": receipt_owner(),
                                          "agent": agent_id, "reason": "" if agent_id else question.strip()}, conn_id=conn)
    ledger.kv_put(STORE, _key(conn), entries)
    return {"linked": bool(agent_id)}


def check_agent(before, candidate):
    """Disabling is always allowed. Re-enabling, editing or rebinding must pass."""
    if not before.connection_id or (candidate.connection_id == before.connection_id and
                                    (not candidate.enabled or before.enabled and candidate.config_rev == before.config_rev)):
        return
    conn = before.connection_id
    rows = []
    for entry in _cases(conn):
        if entry.get("agent_id") == before.id:
            rows.append(_run(_open(entry, conn), agent=candidate))
    _report(conn, "Agent revision", rows, enforce=True, revision=candidate.config_rev)

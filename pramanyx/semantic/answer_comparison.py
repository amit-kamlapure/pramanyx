"""Compare the evidence captured for two answers. No warehouse calls or model inference."""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from fractions import Fraction

from pramanyx.kernel.ledger import RECEIPT_KINDS, Ledger
from pramanyx.org.context import current_org_id, current_session_id

MAX_GROUPS = 1000


def receipt_owner():
    from pramanyx.db.history import person_now
    from pramanyx.security.authz import caller
    identity = person_now() or caller().lower()
    return hashlib.sha256(json.dumps([current_org_id(), identity]).encode()).hexdigest()


def attribution(agent, canvas, surface):
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.workspace.context import current_workspace_id
    origin = ("Metrics" if surface == "metrics" else "Schedule" if surface == "schedule" else "Agent" if agent or surface == "agent" else "Ask" if surface == "ask_panel" else "Data Canvas" if canvas else
              "Coworker" if surface == "coworker" or (current_session_id() or "").startswith("coworker:") else "Ask")
    return {"answer_owner": receipt_owner(), "answer_surface": origin, "answer_workspace": current_workspace_id(),
            "answer_policy": result_cache_tenancy()}


def _number(value):
    try:
        n = Decimal(str(value))
        return n if n.is_finite() else None
    except InvalidOperation:
        return None


def _cell(value):
    if value is None or value == "NULL":
        return None
    n = _number(value)
    return str(n) if n is not None else str(value)


def capture(receipt_id, plan, rows, snapshot=None):
    """Keep numeric evidence out of the public receipt. Bound storage per owner."""
    if not receipt_id or rows is None:
        return
    from pramanyx.kernel.errors import tolerate
    try:
        if not plan and (len(rows) != 1 or len(rows[0]) != 1):
            return
        groups = {}
        fixture = (snapshot or {}).get("source") or {}
        grouped = "relations" in fixture
        if plan and plan.get("selected_paths") is not None and not grouped and (
                plan.get("cut", {}).get("by") or plan.get("cut", {}).get("grain")):
            # A failed or unauthorized capture cannot silently become an unencrypted baseline.
            Ledger.default().kv_put("answer_values_" + receipt_owner(), receipt_id,
                                    {"groups": {}, "partial": True, "count": len(rows),
                                     "reason": (snapshot or {}).get("reason") or plan.get("reproduction")},
                                    max_entries=2000)
            return
        for row in ([] if grouped else rows[:MAX_GROUPS]):
            if not row or isinstance(row, dict):
                return
            key = json.dumps(list(row[:-1]), default=str, ensure_ascii=False)
            if key in groups or len(key) > 512:
                return
            if row[-1] is not None and row[-1] != "NULL" and _number(row[-1]) is None:
                return
            groups[key] = _cell(row[-1])
        owner = receipt_owner()
        evidence = {"groups": groups, "count": len(rows), "partial": len(rows) > MAX_GROUPS}
        if grouped:
            typed = fixture["expected"]["groups"]
            visible = [[*["NULL" if v is None else v for v in json.loads(k)], v] for k, v in typed.items()]
            actual = [[*["NULL" if v is None else str(v) for v in r[:-1]],
                       None if r[-1] is None or r[-1] == "NULL" else str(r[-1])] for r in rows]
            evidence.update(grouped=True, partial=sorted(map(json.dumps, actual)) != sorted(map(json.dumps, visible)))
        if snapshot:
            from pramanyx.db.metric_snapshot import save
            try:
                evidence["version"] = save(owner, plan, snapshot)
                evidence["reason"] = snapshot.get("reason")
            except Exception as exc:
                tolerate(exc, "source version not saved", counter="comparison.version")
        Ledger.default().kv_put("answer_values_" + owner, receipt_id, evidence, max_entries=2000)
    except Exception as exc:
        tolerate(exc, "answer comparison values unavailable", counter="comparison.capture")


def record_metric(result, surface, snapshot=None, *, canvas_id=""):
    """Direct tool reads have no chat turn. Give them the same stable receipt as streamed answers."""
    import uuid

    from pramanyx.routers.investigations import write_answer_receipt
    plan = result.get("semantic_plan")
    if not plan:
        return result
    conn = plan["connection_id"]
    rows = result.get("rows")
    if rows is None:
        if "value" not in result:
            return result
        rows = [[result["value"]]]
    written = write_answer_receipt(
        kind="chat_answer", natural_key=f"chat:{conn}:{uuid.uuid4().hex}", question=plan["label"] or plan["metric"],
        sqls=[plan["sql"]], headline=plan["why"], schema="", connection_id=conn, schema_name=plan["schema"],
        guard_edges=[("validated_by", "guard:semantic_plan", plan["why"])],
        payload_extra={"semantic_plan": plan, "row_count": len(rows)}, surface=surface, result_rows=rows,
        source_snapshot=snapshot, canvas_id=canvas_id)
    return {**result, "receipt_id": written.get("receipt_id")}


def visibility():
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.metastore.sync import accessible_catalog_ids
    from pramanyx.security.authz import org_visible_conn_ids, require_identity_enabled
    from pramanyx.workspace.context import current_workspace_id
    org, owner, ws = current_org_id(), receipt_owner(), current_workspace_id()
    allowed, membership = org_visible_conn_ids(), accessible_catalog_ids(ws)
    local = not require_identity_enabled()
    policy = result_cache_tenancy()

    def visible(a):
        if not a or a.get("org_id") != org or a.get("kind") not in RECEIPT_KINDS:
            return False
        conn, p = a.get("conn_id"), a.get("payload")
        if not conn or not isinstance(p, dict):
            return False
        if any(ids is not None and conn not in ids for ids in (allowed, membership)):
            return False
        if "answer_workspace" in p and p["answer_workspace"] != ws:
            return False
        if p.get("answer_policy", (p.get("semantic_plan") or {}).get("policy")) != policy:
            return False
        if p.get("answer_owner"):
            return p["answer_owner"] == owner
        if local:
            return True
        # Pre-comparison receipts in a hosted install require verified conversation access.
        from pramanyx.db.history import get_chat_answer, may_see_thread, person_now
        turn = get_chat_answer(a["natural_key"].split(":")[-1]) if a["kind"] == "chat_answer" else None
        return bool(turn and turn["org_id"] == org and turn["connection_id"] == conn and turn["session_id"]
                    and may_see_thread(turn["session_id"], person_now(), single_person=False))
    return visible


def _summary(a, saved=None):
    p = a["payload"]
    plan = p.get("semantic_plan") or {}
    origin = p.get("answer_surface") or ("Agent" if p.get("agent") else "Data Canvas" if a.get("canvas_id") else "Legacy")
    groups = (saved or {}).get("groups", {})
    value = groups.get("[]")
    return {"id": a["id"], "surface": origin, "question": p.get("question") or p.get("headline") or "Answer",
            "cut": plan.get("cut"),
            "agent": (p.get("agent") or {}).get("name") if isinstance(p.get("agent"), dict) else None,
            "time": a["created_at"], "connection": a["conn_id"], "schema": plan.get("schema"),
            "value": "NULL" if "[]" in groups and value is None else value,
            "metric": plan.get("metric"), "version": plan.get("version"), "unit": plan.get("unit")}


def choices(query="", offset=0, limit=40, connection=""):
    ledger, visible = Ledger.default(), visibility()
    items = []
    store = "answer_values_" + receipt_owner()
    # A run history link addresses one receipt directly, even after the search
    # window rolls over. Use exactly the same visibility checks as comparisons.
    if not offset and query.strip():
        artifact = ledger.artifact_by_id(query.strip())
        if artifact and visible(artifact) and (not connection or artifact.get("conn_id") == connection):
            evidence, _ = _evidence(artifact)
            if connection and evidence.get("metric"):
                evidence["peers"], evidence["matching_peers"] = _recent_peers(evidence, ledger, visible)
            return {"items": [evidence], "next": None}
    for _ in range(10):
        batch = ledger.artifacts_of_kind(list(RECEIPT_KINDS), conn_id=connection or None, limit=100, offset=offset, include_history=True)
        for a in batch:
            offset += 1
            if (connection and a.get("conn_id") != connection) or not visible(a):
                continue
            item = _summary(a)
            if query.casefold().strip() in " ".join(str(x or "") for x in item.values()).casefold():
                items.append(_summary(a, ledger.kv_get(store, a["id"])))
                if len(items) == limit:
                    return {"items": items, "next": offset}
        if len(batch) < 100:
            return {"items": items, "next": None}
    return {"items": items, "next": offset}


def _recent_peers(reference, ledger, visible):
    """Newest visible receipt per other surface across retained history. A matching number alone proves no plan."""
    found, matching = {}, {}
    expected = {"Data Canvas", "Ask", "Schedule", "Coworker", "Agent"} - {reference["surface"]}
    for artifact in ledger.metric_receipts(reference["connection"], reference["metric"]):
        if artifact.get("conn_id") != reference["connection"] or not visible(artifact):
            continue
        summary = _summary(artifact)
        surface = summary["surface"]
        if (surface == reference["surface"] or surface in matching or summary["metric"] != reference["metric"]):
            continue
        # Skip unrelated history before reading any additional private values.
        if surface in found and (artifact["payload"].get("semantic_plan") or {}).get("id") != reference.get("plan_id"):
            continue
        peer, _ = _evidence(artifact)
        # A connection-wide definition may resolve "*" to a concrete schema only at execution.
        # Never pair unrelated definitions with the same local name across schemas.
        if (peer.get("schema") != reference.get("schema")
                and (not peer.get("definition_digest")
                     or peer["definition_digest"] != reference.get("definition_digest"))):
            continue
        same_plan = bool(reference["plan_verified"] and peer["plan_verified"]
                         and peer.get("plan_id") == reference["plan_id"])
        a, b = _number(reference.get("value")), _number(peer.get("value"))
        verdict = "unverified"
        if a is not None and b is not None and peer.get("unit") == reference.get("unit"):
            verdict = "equal" if a == b else "different"
        entry = {**_summary(artifact), "value": peer.get("value"), "verdict": verdict,
                 "same_plan": same_plan, "definition_digest": peer.get("definition_digest"),
                 "plan_verified": peer["plan_verified"], "source_version": peer["source_version"],
                 "plan_id": peer.get("plan_id")}
        found.setdefault(surface, entry)
        if same_plan:
            matching[surface] = entry
            if expected.issubset(matching):
                break
    return list(found.values()), list(matching.values())


def _evidence(a):
    from pramanyx.semantic.execution_plan import matches_receipt
    p = a["payload"]
    plan = p.get("semantic_plan") or {}
    saved = Ledger.default().kv_get("answer_values_" + receipt_owner(), a["id"])
    if saved and saved.get("grouped"):
        from pramanyx.semantic.metric_snapshot import load
        fixture = load(receipt_owner(), saved.get("version"))
        if fixture is None:
            saved = None
        else:
            saved = {**saved, "groups": fixture["expected"]["groups"]}
    if not saved and not p.get("answer_owner") and plan:
        from pramanyx.db.history import get_chat_answer
        turn = get_chat_answer(a["natural_key"].split(":")[-1])
        if turn and turn["org_id"] == a["org_id"] and turn["connection_id"] == a["conn_id"]:
            report = turn.get("report") or {}
            rows = report.get("rows") or []
            if plan.get("sql") and report.get("sql") == plan["sql"] and len(rows) == 1 and isinstance(rows[0], list) and len(rows[0]) == 1:
                saved = {"groups": {"[]": _cell(rows[0][0])}, "count": 1}
    return {**_summary(a, saved), "plan_verified": matches_receipt(plan, p, a["conn_id"]),
            "headline": p.get("headline"), "plan_id": plan.get("id"),
            "definition_digest": plan.get("definition_digest"), "tables": plan.get("tables") or p.get("tables"),
            "filters": plan.get("filters"), "links": plan.get("links"), "measure": plan.get("measure"),
            "source_version": (saved or {}).get("version"), "snapshot_reason": (saved or {}).get("reason"),
            "grouped": bool((saved or {}).get("grouped") and not saved.get("partial")),
            "reproduction": ("Frozen source available" if (saved or {}).get("version") else plan.get("reproduction")),
            "sql": p.get("sql"), "count": saved.get("count") if saved else p.get("row_count")}, saved


def saved_metric_sources(connection, schema, wanted, limit=250):
    """Most recent visible, exact statement per approved definition in the review window."""
    ledger, visible = Ledger.default(), visibility()
    found = {}
    for a in ledger.artifacts_of_kind(list(RECEIPT_KINDS), conn_id=connection, limit=limit, include_history=True):
        if a.get("conn_id") != connection or not visible(a):
            continue
        plan = a["payload"].get("semantic_plan") or {}
        key = plan.get("definition_digest")
        if (key not in wanted or key in found or plan.get("sql") != wanted[key]
                or (plan.get("schema") or "").casefold() != schema.casefold()):
            continue
        item, _ = _evidence(a)
        found[key] = item
    return found


def frozen_source(item):
    from pramanyx.semantic.metric_snapshot import load
    return load(receipt_owner(), item["source_version"]) if item.get("source_version") else None


def _facts(a):
    p = a["payload"]
    plan = p.get("semantic_plan") or {}
    cut = plan.get("cut") or {}
    return {"Connection": a["conn_id"], "Dataset": plan.get("schema"), "Metric": plan.get("metric"),
            "SQL dialect": plan.get("dialect"), "Label": plan.get("label"),
            "Version": plan.get("version"), "Formula": plan.get("measure"), "Unit": plan.get("unit"),
            "Filters": plan.get("filters"), "Additional filters": cut.get("filters"), "Group by": cut.get("by"),
            "Grain": cut.get("grain"), "Date column": plan.get("time_column"), "Start": cut.get("start"),
            "End (exclusive)": cut.get("end"), "As of": cut.get("as_of"), "Window": cut.get("window"),
            "Row limit": cut.get("limit"), "Tables": plan.get("tables", p.get("tables")), "Joins": plan.get("links"),
            "Period": p.get("period") if not plan else None, "Columns": p.get("columns") if not plan else None,
            "Dependencies": plan.get("dependencies"), "Ontology": plan.get("ontology"),
            "Policy fingerprint": plan.get("policy"), "Definition fingerprint": plan.get("definition_digest"),
            "Agent": p.get("agent"), "Model": p.get("model"), "Answer path": p.get("path"),
            "Corrections": p.get("corrections"), "Caveats": p.get("caveats"), "SQL": p.get("sql")}


def _explanation(before, after):
    """Describe observed changes without claiming a causal decomposition."""
    if before["Formula"] and after["Formula"] and before["Formula"] != after["Formula"]:
        def calculation(side):
            scope = f' in {side["Dataset"]}' if side["Dataset"] else ""
            return f'{side["Formula"]}{scope}'
        return f"A uses {calculation(before)}. B uses {calculation(after)}."
    reasons = []
    for label, fields in (
        ("data sources", ("Connection", "Tables", "Joins")),
        ("recorded schemas", ("Dataset",)),
        ("metrics", ("Metric", "Unit")),
        ("filters", ("Filters", "Additional filters")),
        ("time periods", ("Start", "End (exclusive)", "As of", "Window", "Period")),
        ("groupings", ("Group by", "Grain")),
        ("metric versions", ("Version", "Dependencies")),
        ("ontology versions" if before["Ontology"] and after["Ontology"] else "ontology metadata", ("Ontology",)),
        ("row limits", ("Row limit",)),
    ):
        if any(before[key] != after[key] for key in fields):
            reasons.append(label)
    if reasons:
        return "A and B use different " + ", ".join(reasons) + "."
    if before["SQL"] != after["SQL"]:
        return "The recorded SQL differs."
    return ""


def compare(left, right):
    from pramanyx.semantic.counterfactual import exact, replay

    if left == right:
        raise ValueError("Select two different answers.")
    ledger, visible = Ledger.default(), visibility()
    a, b = ledger.artifact_by_id(left), ledger.artifact_by_id(right)
    if not visible(a) or not visible(b):
        raise LookupError("Answer unavailable")
    x, old = _evidence(a)
    y, new = _evidence(b)
    before, after = _facts(a), _facts(b)
    changes = [{"field": k, "left": v, "right": after[k]} for k, v in before.items() if v != after[k]]
    aligned = bool(x["metric"] and x["metric"] == y["metric"] and all(
        before[k] == after[k] for k in ("Unit", "Group by", "Grain")))
    rows = []
    attribution_result = None
    # Distinct business labels are usually incomparable. A narrow exception
    # is two scalar row counts over the identical governed source: the
    # replay itself must confirm the same relation and both original values.
    if (old and new and x["metric"] and y["metric"] and x["metric"] != y["metric"]
            and x["source_version"] and y["source_version"]
            and set(old["groups"]) == set(new["groups"]) == {"[]"}
            and not old.get("partial") and not new.get("partial")
            and all(before[k] == after[k] for k in (
                "Connection", "Dataset", "Unit", "SQL dialect", "Tables", "Ontology", "Policy fingerprint"))
            and not any(side[k] for side in (before, after) for k in (
                "Group by", "Grain", "Joins", "Window", "Dependencies"))):
        candidate, explanation = replay(receipt_owner(), x, y, [a["payload"]["semantic_plan"], b["payload"]["semantic_plan"]])
        if candidate:
            left_input, right_input = candidate["inputs"]
            if (left_input["definition"] == right_input["definition"] == "COUNT(*)"
                    and left_input["source"] == right_input["source"]):
                rows.append({"group": [], "left": x["value"], "right": y["value"],
                             "state": "matched", "delta": candidate["total"]})
                attribution_result = candidate
    if attribution_result is not None:
        note = "Both metrics count rows of the same source. " + explanation
    elif not old or not new:
        note = "Original values are unavailable for at least one answer. Only recorded evidence can be compared."
    elif not x["metric"] or not y["metric"]:
        note = "At least one answer has no governed metric. Check the recorded SQL before comparing values."
    elif not aligned:
        note = "The metrics, units or groupings differ. A numerical change would be misleading."
    else:
        l, r = old["groups"], new["groups"]
        for key in sorted(l.keys() | r.keys()):
            v, w = _number(l.get(key)), _number(r.get(key))
            if key != "[]" and key in l and key in r and (l[key] == r[key] or (v is not None and v == w)):
                continue
            rows.append({"group": json.loads(key), "left": l.get(key), "right": r.get(key),
                         "state": "added" if key not in l else "removed" if key not in r else "matched",
                         "delta": exact(Fraction(w) - Fraction(v)) if v is not None and w is not None else None})
        if old.get("partial") or new.get("partial"):
            note = "Only the first 1,000 groups were saved. Missing groups may be outside the saved rows."
        elif not rows or all(row["state"] == "matched" and (row["left"] == row["right"] or
                             (row["delta"] is not None and Decimal(row["delta"]) == 0)) for row in rows):
            note = "The recorded results agree."
        elif x["plan_id"] == y["plan_id"] and x["plan_id"]:
            note = "The same plan returned different results. Live source changes cannot be identified without snapshots."
        else:
            note = "The plans differ. Without source snapshots, the effect of each change is unknown."
        if "[]" in l and "[]" in r:
            if x["source_version"] and y["source_version"]:
                plans = [a["payload"]["semantic_plan"], b["payload"]["semantic_plan"]]
                attribution_result, note = replay(receipt_owner(), x, y, plans)
            elif reason := x["snapshot_reason"] or y["snapshot_reason"]:
                note = reason
    return {"left": x, "right": y, "changes": changes, "rows": rows, "note": note,
            "attribution": attribution_result,
            "explanation": _explanation(before, after),
            "same_plan": bool(x["plan_id"] and x["plan_id"] == y["plan_id"])}

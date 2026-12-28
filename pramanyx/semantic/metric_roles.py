"""Stable, directed role bindings. Names are presentation, IDs and join columns are the contract."""
from pramanyx.semantic.metric_engine import NotCompiled
from pramanyx.semantic.object_query import link_problem, named_link, object_links
from pramanyx.semantic.query_planner import Planner


def _edge(h):
    return [h.rel.id, h.source.id, h.target.id, h.local_col, h.remote_col, h.label]


def selected(metric, graph, resolve, cut):
    by = cut.get("by") or []
    filters = cut.get("filters") or []
    if not by and not filters:
        return []
    from pramanyx.semantic.query_planner import metric_anchor
    anchor = metric_anchor(metric, graph, resolve)
    result = []
    for section, items in [("by", enumerate(by)), ("filters", enumerate(filters))]:
        for index, item in items:
            for slot in (["path", "value_path"] if section == "filters" else [""]):
                path = item.get(slot) if slot else item
                if not path:
                    continue
                current, edges = anchor, []
                parts = path.split(".")
                for step in parts[:-1]:
                    hop = named_link(graph, current, step)
                    if hop is None:
                        break
                    edges.append(_edge(hop))
                    current = hop.target
                else:
                    result.append({"section": section, "index": index, "slot": slot, "path": path,
                                   "anchor": anchor.id, "target": current.id, "field": parts[-1], "edges": edges})
    return result


def resolve_path(graph, selection):
    entity = graph.entities.get(selection["anchor"])
    steps = []
    for edge in selection["edges"]:
        options = [h for h in object_links(graph, entity) if _edge(h) == edge] if entity else []
        if len(options) != 1 or not options[0].to_one or link_problem(options[0]):
            raise NotCompiled("A protected relationship changed or is no longer available.")
        steps.append(options[0].name)
        entity = options[0].target
    if not entity or entity.id != selection["target"] or selection["field"] not in entity.properties:
        raise NotCompiled("A protected dimension is no longer available.")
    return ".".join([*steps, selection["field"]])


def rebind(graph, plan):
    from copy import deepcopy
    cut = deepcopy(plan["cut"])
    for role in plan["selected_paths"]:
        path = resolve_path(graph, role)
        if role["section"] == "by":
            cut["by"][role["index"]] = path
        else:
            cut["filters"][role["index"]][role["slot"]] = path
    return cut


def contract(plan):
    """A change of alias or order is harmless. Reassigning a role is not."""
    return [{k: v for k, v in s.items() if k != "path"} for s in plan["selected_paths"]]


def paired(plan, graph, metric, resolve, overlay):
    """Find the other authorized interpretation of a single role-ambiguous grouping."""
    from dataclasses import replace
    from pramanyx.semantic.execution_plan import compile_plan
    binding = plan.explain()
    cut = binding["cut"]
    selected = [s for s in binding["selected_paths"] if s["section"] == "by"]
    if len(selected) != 1 or not selected[0]["edges"] or binding["dialect"] != "duckdb":
        return plan
    role = selected[0]
    choices = [d["path"] for d in Planner(graph, resolve).dimensions(metric)
               if d["reach"] == role["target"] + "." + role["field"] and d["path"] != role["path"]]
    if len(choices) != 1:
        return plan
    alternate = compile_plan(metric, binding["connection_id"], binding["schema"], graph,
                             "duckdb", overlay=overlay, resolve=resolve, **{**cut, "by": choices})
    return replace(plan, counterpart=alternate.semantic_plan.explain())


def _context(conn, schema, metric, reach):
    from pramanyx.db.metric_snapshot import source_fingerprint
    from pramanyx.org.context import current_org_id
    from pramanyx.workspace.context import current_workspace_id
    from pramanyx.semantic.metrics import home_schema
    return source_fingerprint([current_org_id(), current_workspace_id(), conn, schema or home_schema(metric),
                               home_schema(metric), metric.name, reach])


def remember(conn, receipt, shared=False):
    """An explicit choice from a passing, scoped pair. Only an assigned owner can publish it."""
    from pramanyx.db.metric_snapshot import source_fingerprint
    from pramanyx.ontology.release import ReleaseRefused
    from pramanyx.org.context import current_org_id
    from pramanyx.security.authz import caller
    from pramanyx.semantic import assurance
    from pramanyx.semantic.ambiguity_ledger import AmbiguityResolution, save_resolution

    entry = next((e for e in assurance._cases(conn) if e["id"] == receipt and e["scope"] == assurance._scope()), None)
    if not entry:
        raise ReleaseRefused("This protected question is unavailable.")
    case = assurance._open(entry, conn)
    metric = assurance._current(case)
    if not metric or "counterpart" not in case["source"] or assurance._run(case)["reason"]:
        raise ReleaseRefused("Choose a verified pair of relationship answers.")
    who = caller().strip().lower()
    if not who or (shared and who != (metric.owner or "").strip().lower()):
        raise ReleaseRefused("The assigned metric owner must review and approve this shared choice.")
    role = next(r for r in case["plan"]["selected_paths"] if r["section"] == "by")
    subject = _context(conn, case["schema"], metric, role["target"] + "." + role["field"])
    save_resolution(AmbiguityResolution(
        connection_id=conn, org_id=current_org_id(), dim_kind="AmbiSchema", dim_facet="metric_role",
        subject=subject, subject_fingerprint=subject, person="" if shared else who,
        resolved_reading=source_fingerprint(role["edges"]), resolution_source="user",
        evidence="Explicit relationship selection from a verified protected pair"))
    return {"saved": True, "shared": shared}


def preferred(conn, schema, metric, graph, reach, choices):
    from pramanyx.db.metric_snapshot import source_fingerprint
    from pramanyx.org.context import current_org_id
    from pramanyx.security.authz import caller
    from pramanyx.semantic.ambiguity_ledger import list_resolutions

    subject = _context(conn, schema, metric, reach)
    who = caller().strip().lower()
    records = {r.person: r.resolved_reading for r in list_resolutions(conn, current_org_id())
               if r.subject == subject and r.dim_facet == "metric_role" and r.person in ("", who)}
    wanted = records.get(who) or records.get("")
    if not wanted:
        return None
    hits = []
    for d in choices:
        current = graph.entities[reach.rsplit(".", 1)[0]]
        path = []
        for rid in reversed(d["relationship_ids"]):
            links = [h for h in object_links(graph, current) if h.rel.id == rid]
            if len(links) != 1:
                break
            current = links[0].target
            reverse = [h for h in object_links(graph, current) if h.rel.id == rid]
            if len(reverse) != 1:
                break
            path.insert(0, _edge(reverse[0]))
        else:
            if source_fingerprint(path) == wanted:
                hits.append(d["path"])
    return hits[0] if len(hits) == 1 else None

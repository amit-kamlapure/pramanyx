"""Resume one ambiguous approved name, retaining the original question's restrictions."""
from __future__ import annotations

from fastapi import HTTPException

PROMPT = "Which approved metric do you mean? Use its full name."


def binding(req, connection, names):
    """Keep no candidate names or vocabulary notes on the question."""
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.db.history import person_now
    from pramanyx.db.metric_snapshot import source_fingerprint
    from pramanyx.org.context import current_org_id
    from pramanyx.semantic.execution_plan import definition_digest
    from pramanyx.workspace.context import current_workspace_id

    candidates = {name for _, _, group in names.ambiguous for name in group}
    return source_fingerprint([
        current_org_id(), current_workspace_id(), person_now(), result_cache_tenancy(),
        connection, req.schema_name or "", req.canvas_id or "", req.agent_id or "",
        sorted(definition_digest(m) for m in names.named if m.name in candidates and m.status == "approved"),
    ])


def resume(req, connection):
    """Called after the thread, agent, canvas and source checks. History from clients is never authority."""
    from pramanyx.db.history import pending_metric
    from pramanyx.semantic.metrics import resolve_metric_names

    explicit = bool(req.clarify_source == "metric_name" and req.clarify_reading and req.clarify_subject)
    pending = req._metric_parent
    chat = (req.allow_clarify or explicit) and req.session_id and not req.principal_ref
    if not explicit and (req.skip_clarify or req.clarify_source or req.clarify_reading or req.purpose
                         or req.work_mode or req.focus or req.mode or req.escalate or req.keep_going
                         or req.seed_sql or req.seed_context or req.insight_id or req.brief_period):
        return req
    if not pending and chat:
        pending = pending_metric(req.session_id)
    if not pending and not explicit:
        return req
    subject = req.clarify_subject if explicit else pending["subject"]
    detail = req.clarify_reading if explicit else req.question
    error = HTTPException(409, "Check the full approved metric name and ask again.")
    if explicit and (req.question != f"{subject} — {detail}" or
                     (chat and (not pending or subject != pending["subject"]))):
        raise error

    scope = None if req.schema_name == "*" else req.schema_name
    choices = resolve_metric_names(subject, connection, scope)
    clarified = choices.clarify(subject, detail)
    if not clarified:
        # A new question does not inherit an earlier period. A stale choice must
        # not become an unqualified scalar when a definition has disappeared.
        if explicit:
            raise error
        if len(choices.ambiguous) != 1 or (pending and pending["binding"] != binding(req, connection, choices)):
            named = resolve_metric_names(detail, connection, scope)
            if any(detail.strip().casefold() in (m.name.casefold(), (m.label or "").casefold())
                   for m in named.named):
                raise error
        return req
    if pending and pending["binding"] != binding(req, connection, choices):
        raise error
    resolved = req.model_copy(update={"question": clarified, "clarify_reading": "", "clarify_subject": "",
                                      "clarify_source": "", "skip_clarify": False})
    resolved._metric_resumed = True
    return resolved


def read_cut(question, metric, connection, schema):
    """Only an entirely compiled reading can answer a qualified choice without more input."""
    from dataclasses import replace

    from pramanyx.agent.grounding import dialect_of
    from pramanyx.agent.structured_reading import read
    from pramanyx.routers.ontology import served_ontology_graph
    from pramanyx.semantic.execution_plan import definition_digest, read_statement
    from pramanyx.semantic.metric_engine import runner
    from pramanyx.semantic.metric_structure import structured
    from pramanyx.semantic.metrics import approved_dependency

    reading = read(question, connection, schema_scope=schema, dialect=dialect_of(connection))
    if not reading or not reading.complete or reading.metric != metric.name or not reading.reference:
        return None
    reference = reading.reference
    plan = reference.semantic_plan
    if not plan or plan.explain()["definition_digest"] != definition_digest(metric):
        return None
    cut = plan.explain()["cut"]
    if not cut or not (reference.by or reference.grain or reference.start or reference.narrowed):
        return None
    if structured(metric):
        graph = served_ontology_graph(connection, schema)
        if not graph:
            return None
        snapshot = {}
        with runner(connection, schema, graph, snapshot=snapshot) as run:
            compiled, columns, rows = run(
                metric, resolve=lambda name: approved_dependency(name, connection, schema), **cut)
        bound = replace(compiled.semantic_plan, snapshot=snapshot)
    else:
        bound, rows = read_statement(metric, connection, schema, **cut)
        columns = [metric.name]
    if not bound or bound.sql != plan.sql:
        raise ValueError("The approved statement changed during clarification.")
    return bound, columns, rows, reading

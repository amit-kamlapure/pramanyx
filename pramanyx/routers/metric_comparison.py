"""Read two approved measures and their optional breakdown under one source scope."""

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict

from pramanyx.db.admission import reserve
from pramanyx.db.connection import result_cache_tenancy
from pramanyx.ontology.vocabulary import format_for
from pramanyx.semantic import metric_engine
from pramanyx.semantic.comparison_snapshot import ComparisonInterrupted, ComparisonSnapshot
from pramanyx.semantic.execution_plan import definition_digest
from pramanyx.semantic.metric_structure import groupable
from pramanyx.semantic.metrics import home_schema, same_dataset
from pramanyx.semantic.object_query import ObjectQueryRefused
from pramanyx.semantic.query_planner import Planner

router = APIRouter()


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    definition_digest: str


class MetricComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conn_id: str
    schema_name: str | None = None
    metrics: tuple[Selection, Selection]
    dimension: str | None = None


def _changed():
    return HTTPException(409, "Access or an approved definition changed. Refresh Metrics and compare again.")


@router.post("/metrics/compare", dependencies=[Depends(reserve)])
def compare_metrics(req: MetricComparisonRequest, response: Response):
    from pramanyx.routers.metrics import metric_for_read
    from pramanyx.routers.ontology import served_ontology_graph

    response.headers["Cache-Control"] = "private, no-store"
    cid, schema = req.conn_id, req.schema_name
    left, right = req.metrics
    if left.name == right.name:
        raise HTTPException(422, "Choose two different approved metrics.")

    def resolve(name):
        return metric_for_read(name, cid, schema)

    pair = (resolve(left.name), resolve(right.name))
    for selection, m in zip(req.metrics, pair):
        if (
            not m
            or m.status != "approved"
            or m.connection != cid
            or definition_digest(m) != selection.definition_digest
            or not groupable(m)[0]
        ):
            raise _changed()
    graph = served_ontology_graph(cid, schema)
    if (
        graph is None
        or not same_dataset(home_schema(pair[0]), home_schema(pair[1]))
        or (schema and not same_dataset(schema, graph.schema_name))
    ):
        raise HTTPException(422, "Choose two measures from the same dataset with a published ontology.")

    planner = Planner(graph, resolve)
    snapshot = ComparisonSnapshot()
    policy = result_cache_tenancy()
    revisions = {s.name: s.definition_digest for s in req.metrics}

    def read(run, metric, by):
        compiled, columns, rows = run(metric, resolve=planner.resolve, by=by, limit=201)
        plan = compiled.semantic_plan.explain()
        if (
            plan["policy"] != policy
            or plan["connection_id"] != cid
            or plan["metric"] != metric.name
            or plan["definition_digest"] != revisions[metric.name]
        ):
            raise _changed()
        for dep in plan["dependencies"]:
            if revisions.setdefault(dep["metric"], dep["definition_digest"]) != dep["definition_digest"]:
                raise _changed()
        if len(rows) > 200:
            raise HTTPException(422, "Over 200 groups. Choose a smaller breakdown or compare totals.")
        if len(columns) != 1 + len(by) or (not by and len(rows) != 1):
            raise HTTPException(422, "Unexpected result shape. Check the measure under Grouped.")
        snapshot.statements.append(compiled.sql)
        unit, why = metric_engine.unit_of(metric, planner.resolve)
        fmt = format_for(cid, "metric:" + metric.name)
        return dict(
            metric=metric.name,
            label=metric.label,
            unit=unit,
            unit_why=why,
            format=fmt.to_dict() if fmt else None,
            by=by,
            grain=None,
            columns=columns,
            rows=rows,
            caveats=compiled.caveats,
            links=compiled.links,
            sql=compiled.sql,
            semantic_plan=plan,
        )

    try:
        if req.dimension:
            common = {planner.anchor(m).id for m in pair}
            if len(common) != 1 or not all(
                any(d["path"] == req.dimension and not d.get("via") for d in planner.dimensions(m))
                for m in pair
            ):
                raise HTTPException(422, "Select a shared breakdown.")
        with metric_engine.runner(cid, schema, graph, comparison=snapshot) as run:
            reads = []
            for metric in pair:
                entry = {"total": read(run, metric, [])}
                if req.dimension:
                    entry["groups"] = read(run, metric, [req.dimension])
                    if (
                        entry["groups"]["semantic_plan"]["dependencies"]
                        != entry["total"]["semantic_plan"]["dependencies"]
                    ):
                        raise _changed()
                reads.append(entry)
        for name, expected_hash in revisions.items():
            latest = resolve(name)
            if not latest or latest.status != "approved" or definition_digest(latest) != expected_hash:
                raise _changed()
        if result_cache_tenancy() != policy:
            raise _changed()
    except HTTPException:
        raise
    except (metric_engine.NotCompiled, ObjectQueryRefused) as exc:
        raise HTTPException(422, "These metrics cannot be compared for this breakdown.") from exc
    except ComparisonInterrupted as exc:
        raise HTTPException(
            409, "The source changed or the transaction was interrupted. Compare again."
        ) from exc
    except Exception as exc:
        raise HTTPException(
            502, "Could not verify the complete comparison. Check the source and retry."
        ) from exc
    return {"consistency": snapshot.mode, "reads": reads}

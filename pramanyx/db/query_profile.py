"""Bounded physical telemetry from the actual DuckDB statement, never a second execution."""
from __future__ import annotations

import json
import re
import time

from pramanyx.kernel.errors import tolerate


def run(db, attempt, sql, *, bound=False):
    from pramanyx.db.connection import heal_duckdb_refusal
    from pramanyx.db.doors import statement_is_internal
    enabled = False
    if db is not None and not statement_is_internal() and hasattr(db, "get_profiling_information"):
        try:
            db.execute("SET enable_profiling='no_output'")
            enabled = True
        except Exception as exc:
            tolerate(exc, "Query profile unavailable", counter="profile.unavailable")
    start = time.monotonic()
    try:
        result = heal_duckdb_refusal(attempt(sql), sql, attempt)
        elapsed = (time.monotonic() - start) * 1000
        profile = None
        if enabled and not result.error:
            try:
                data = db.get_profiling_information()
                if len(data) <= 2_000_000:
                    profile = physical(json.loads(data), result.sql, bound)
            except Exception as exc:
                tolerate(exc, "No physical counters for this query", counter="profile.unavailable")
        return result, elapsed, profile
    finally:
        if enabled:
            try:
                db.disable_profiling()
            except Exception as exc:
                tolerate(exc, "Could not reset query profiling", counter="profile.reset")


def physical(raw, sql, bound=False):
    import duckdb
    from pramanyx.sql.params import render_for_engine
    statement = render_for_engine(sql, "duckdb") if bound else sql
    if raw.get("query_name") != statement or not raw.get("children"):
        return None  # e.g. a pinned snapshot or an auxiliary driver query
    nodes = []

    def visit(node, parent):
        if len(nodes) >= 512:
            raise ValueError("Operator limit exceeded")
        key = len(nodes) + 1
        info = node.get("extra_info", {})
        # Never retain arbitrary engine metadata, file paths or bound value expansions.
        details = {k: str(v)[:350] for k, v in info.items() if k in (
            "Type", "Join Type", "Estimated Cardinality", "Groups", "Aggregates",
            "Projections", "Order By", "Conditions", "Filters", "Function") and not bound}
        nodes.append(dict(id=key, parent=parent, name=node["operator_name"].strip(),
                          rows=node.get("operator_cardinality"), scanned=node.get("operator_rows_scanned"),
                          ms=node["operator_timing"] * 1000, bytes=node.get("result_set_size"),
                          peak=node.get("system_peak_buffer_memory"), details=details))
        for child in node.get("children", []):
            visit(child, key)
    for child in raw["children"]:
        visit(child, None)
    result = dict(engine="DuckDB " + duckdb.__version__, nodes=nodes,
                  latency=raw["latency"] * 1000, cpu=raw["cpu_time"] * 1000,
                  peak=raw.get("system_peak_buffer_memory"), spill=raw.get("system_peak_temp_dir_size"),
                  scanned=raw.get("cumulative_rows_scanned"), read=raw.get("total_bytes_read"),
                  written=raw.get("total_bytes_written"), returned=raw.get("rows_returned"))
    return json.dumps(result, separators=(",", ":"), allow_nan=False)


def _outside_stages(job, stages):
    """Job wall time outside the union of complete stage intervals, in milliseconds."""
    start, end = getattr(job, "started", None), getattr(job, "ended", None)
    if not stages or start is None or end is None or start > end:
        return None
    spans = []
    for stage in stages:
        if stage.start is None or stage.end is None or stage.end < stage.start:
            return None
        spans.append((max(start, stage.start), min(end, stage.end)))
    cursor = start
    covered = 0.0
    for left, right in sorted(spans):
        if right > max(left, cursor):
            covered += (right - max(left, cursor)).total_seconds()
            cursor = right
    return max(0.0, (end - start).total_seconds() - covered) * 1000


def driver_id(cursor, property_name, *, pattern=None):
    """Accept a single documented identifier, never a handle, SQL or a driver error."""
    from pramanyx.db.doors import statement_is_internal
    from pramanyx.trust.warehouse_receipt import statement_id
    if statement_is_internal():
        return None
    try:
        value = getattr(cursor, property_name, None)
    except Exception:
        return None
    if pattern is None:
        return statement_id(value)
    return value if type(value) is str and re.fullmatch(pattern, value) else None


def driver_profile(engine, native_id):
    """An identifier links a statement. It supplies no plan or engine timing."""
    if native_id:
        return json.dumps(dict(engine=engine, native_id=native_id, nodes=[]))
    return None


def bigquery(job, fetch_ms):
    """Read the completed job's local counters. No reload, stage text or query parameters."""
    native_id = driver_id(job, "job_id", pattern=r"[a-zA-Z0-9_-]{1,1024}")
    try:
        def elapsed(start, end):
            if start is not None and end is not None and end >= start:
                return (end - start).total_seconds() * 1000
            return None

        stages = list(getattr(job, "query_plan", None) or [])
        # QueryPlanEntry.entry_id is a string, input_stages contains integers.
        # Incomplete plans must not erase job-level counters or imply false edges.
        try:
            indexed = {int(stage.entry_id): stage for stage in stages} if len(stages) <= 512 else {}
            if len(indexed) != len(stages):
                indexed = {}
            consumers = {key: [] for key in indexed}
            for key, stage in indexed.items():
                for source in stage.input_stages:
                    consumers[int(source)].append(key)
        except (TypeError, ValueError, KeyError):
            indexed = {}
        nodes = []
        for key, stage in indexed.items():
            parents = consumers[key]
            details = {}
            if stage.slot_ms is not None:
                details["Slot milliseconds"] = str(stage.slot_ms)
            nodes.append(dict(id=key, name="Stage " + str(key),
                              parent=parents[0] if parents else None, parents=parents,
                              ms=elapsed(stage.start, stage.end), rows=stage.records_written,
                              scanned=stage.records_read, bytes=None, peak=None, details=details))
        return json.dumps(dict(engine="BigQuery", native_id=native_id, nodes=nodes, fetch=fetch_ms,
                               outside_stages=_outside_stages(job, indexed.values()),
                               latency=elapsed(getattr(job, "started", None), getattr(job, "ended", None)),
                               processed=getattr(job, "total_bytes_processed", None),
                               cache=getattr(job, "cache_hit", None), slots=getattr(job, "slot_millis", None)),
                          allow_nan=False)
    except Exception as exc:
        tolerate(exc, "Job counters unavailable", counter="profile.unavailable")
        return driver_profile("BigQuery", native_id)


def calculation(sql, conn, schema, dialect):
    """Bind references to approved definitions at dispatch. Manual SQL stays manual."""
    try:
        import sqlglot
        from sqlglot import exp

        from pramanyx.semantic.metrics import home_schema, list_metrics
        from pramanyx.sql.metric_filter_guard import measure_of, same_formula

        tree = sqlglot.parse_one(sql, read=dialect)
        if not isinstance(tree, exp.Select) or not tree.find(exp.AggFunc):
            return None
        tables = list(tree.find_all(exp.Table))
        refs = []
        for m in list_metrics(connection_id=conn) or []:
            if m.status != "approved" or m.connection not in (conn, "*"):
                continue
            measure = measure_of(m.sql, dialect)
            if not measure:
                continue
            # A matching aggregate is a comparison candidate, never proof of the same population.
            dataset = home_schema(m)
            if not any(t.name in measure["tables"] and (dataset == "*" or (t.db or schema).casefold() == dataset.casefold())
                       for t in tables):
                continue
            if any(same_formula(a.sql(dialect=dialect), measure["formula"], dialect)
                   for a in tree.find_all(exp.AggFunc)):
                refs.append(dict(name=m.name, version=m.version, schema=dataset, owner=m.connection))
        def clauses(kind):
            return [node.sql(dialect=dialect) for node in tree.find_all(kind)]
        value = json.dumps(dict(metrics=refs, groups=clauses(exp.Group), filters=clauses(exp.Where),
                                joins=clauses(exp.Join)), separators=(",", ":"))
        return value if len(value) <= 24000 else None
    except Exception as exc:
        tolerate(exc, "Statement calculation unavailable", counter="profile.calculation")
        return None

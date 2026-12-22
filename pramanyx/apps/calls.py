"""Every call a custom app's page makes, answered in one place (Arc CA, CA-2).

A page asks through the `Pramanyx` SDK; the SDK posts the call to its host; the host — the web app around the frame, or the
test's headless browser (`apps/test.py`) — hands it here. Each call is answered by the door the platform already answers it
with, so a page reads what its reader may read and nothing else:

    query    an object query (`ObjectQuery`) through the object door: row policies, masked properties, the guards
    metric   a governed metric by breakdown, grain, period and window, through the metric engine
    rows     a page of the objects behind a figure (`ObjectListing`) through the listing door
    values   the values a property takes, for a filter's choices — an object query counting by it
    catalog  what there is to ask for: entities, their properties and links, segments, verified metrics

Every answer carries what it was answered from: the statement that ran, and whether a governed metric was used. A refusal
is an answer too (``{"ok": false, "error": …}``), in the words the door gave, so the page — and the model that wrote it — can
say it or fix it. Nothing here runs SQL a page wrote: a page has no way to write any.
"""
from __future__ import annotations

from typing import Any, Optional

OPS = ("query", "metric", "rows", "values", "catalog", "funnel", "cohort", "sql")

#: The most rows one call returns: a page draws figures, it does not export a table (`rows` pages for more).
MAX_ROWS = 5000


def _cut(said: dict, asked: Optional[int]) -> dict:
    """An answer asked for one row more than its limit, trimmed back: truncated exactly when there was more. A page's own
    limit is the platform's to keep honest — a grouped answer cut at it is a sample (2026-12-02: Funnel Studio's funnel was
    worked out from one day's first 1,000 event rows, which the platform never said were cut)."""
    if asked and len(said.get("rows") or []) > asked:
        said["rows"] = said["rows"][:asked]
        said["truncated"] = True
    return said


class CallRefused(ValueError):
    """A call the page made that cannot be answered as asked — said back to the page in these words."""


def _rows_of(out: Any) -> dict:
    """The parts of a door's answer a page reads: columns, rows, the statement, and what it was answered from."""
    if not isinstance(out, dict):
        raise CallRefused("the platform gave no answer")
    if out.get("path") == "refused":
        available = out.get("available")
        more = f" What there is: {', '.join(map(str, available))[:400]}." if available else ""
        raise CallRefused(str(out.get("refused") or out.get("reason") or "the query was refused") + more)
    if out.get("error"):
        raise CallRefused(f"the query ran and failed: {out['error']}")
    rows = list(out.get("rows") or [])
    # the listing door's header is `names` (its `columns` are what was asked for, without the key it leads with)
    columns = out.get("names") or out.get("columns") or []
    said = {
        "columns": [c if isinstance(c, str) else str((c or {}).get("name") or c) for c in columns],
        "rows": rows[:MAX_ROWS],
        "truncated": len(rows) > MAX_ROWS or bool(out.get("truncated")),
        "sql": str(out.get("sql") or ""),
    }
    for key in ("dialect", "plan", "unit", "unit_why", "label", "format", "release", "object_type", "total", "caveats",
                "completeness", "said", "masked", "withheld", "by_column", "kind", "funnel", "cohort", "units"):
        if out.get(key) not in (None, "", []):
            said[key] = out[key]
    return said


def dispatch(connection_id: str, op: str, args: Optional[dict], *, schema_name: Optional[str] = None) -> dict:
    """Answer one call. Returns ``{"ok": True, "result": …}`` or ``{"ok": False, "error": "<why, in words>"}``; it never
    raises for a call a page got wrong."""
    args = dict(args or {})
    if op == "metric" and "worker_receipt" in args:
        return {"ok": False, "error": "Read saved samples through Workers. A live metric cannot replace a receipt."}
    if op not in OPS:
        return {"ok": False, "error": f"Pramanyx has no call named {op!r}. The calls are: {', '.join(OPS)}."}
    try:
        return {"ok": True, "result": _answer(connection_id, op, args, schema_name)}
    except CallRefused as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a page is told what failed; the platform logs it
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, f"a custom app's {op} call failed; the page is told", counter="apps.call", conn_id=connection_id)
        detail = getattr(exc, "detail", None)
        return {"ok": False, "error": str(detail if detail else f"{type(exc).__name__}: {exc}")[:600]}


def _followed(connection_id: str, schema_name: Optional[str], entity: str, focus: list) -> tuple[list[dict], list[dict]]:
    """The canvas's filters, followed from an object query's own entity across to-one links (`focus_paths`): the path
    filters it adds, and the filters no walk reached, each with why."""
    from pramanyx.dashboards import focus_paths as FP
    paths = FP.Paths(connection_id, schema_name)
    start = paths.entity_of(entity)
    if not start:
        return [], [{**f, "why": f"{entity} is not an entity of this connection"} for f in focus if isinstance(f, dict)]
    return FP.filters_for(paths, start, [f for f in focus if isinstance(f, dict)])


def _compared_query(query: Any, compare: str, connection_id: str, schema_name: Optional[str]) -> dict:
    """An object query read over its period and over the period it is compared with, side by side, its rows put
    together on the groups they share (`metric_set.compared`)."""
    from concurrent.futures import ThreadPoolExecutor

    from pramanyx.apps import metric_set as MS
    from pramanyx.routers.objects import post_object_query
    try:
        shift = MS.shift_of(compare, query.start, query.end)
    except MS.SetRefused as exc:
        raise CallRefused(str(exc)) from exc
    start, end = MS.back_period(query.start, query.end, shift)
    back_q = query.model_copy(update={"start": start, "end": end})

    def run(q: Any) -> dict:
        asked = q.limit
        q = q.model_copy(update={"limit": asked + 1}) if asked else q
        return _cut(_rows_of(post_object_query(q, connection_id=connection_id, schema_name=schema_name,
                                               execute=True, domain=None)), asked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        now_f, back_f = pool.submit(run, query), pool.submit(run, back_q)
        now, back = now_f.result(), back_f.result()
    return MS.compared(now, back, len(query.by) + (1 if query.grain else 0), bool(query.grain), compare, shift)


def _answer(connection_id: str, op: str, args: dict, schema_name: Optional[str]) -> Any:
    # Arc CA, one canvas — the filters of the canvas an app is placed on, said as a table and a column: followed into
    # each call the way a dashboard's own pieces follow them, and what could not be followed said in the answer
    focus = args.pop("focus", None) if op in ("query", "rows", "metric", "funnel", "cohort") else None
    focus = [f for f in focus if isinstance(f, dict)] if isinstance(focus, list) else []
    if focus and op in ("query", "rows", "funnel", "cohort"):
        added, unfollowed = _followed(connection_id, schema_name, str(args.get("object_type") or args.get("entity") or ""), focus)
        args = {**args, "filters": list(args.get("filters") or []) + added}
        out = _answer(connection_id, op, args, schema_name)
        if unfollowed:
            from pramanyx.dashboards.focus_paths import said
            out["unfollowed"] = said(unfollowed)
        return out
    if op == "metric" and focus:
        args = {**args, "_focus": focus}
    from pydantic import ValidationError
    if op == "catalog":
        from pramanyx.routers.objects import get_object_catalog
        return get_object_catalog(connection_id=connection_id, schema_name=schema_name, domain=None)
    if op in ("query", "values"):
        from pramanyx.routers.objects import post_object_query
        from pramanyx.semantic.object_query import ObjectQuery
        if op == "values":
            path = str(args.get("path") or "")
            if not path or "." not in path:
                raise CallRefused("values needs a property path, like 'Order.status' or 'Order.user.country'")
            args = {"object_type": path.split(".", 1)[0], "by": [path.split(".", 1)[1]],
                    "measures": [{"agg": "count", "name": "count"}], "order_by": "count", "descending": True,
                    "limit": int(args.get("limit") or 200)}
        compare = args.pop("compare", None) if op == "query" else None
        fitted = args.pop("fit", None) if op == "query" else None
        try:
            query = ObjectQuery.model_validate(args)
        except ValidationError as exc:
            raise CallRefused(_said(exc)) from exc
        if isinstance(fitted, dict):
            # how one measure moves with another within each of its first group, worked out where the rows live
            # (`semantic/fits.py`) — every row read, the connection's row budget never deciding how many
            from pramanyx.routers.objects import object_fit
            return _rows_of(object_fit({"query": args, "fit": fitted}, connection_id, schema_name))
        if compare:
            return _compared_query(query, compare, connection_id, schema_name)
        asked = query.limit
        if asked:                                  # one more than asked: whether there was more is known, not guessed
            query = query.model_copy(update={"limit": asked + 1})
        out = _cut(_rows_of(post_object_query(query, connection_id=connection_id, schema_name=schema_name,
                                              execute=True, domain=None)), asked)
        if op == "query" and query.by:
            # what a click on one of its groups cuts a canvas by: the table and the column its first grouping ends on
            from pramanyx.dashboards import focus_paths as FP
            paths = FP.Paths(connection_id, schema_name)
            start = paths.entity_of(query.object_type)
            column = paths.column_of(start, query.by[0]) if start else None
            if column:
                out["by_column"] = column
        return out
    if op == "sql":
        return _own_sql(connection_id, args)
    if op in ("funnel", "cohort"):
        # Funnels and cohorts (`semantic/journeys.py`): worked out where the rows live, over all of them — a page, a
        # canvas query and a query view ask for one the same way, and read the same answer
        from pramanyx.routers.objects import post_object_cohort, post_object_funnel
        door = post_object_funnel if op == "funnel" else post_object_cohort
        out = _rows_of(door(dict(args), connection_id=connection_id, schema_name=schema_name, execute=True))
        return out
    if op == "rows":
        from pramanyx.routers.objects import post_object_listing
        from pramanyx.semantic.object_query import ObjectListing
        try:
            listing = ObjectListing.model_validate(args)
        except ValidationError as exc:
            raise CallRefused(_said(exc)) from exc
        asked = getattr(listing, "limit", None)
        if asked:
            listing = listing.model_copy(update={"limit": asked + 1})
        return _cut(_rows_of(post_object_listing(listing, connection_id=connection_id, schema_name=schema_name,
                                                 execute=True)), asked)
    # metric
    from fastapi import HTTPException

    from pramanyx.routers.metrics import answer_metric
    name = str(args.get("metric") or args.get("name") or "")
    if not name and not args.get("metrics") and not args.get("counts"):
        raise CallRefused("metric needs the metric's name, as the catalog lists it")
    by_arg = args.get("by")
    if isinstance(by_arg, str):                  # a split a reader chooses arrives as one path
        args = {**args, "by": [by_arg] if by_arg else []}

    def one(metric: str, by: list, grain, start, end, extra: Optional[list] = None) -> dict:
        try:
            got = answer_metric(metric, connection_id, schema_name=schema_name, by=by, grain=grain, start=start, end=end,
                                filters=[*(args.get("filters") or []), *(extra or [])] or None, window=args.get("window"),
                                limit=int(args.get("limit") or 1000) + 1, focus=args.get("_focus"),
                                as_of=_same_age(args.get("end"), end)
                                or (str(args["as_of"]) if args.get("as_of") and end == args.get("end") else None))
        except ValidationError as exc:
            raise CallRefused(_said(exc)) from exc
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"why": exc.detail}
            raise CallRefused(str(detail.get("why") or detail.get("detail") or detail)) from exc
        return got

    if args.get("metrics") or args.get("compare") or args.get("with_whole") or args.get("counts"):
        # governed metrics side by side, against another period and against the whole (`apps/metric_set.py`)
        from pramanyx.apps import metric_set as MS
        # objects counted beside the metrics, on the same groups (2026-12-03, Fulfilment Ops Command: each centre's orders
        # shipped beside its breach rates): each a name, the objects, the time they are counted on and how
        counts = {str(c.get("name")): c for c in (args.get("counts") or []) if isinstance(c, dict) and c.get("name")}
        names = [str(m) for m in (args.get("metrics") or [name])] + [n for n in counts if n not in (args.get("metrics") or [])]
        names = [n for n in names if n]

        def entity_of(paths: Any, metric: str) -> Any:
            from pramanyx.dashboards import focus_paths as FP
            from pramanyx.routers.metrics import metric_of
            if metric in counts:
                return paths.entity_of(str(counts[metric].get("object_type") or ""))
            return FP.entity_of_metric(paths, metric_of(metric, connection_id, schema_name))

        def translate(metric: str, by: list) -> list:
            if not by:
                return []
            from pramanyx.dashboards import focus_paths as FP
            paths = FP.Paths(connection_id, schema_name)
            start = entity_of(paths, names[0])
            mine = entity_of(paths, metric)
            out, members, refused = [], [], ""
            for p in by:
                col = paths.column_of(start, p) if start else None
                path, why = paths.path_to(mine, col["table"], col["column"]) if col and mine else ("", "its column could not be read")
                if not path and not refused:
                    refused = f"{metric} cannot be read by {p}: {why}"
                out.append(path)
                members.append(paths.member_path(mine, col["table"], col["column"]) if col and mine else "")
            if not refused:
                return out
            # grouped, each row would count twice: read once per group, kept to the group's members (`metric_set`)
            if all(members):
                return {"each": members}
            raise CallRefused(refused)

        def read_one(metric: str, by: list, grain, start, end, filters: Optional[list] = None) -> dict:
            if metric in counts:
                c = counts[metric]
                measure = {"name": metric, "agg": str(c.get("agg") or "count"), **({"path": c["path"]} if c.get("path") else {})}
                q = {"object_type": c.get("object_type"), "by": by, "measures": [measure],
                     **({"time": c["time"], "grain": grain or "", "start": start or "", "end": end or ""} if c.get("time") else {}),
                     **({"filters": filters} if filters else {}), "limit": int(args.get("limit") or 1000)}
                got = _answer(connection_id, "query", q, schema_name)
                return {**got, "unit": "count", "label": str(c.get("label") or metric),
                        "truncated": bool(got.get("truncated"))}
            got = one(metric, by, grain, start, end, filters)
            rows = _rows_of(got)
            return {**rows, "unit": got.get("unit"), "label": got.get("label"),
                    "truncated": len(rows.get("rows") or []) > int(args.get("limit") or 1000),
                    **({"by_column": got["by_column"]} if got.get("by_column") else {})}
        try:
            return MS.read({**args, "metrics": names}, read_one, translate)
        except MS.SetRefused as exc:
            raise CallRefused(str(exc)) from exc
    out = one(name, args.get("by") or [], args.get("grain"), args.get("start"), args.get("end"))
    said = _cut(_rows_of(out), int(args.get("limit") or 1000))
    from pramanyx.apps.metric_set import as_fraction, unit_of, whole_percent
    if whole_percent(str(out.get("unit") or "")) and name in (said.get("columns") or []):
        at = list(said["columns"]).index(name)   # a percent of 100 read as the fraction every rate on a canvas is
        said["rows"] = [[*r[:at], as_fraction(r[at], "percent 0-100"), *r[at + 1:]] for r in said.get("rows") or []]
    if unit_of(str(out.get("unit") or "")):
        said["units"] = {name: unit_of(str(out.get("unit") or ""))}
    if out.get("unfollowed"):
        from pramanyx.dashboards.focus_paths import said as unfollowed_said
        said["unfollowed"] = unfollowed_said(out["unfollowed"])
    said["metric"] = name
    said["governed"] = True
    return said


def _same_age(asked_end: Any, read_end: Any) -> Optional[str]:
    """The day a period compared with is read as of: as old as the period asked is today — its end moved back as far as
    the period was — so a month's returns are never counted against a month that had longer to collect them, as the
    Metrics page reads its comparisons (`briefing/ranges.RangeSpec.windows`). None for the period asked itself: today."""
    from datetime import date, timedelta

    from pramanyx.kernel.clock import person_clock, today_for
    try:
        asked, read = date.fromisoformat(str(asked_end)[:10]), date.fromisoformat(str(read_end)[:10])
    except (TypeError, ValueError):
        return None
    if read >= asked:
        return None
    return (read + max(today_for(person_clock()) - asked, timedelta(0))).isoformat()


#: The SQL type a value of each kind is, by dialect — what a value holding nothing is written as a NULL of.
_NULL_TYPES = {
    "text": {"bigquery": "STRING", "": "VARCHAR"}, "list": {"bigquery": "STRING", "": "VARCHAR"},
    "date": {"": "DATE"}, "number": {"bigquery": "FLOAT64", "postgres": "DOUBLE PRECISION", "": "DOUBLE"},
    "days": {"bigquery": "INT64", "": "INTEGER"}, "yesno": {"bigquery": "BOOL", "": "BOOLEAN"},
}


def typed_null(kind: str, dialect: str) -> str:
    """A NULL of a value's type in the connection's dialect, so a comparison with it is a comparison every engine takes;
    a bare NULL where the kind is not known."""
    types = _NULL_TYPES.get(kind)
    if not types:
        return "NULL"
    d = (dialect or "").lower()
    return f"CAST(NULL AS {types.get(d) or types.get('postgres' if d.startswith('postgres') else '') or types['']})"


def _own_sql(connection_id: str, args: dict) -> dict:
    """A canvas query written as SQL (2026-12-03, the user: a query "must be editable with AI feature of NL2SQL just like in
    the editor"): run as a person's own query is (`routers/dashboards._read_query`) — through the connection's own door,
    read-only, the tables a row policy holds refused, stopped after the connection's time limit — with each canvas value
    it reads as ``{{name}}`` bound by the engine, never pasted in. Up to `MAX_ROWS` rows come back, said when cut."""
    from pramanyx.dashboards import pieces, queries
    from pramanyx.db.connection import open_connection_for
    sql = str(args.get("sql") or "").strip()
    if not sql:
        raise CallRefused("the query has no SQL yet")
    run_sql, params = sql, None
    values = args.get("values") if isinstance(args.get("values"), dict) else {}
    # a value holding nothing — a reader's selection with nothing picked — is NULL in the statement, so the SQL says what
    # nothing means: `({{centre}} IS NULL OR dc.name = {{centre}})` reads every centre until one is picked (2026-12-03).
    # NULL is the platform's own word put in, never what a reader typed
    empty = {n for n in queries.params_of(sql) if isinstance(values.get(n), dict) and values[n].get("value") in (None, "", [])}
    if empty:
        quoted = queries.quoted_params(sql)
        if quoted:                                   # inside quotes it would be the word NULL: refused, as `bind` refuses it
            raise CallRefused(f"{{{{{quoted[0]}}}}} is written inside quotes or a comment, where it is read as those words "
                              f"and never as the value. Write it bare: WHERE country = {{{{{quoted[0]}}}}}.")
    db = open_connection_for(connection_id)
    try:
        dialect = queries.dialect_of(db)
        if empty:
            # a NULL of the value's own type: BigQuery refuses `dc.name = NULL` ("Operands of = cannot be literal NULL")
            # where it takes `dc.name = CAST(NULL AS STRING)` (2026-12-03, Fulfilment ops' backlog written by hand)
            kinds = {n: str((values.get(n) or {}).get("kind") or "") for n in empty}
            run_sql = queries.PARAM.sub(lambda m: typed_null(kinds[m.group(1)], dialect) if m.group(1) in empty else m.group(0), run_sql)
        if queries.params_of(run_sql):
            try:
                run_sql, params = queries.bind(run_sql, {k: v for k, v in values.items() if k not in empty})
            except queries.Refused as exc:
                raise CallRefused(str(exc)) from exc
        tables = queries.tables_of(sql, dialect)
        try:
            graph = pieces.served_graph(connection_id)
        except Exception:  # noqa: BLE001 — no served graph: no row policy to hold a table back
            graph = None
        refusal = queries.policy_refusal(graph, tables)
        if refusal:
            raise CallRefused(refusal)
        out = queries.execute(db, run_sql, max_rows=MAX_ROWS, seconds=queries.time_limit(connection_id), params=params)
        if out["error"]:
            raise CallRefused(str(out["error"]))
        columns = [c if isinstance(c, str) else str((c or {}).get("name") or c) for c in out["columns"]]
        return {"columns": columns, "rows": list(out["rows"]), "truncated": bool(out["truncated"]), "sql": sql,
                "dialect": dialect, "caveats": list(out.get("caveats") or [])}
    finally:
        try:
            db.close()
        except Exception as exc:  # noqa: BLE001
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "a canvas query's own SQL: connection close failed", counter="apps.call")


def _said(exc: Exception) -> str:
    errors = getattr(exc, "errors", lambda: [])()
    if not errors:
        return str(exc)
    return "; ".join(f"{'.'.join(str(x) for x in e.get('loc', ()))}: {e.get('msg')}" for e in errors[:5])

"""A fit worked out where the rows live (2026-12-03, Pricing What-if on a canvas: "the response of units to price is
fitted from history: each product's realised discount against units sold").

An object query grouped by something and counted over time answers a row per group and period — a product's units,
sales and list price in each month. A fit reads every one of those rows as a point, the way a funnel and a cohort read
theirs (`journeys.py`): compiled as an ordinary object query first, so it keeps every guarantee that query does — the
reader's row policies, governed paths, links read without fanning out — and then added up in one statement over it. Only
the four sums a slope and its R² need come back (`apps/fit.py` says them in words), so a connection's row budget is
never what decides how much history the fit read.

Within each group: how far its ``x`` is from the group's own mean, against how far its ``y`` is from its own mean as a
share of it. ``x`` is a measure, or the share one measure is short of another (``1 - x / per``: a sale's discount off
its list price), a point without a ``per`` above zero left out. A group of fewer than two points, or whose ``y`` averages
zero, says nothing about variation and is left out.
"""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from pramanyx.semantic.journeys import CompiledJourney, inner_query, quote_name, validated
from pramanyx.semantic.object_query import ObjectQueryRefused


class FitSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: The measure that moves, by its name in the query.
    y: str = Field(min_length=1)
    #: The measure it moves with — or, with ``per``, the one whose share short of ``per`` it moves with.
    x: str = Field(min_length=1)
    per: str = ""


def _column(cols: list[str], name: str, what: str) -> str:
    bare = name.split(".")[-1]
    for c in cols:
        if c in (name, bare):
            return c
    raise ObjectQueryRefused(f"a fit reads {what} '{name}', which the query does not return; it returns {', '.join(cols)}",
                             available=cols)


def compile_fit(body: dict, graph: Any, *, dialect: str = "duckdb", overlay: Optional[list] = None,
                metrics: Optional[list] = None) -> CompiledJourney:
    """The sums a fit needs, as SQL over its query's rows, or `ObjectQueryRefused` with why."""
    spec: FitSpec = validated(FitSpec, body.get("fit") or {}, "fit")
    query = {k: v for k, v in dict(body.get("query") or {}).items() if k not in ("limit", "order_by", "descending")}
    by = list(query.get("by") or [])
    if not by or not query.get("grain"):
        raise ObjectQueryRefused("a fit reads each group over time: group the query by what it is fitted within, and count "
                                 "it over time")
    dialect = (dialect or "duckdb").lower()
    inner = inner_query(query, graph, dialect, overlay, metrics)
    cols = list(inner.columns)
    within = by[0]
    G = quote_name(_column(cols, within, "the group"), dialect)
    Y = quote_name(_column(cols, spec.y, "the measure that moves"), dialect)
    X = quote_name(_column(cols, spec.x, "the measure it moves with"), dialect)
    P = quote_name(_column(cols, spec.per, "the measure it is a share of"), dialect) if spec.per else ""
    x_expr = f"1 - (q.{X} * 1.0) / q.{P}" if P else f"q.{X} * 1.0"
    keep = f"q.{Y} IS NOT NULL AND q.{X} IS NOT NULL" + (f" AND q.{P} > 0" if P else "")
    sql = (f"WITH pts AS (SELECT q.{G} AS g, {x_expr} AS x, q.{Y} * 1.0 AS y FROM ({inner.sql}) AS q WHERE {keep}), "
           "grp AS (SELECT g, AVG(x) AS mx, AVG(y) AS my FROM pts GROUP BY g HAVING COUNT(*) >= 2 AND AVG(y) <> 0), "
           "d AS (SELECT pts.g AS g, pts.x - grp.mx AS dx, pts.y / grp.my - 1 AS dy FROM pts JOIN grp ON grp.g = pts.g) "
           "SELECT SUM(d.dx * d.dx) AS xx, SUM(d.dx * d.dy) AS xy, SUM(d.dy * d.dy) AS yy, COUNT(*) AS points_n, "
           "COUNT(DISTINCT d.g) AS groups_n FROM d")
    moves_with = f"share of {spec.x} off {spec.per}" if spec.per else spec.x
    plan = [f"Fit over {query.get('object_type')}: how {spec.y} moves with {moves_with} within each {within}, "
            f"each {query.get('grain')} a point.",
            "Each group's points measured from the group's own means; groups of fewer than two points left out.",
            "Added up where the rows live, over all of them."]
    return CompiledJourney("fit", sql, dialect, str(query.get("object_type") or ""), plan, inner,
                           shape={"y": spec.y, "x": moves_with, "within": within})


def shape_fit(compiled: CompiledJourney, columns: list, rows: list) -> dict:
    """The sums read back as one row: the slope, its R², what it stands on and the fit in words (`apps/fit.py`)."""
    from pramanyx.apps import fit as F
    got = dict(zip([str(c) for c in columns], rows[0])) if rows else {}
    s = compiled.shape
    said = F.from_sums(got.get("xx"), got.get("xy"), got.get("yy"), groups=got.get("groups_n"), points=got.get("points_n"),
                       x_name=s["x"], y_name=s["y"], within_name=s["within"])
    names = ["slope", "r2", "groups", "points", "fit"]
    return {"columns": names, "rows": [[said[n] for n in names]], "units": {"r2": "ratio"},
            "said": [f"Fitted from {said['points']:,} points in {said['groups']:,} groups."]}

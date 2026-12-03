"""How one measure moves with another, within each group (2026-12-03, Pricing What-if on a canvas: "the response of units
to price is fitted from history: each product's realised discount against units sold").

An object query grouped by something and over time answers a row per group and period. A fit reads those rows as points
— within each group, how far its ``x`` is from the group's own mean against how far its ``y`` is from its own mean, as a
share of it — and answers one row: the slope, its R², how many groups and points it stands on, and the fit said in
words. Only the variation inside each group is read, so a product that always sells more is never taken for one whose
sales follow its price.

``x`` is a measure, or the share one measure is short of another (``1 - of / per``: a sale's discount off its list
price). A point whose ``per`` is not above zero, or that holds no number, is left out; a group of fewer than two points
says nothing about variation and is left out too. Too little variation to fit is said, and the slope is then zero: a
scenario reading it changes nothing by it rather than by a number nobody can vouch for.
"""
from __future__ import annotations

import math
from typing import Any, Optional

#: Below this a sum of squares is no variation at all.
_TINY = 1e-12
#: The most points one fit reads: every group of its query over every period, read at once.
MAX_POINTS = 200_000


class FitRefused(ValueError):
    """A fit that cannot be worked out as asked, in words a page is told."""


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _words(name: str) -> str:
    return str(name or "").split(".")[-1].replace("_", " ").strip()


def points(columns: list[str], rows: list[list[Any]], *, within: str, y: str, x: str, per: str = "") -> list[tuple[str, float, float]]:
    """Each row as ``(group, x, y)``; one without the numbers it needs is left out."""
    def at(name: str) -> int:
        bare = name.split(".")[-1]
        for i, c in enumerate(columns):
            if c in (name, bare):
                return i
        raise FitRefused(f"the query does not return {name!r}; it returns {', '.join(columns)}")
    gi, yi, xi = at(within), at(y), at(x)
    pi = at(per) if per else -1
    out: list[tuple[str, float, float]] = []
    for r in rows:
        yv, xv = _num(r[yi]), _num(r[xi])
        if yv is None or xv is None:
            continue
        if pi >= 0:
            pv = _num(r[pi])
            if pv is None or pv <= 0:
                continue
            xv = 1 - xv / pv
        out.append((str(r[gi]), xv, yv))
    return out


def fit(pts: list[tuple[str, float, float]], *, x_name: str = "x", y_name: str = "y", within_name: str = "group") -> dict:
    """The slope of ``y``'s share of its group's mean against ``x``'s distance from its group's mean, and its R²."""
    groups: dict[str, list[tuple[float, float]]] = {}
    for g, xv, yv in pts:
        groups.setdefault(g, []).append((xv, yv))
    xx = xy = yy = 0.0
    used_groups = used_points = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        mx = sum(m[0] for m in members) / len(members)
        my = sum(m[1] for m in members) / len(members)
        if my == 0:
            continue
        used_groups += 1
        used_points += len(members)
        for xv, yv in members:
            dx, dy = xv - mx, yv / my - 1
            xx += dx * dx
            xy += dx * dy
            yy += dy * dy
    x_w, y_w, g_w = _words(x_name), _words(y_name), _words(within_name)
    if xx < _TINY or yy < _TINY:
        return {"slope": 0.0, "r2": None, "groups": used_groups, "points": used_points,
                "fit": f"No usable fit (R² unavailable): too little variation in {x_w} or {y_w} within each {g_w}. "
                       "Its slope is taken as zero."}
    r2 = min(1.0, max(0.0, xy * xy / (xx * yy)))
    strength = "Weak" if r2 < 0.2 else "Moderate" if r2 < 0.5 else "Strong"
    caution = "treat as a rough guide." if r2 < 0.2 else "a historical association, not a causal estimate."
    return {"slope": xy / xx, "r2": r2, "groups": used_groups, "points": used_points,
            "fit": f"{strength} fit, R² {r2:.2f}: {caution}"}


def answer(columns: list[str], rows: list[list[Any]], spec: dict, *, within: str) -> dict:
    """A query's rows fitted as ``spec`` says (``{"y", "x", "per"?}``): one row, said as a query's answer is."""
    y, x, per = str(spec.get("y") or ""), str(spec.get("x") or ""), str(spec.get("per") or "")
    if not y or not x:
        raise FitRefused("a fit needs the measure that moves (y) and the one it moves with (x)")
    pts = points(columns, rows, within=within, y=y, x=x, per=per)
    x_name = f"share of {_words(x)} off {_words(per)}" if per else x
    got = fit(pts, x_name=x_name, y_name=y, within_name=within)
    names = ["slope", "r2", "groups", "points", "fit"]
    return {"columns": names, "rows": [[got[n] for n in names]], "truncated": False,
            "units": {"r2": "ratio"}, "said": [f"Fitted from {got['points']:,} points in {got['groups']:,} groups."]}

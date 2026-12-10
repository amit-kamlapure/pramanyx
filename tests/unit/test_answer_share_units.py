"""A governed share reads as one (the deep-analysis audit, 2026-12-10).

"What is the return rate by product category?" answered with theLook's governed `return_rate` — declared a ratio — and
its chart drew an axis of 0 … 0.12 with labels of 0.09, 0.10, 0.11: the metric's format store held no format for it, so
its column went out with no unit and the chart could not tell a share from a count. The metric's declared unit says it.
"""
from types import SimpleNamespace

import pytest

from pramanyx.routers import investigations as inv


@pytest.fixture
def declared(monkeypatch):
    held: dict[str, str] = {}

    def _list(**_kw):
        return [SimpleNamespace(name=n, unit=u) for n, u in held.items()]
    monkeypatch.setattr("pramanyx.semantic.metrics.list_metrics", _list)
    return held


def test_a_ratio_of_fractions_is_a_share(declared):
    declared["return_rate"] = "ratio"
    assert inv._declared_share_unit("c", None, "return_rate", [0.094, "0.1", 0.12]) == "ratio"
    declared["conversion"] = "ratio 0-1 (typically 0.01-0.10)"
    assert inv._declared_share_unit("c", None, "conversion", [0.03]) == "ratio"


def test_a_ratio_that_is_a_multiple_is_not(declared):
    declared["roas"] = "ratio (x multiple; healthy luxury e-commerce usually 2x-8x)"
    assert inv._declared_share_unit("c", None, "roas", [0.5, 0.8]) == ""
    declared["turns"] = "ratio"
    assert inv._declared_share_unit("c", None, "turns", [0.4, 3.2]) == ""      # a figure above 1: not a share


def test_percent_and_everything_else(declared):
    declared.update({"margin": "percent 0-100", "gm": "%", "revenue": "$", "lead_time": "days"})
    assert inv._declared_share_unit("c", None, "margin", [41.0]) == "percent"
    assert inv._declared_share_unit("c", None, "gm", [0.41]) == "percent"
    assert [inv._declared_share_unit("c", None, n, [0.5]) for n in ("revenue", "lead_time", "unknown")] == ["", "", ""]

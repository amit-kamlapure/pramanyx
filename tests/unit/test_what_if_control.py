"""A what-if a person moves (audit R10, 2026-12-09): `record/what_if.py`, its door, and the coworker's tool.

The 2026-12-08 audit asked the coworker "If the return rate in Jeans fell by 20%, what would net revenue have been last
quarter? Give me a control I can adjust" and got a formula nobody saw. A what-if is the scenario ladder's identity
method with one input a person moves: drawn only when every base figure is one an answer gave.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi import FastAPI

from pramanyx.govern import departure_basis
from pramanyx.govern.departure import Measurement
from pramanyx.record import what_if as W

#: What two answers kept: Jeans Q3 net revenue and returned value; and the items, returned and cancelled.
ROWS = {
    "jeans-money": [94890.57, 11011.95],
    "jeans-items": [1276.0, 128.0, 191.0],
    "someone-elses": [500.0],
}

#: The audit's what-if, as the coworker's tool sends it: net revenue if a share of returned value were kept instead.
ASKED = {
    "connection_id": "8233e4fd",
    "question": "If the return rate in Jeans fell by 20%, what would net revenue have been last quarter?",
    "label": "Net revenue, Jeans, Q3 2026",
    "formula": "net + returned_value * fall",
    "unit": "USD",
    "inputs": [
        {"name": "net", "label": "Net revenue", "value": 94890.57, "answer_id": "jeans-money"},
        {"name": "returned_value", "label": "Value of returned items", "value": 11011.95, "answer_id": "jeans-money"},
    ],
    "assumption": {"name": "fall", "label": "Fall in the return rate", "value": 0.2, "as_is": 0, "min": 0, "max": 1,
                   "step": 0.05, "unit": "percent"},
}


def cells(answer_id: str):
    return ROWS.get(answer_id)


def mine(answer_id: str) -> bool:
    return answer_id != "someone-elses"


def check(**changes):
    return W.check(W.WhatIf(**{**ASKED, **changes}), cells, mine)


def test_the_audits_what_if_is_drawn_at_the_persons_value_and_as_it_is():
    got = check()
    assert got["value"] == pytest.approx(94890.57 + 11011.95 * 0.2)
    assert got["as_is_value"] == pytest.approx(94890.57)
    assert got["assumption"] == {"name": "fall", "label": "Fall in the return rate", "value": 0.2, "as_is": 0.0,
                                 "min": 0.0, "max": 1.0, "step": 0.05, "unit": "percent"}
    assert [i["answer_id"] for i in got["inputs"]] == ["jeans-money", "jeans-money"]
    assert got["must_say"][0] == "Fall in the return rate is an assumption, not data"


def test_a_figure_no_answer_gave_is_refused_by_name():
    worked_out = [{"name": "avg_price", "label": "Average price", "value": 74.36, "answer_id": "jeans-money"}]
    with pytest.raises(W.WhatIfRefused, match="'avg_price' = 74.36 is not a figure in the rows"):
        check(inputs=ASKED["inputs"] + worked_out, formula="net + avg_price * fall")


def test_a_rate_is_not_an_input_but_its_parts_are():
    # 128 returned of 1,276 is 10.03%: no answer's rows hold it, so it is refused; its two counts are, so they are read
    with pytest.raises(W.WhatIfRefused, match="'rate'"):
        check(inputs=[{"name": "rate", "value": 0.1003, "answer_id": "jeans-items"}], formula="rate * (1 - fall)")
    got = check(inputs=[{"name": "returned", "value": 128, "answer_id": "jeans-items"},
                        {"name": "items", "value": 1276, "answer_id": "jeans-items"}],
                formula="returned / items * (1 - fall)", unit="%")
    assert got["value"] == pytest.approx(128 / 1276 * 0.8)


def test_a_figure_is_matched_at_the_precision_it_is_written():
    assert W.found_in(94890.57, [94890.5712]) and W.found_in(94890.6, [94890.57]) and not W.found_in(94890.0, [94890.57])
    assert W.found_in(11.8, [0.118]) and not W.found_in(12.8, [0.118])


def test_an_answer_not_the_askers_grounds_nothing():
    with pytest.raises(W.WhatIfRefused, match="not yours to read"):
        check(inputs=[{"name": "net", "value": 500, "answer_id": "someone-elses"}], formula="net * (1 + fall)")


@pytest.mark.parametrize("changes, said", [
    ({"formula": "net + returned_value * fall ** 2"}, "not arithmetic"),
    ({"formula": "net + __import__('os')"}, "not arithmetic"),
    ({"formula": "net + returned_value"}, "does not use the assumption"),
    ({"formula": "net / (fall - 0.5)"}, "division by zero"),
    ({"assumption": {**ASKED["assumption"], "value": 2}}, "outside its range"),
    ({"assumption": {**ASKED["assumption"], "min": 1, "max": 0}}, "smaller number to a larger"),
])
def test_a_formula_or_range_that_cannot_be_drawn_is_refused(changes, said):
    with pytest.raises(W.WhatIfRefused, match=said):
        check(**changes)


# ── the door, and the coworker's tool sending the body it sends ─────────────────────────────────────────────────

@pytest.fixture()
def api(monkeypatch):
    from pramanyx.routers import record as R
    from pramanyx.security import authz
    monkeypatch.setattr(departure_basis, "measurement_for_analysis",
                        lambda iid, conn_id="": Measurement(source=iid, values=list(ROWS[iid])) if iid in ROWS else None)
    monkeypatch.setattr(authz, "resolve_ownership",
                        lambda kind, rid, principal: authz.Ownership.OWNED if mine(rid) else authz.Ownership.FOREIGN)
    app = FastAPI()
    app.include_router(R.router)
    app.dependency_overrides[authz.connection_owner_guard] = lambda: None
    app.dependency_overrides[authz.get_principal] = lambda: None
    return app


def tool_call(app, **args):
    """The coworker's `what_if` tool, as the MCP server runs it, against the door."""
    from pramanyx.mcp import server as S
    from pramanyx.mcp.client import PramanyxClient
    client = PramanyxClient(base_url="http://test", transport=httpx.ASGITransport(app=app))
    original, S._client = S._client, client
    try:
        call = {"connection": ASKED["connection_id"], "question": ASKED["question"], "label": ASKED["label"],
                "formula": ASKED["formula"], "unit": ASKED["unit"],
                "inputs": [S.WhatIfFigure(**i) for i in ASKED["inputs"]], "assumption": S.WhatIfControl(**ASKED["assumption"])}
        call.update(args)
        return asyncio.run(S.what_if(**call))
    finally:
        S._client = original


def test_the_tool_draws_what_the_door_checked(api):
    got = tool_call(api)
    assert got["drawn"] is True and got["value"] == pytest.approx(97092.96) and got["formula"] == ASKED["formula"]


def test_the_tool_says_a_refusal_for_the_agent_to_fix(api):
    from pramanyx.mcp import server as S
    got = tool_call(api, inputs=[S.WhatIfFigure(name="net", value=95000, answer_id="jeans-money")], formula="net * (1 + fall)")
    assert got["drawn"] is False and "'net' = 95000.0 is not a figure in the rows" in got["refused"]

"""Reports are App modules. Profiles must not store or serve personal pins."""
import json
import sqlite3
from pathlib import Path

import pytest

from pramanyx.dashboards import validate
from pramanyx.rbac.profiles import _schema
from pramanyx.routers.profiles import router


def test_no_personal_report_api_or_store():
    assert not any(route.path.endswith("/elements") for route in router.routes)
    with sqlite3.connect(":memory:") as db:
        _schema(db)
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'report_elements'").fetchone()
        # Upgrades leave historical installation data intact without exposing it.
        db.execute("CREATE TABLE report_elements (definition TEXT)")
        db.execute("INSERT INTO report_elements VALUES ('prior')")
        _schema(db)
        assert db.execute("SELECT definition FROM report_elements").fetchall() == [("prior",)]


def _check(props):
    path = Path(__file__).resolve().parents[2] / "web/lib/dashboards/premise.fixture.json"
    spec = json.loads(path.read_text())
    spec["elements"]["card-net"] = dict(type="ReportView", props={"label": "GMV", **props}, children=[])
    return validate.check_spec(spec, known_cards={"c7f3a001", "c91b2002"})


def _story():
    return dict(kind="story", view="lead", text="A human story", connection="cx", workspace="ws")


def test_native_report_rejects_personal_links_with_and_without_a_report():
    for props in ({}, {"report": _story()}):
        assert _check(props).status == validate.ACCEPTED
        assert _check(dict(props, element="a" * 32)).status == validate.REFUSED


@pytest.mark.parametrize("patch", [dict(sql="select 1"), dict(rows=[[1]]), dict(view="decision"),
                                   dict(html="<script>"), dict(viz={"shown": {"as": "table", "rows": [[1]]}})])
def test_references_only(patch):
    report = dict(connection="cx", workspace="ws", schema="lux", kind="answer",
                  run="run", message="msg", chat=True, view="table")
    assert _check({"report": report}).status == validate.ACCEPTED
    assert _check({"report": {**report, **patch}}).status == validate.REFUSED


def test_story_formats_cannot_be_used_to_author_priority_actions():
    assert _check({"report": _story()}).status == validate.ACCEPTED
    assert _check({"report": {**_story(), "view": "decision"}}).status == validate.REFUSED

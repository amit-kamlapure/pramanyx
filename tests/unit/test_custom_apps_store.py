"""Arc CA, CA-1 — a custom app kept where dashboards are kept (2026-12-02; docs/CUSTOM_APPS_ARC_2026-12-02.md).

One store: a custom app is a version of the same ledger artifact a dashboard is (its kind, a person's key), with
``kind: "custom_app"`` and its page. Run against the REAL Ledger, pointed at a temporary file by ``tests/conftest.py``.
Every "nothing was written" is asserted by counting the history, never by the status alone.
"""
from __future__ import annotations

import uuid

from pramanyx.apps import page
from pramanyx.dashboards import sharing, versions
from pramanyx.dashboards.home import Home

PAGE = """<!doctype html><html><head><title>Orders</title>
<script src="https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js"></script></head>
<body><div data-pramanyx-block="orders" data-pramanyx-label="Orders this month" data-pramanyx-query="orders"></div>
<script>Pramanyx.query('orders', {object_type: 'Order', measures: [{agg: 'count'}]}).run()</script></body></html>"""


def _home(owner: str = "") -> Home:
    tag = uuid.uuid4().hex[:6]
    return Home("thelook", owner or f"u{tag}", f"orders-{tag}")


def _id(home: Home) -> str:
    return home.key.rsplit(":", 1)[-1]


def _app(html: str = PAGE, **kw) -> dict:
    return {"html": html, "title": "Orders", "description": "Orders this month", "prompt": "Show me orders",
            "built_by": {"door": "test", "model": "none"}, **kw}


def _keep(home: Home, app: dict, **kw) -> versions.Kept:
    kw.setdefault("approved_by", "user1")
    kw.setdefault("source", "a test")
    return versions.keep_app(home, app, **kw)


def _passed(html: str = PAGE) -> dict:
    return {"status": "passed", "hash": page.page_hash(html), "findings": [], "ran_at": "2026-12-02T00:00:00Z"}


def test_a_custom_app_is_a_version_of_the_same_artifact_a_dashboard_is():
    home = _home()
    kept = _keep(home, _app())
    assert kept.status == versions.KEPT and kept.version == 1
    latest = versions.latest(home)
    assert latest["kind"] == versions.CUSTOM_APP and latest["app"]["html"] == PAGE
    assert latest["app"]["hash"] == page.page_hash(PAGE) and latest["state"] == "draft"
    listed = versions.of_person("thelook", home.owner)
    assert [(a["dashboard_id"], a["kind"], a["title"]) for a in listed] == [(_id(home), "custom_app", "Orders")]
    assert "html" not in listed[0]["app"], "a list carries no page"
    assert versions.history(home)[0]["said"] == ["Wrote the app"]


def test_the_same_page_with_the_same_words_writes_nothing_and_a_new_page_is_the_next_version():
    home = _home()
    _keep(home, _app())
    assert _keep(home, _app()).status == versions.UNCHANGED
    assert len(versions.history(home)) == 1
    again = PAGE.replace("Orders this month", "Orders, this month")
    assert _keep(home, _app(again)).version == 2
    assert versions.history(home)[0]["said"] == ["Rewrote the page"]


def test_a_page_is_refused_with_every_reason_at_once_and_nothing_is_written():
    home = _home()
    bad = ("<div><script src='https://evil.example/x.js'></script><script>fetch('/x'); localStorage.a = 1</script>"
           "</div>")
    kept = _keep(home, _app(bad))
    said = " ".join(kept.sentences)
    assert kept.status == versions.REFUSED
    for token in ("no <html> element", "evil.example", "connection of its own (fetch)", "localStorage",
                  "No part of the page is marked"):
        assert token in said, token
    assert versions.latest(home) is None
    assert _keep(home, _app(title=" ")).status == versions.REFUSED


def test_a_verdict_belongs_to_exactly_the_page_it_tested():
    home = _home()
    _keep(home, _app(test=_passed()))
    assert versions.latest(home)["app"]["test"]["status"] == "passed"
    other = PAGE.replace("Orders this month", "Orders in October")
    _keep(home, _app(other, test=_passed()))                     # a verdict on another page
    assert "test" not in versions.latest(home)["app"]
    _keep(home, _app(other, title="Orders, October"))            # the same page again: no verdict to carry
    assert "test" not in versions.latest(home)["app"]


def test_a_custom_app_reaches_readers_only_once_its_page_passed_its_test():
    home = _home()
    _keep(home, _app())
    group = [{"kind": "role", "id": "analyst", "name": "Analysts"}]
    refused = versions.publish(home, group, approved_by="user1")
    assert refused.status == versions.REFUSED and "not been tested" in refused.sentences[0]
    _keep(home, _app(test={**_passed(), "status": "failed", "findings": ["the block orders drew nothing"]}))
    refused = versions.publish(home, group, approved_by="user1")
    assert "did not pass its test: the block orders drew nothing" in refused.sentences[0]
    _keep(home, _app(test=_passed()))
    assert versions.publish(home, group, approved_by="user1").status == versions.KEPT
    assert versions.published(home.key)["app"]["html"] == PAGE
    assert versions.history(home)[0]["said"] == [], "a publish changes no page; its source says it was published"


def test_a_dashboard_and_a_custom_app_never_replace_each_other_under_one_id():
    home = _home()
    _keep(home, _app())
    refused = versions.keep(home, {"root": "r", "elements": {}}, approved_by="user1", source="a test")
    assert refused.status == versions.REFUSED and "is a custom app" in refused.sentences[0]
    assert len(versions.history(home)) == 1


def test_retiring_and_restoring_a_custom_app_keep_its_history():
    home = _home()
    _keep(home, _app())
    assert versions.retire(home, approved_by="user1").status == versions.KEPT
    retired = versions.latest(home)
    assert retired["retired"] and retired["kind"] == versions.CUSTOM_APP
    assert versions.history(home)[0]["said"] == ["Retired the app"]
    assert versions.of_person("thelook", home.owner)[0]["title"] == "Orders"
    back = versions.restore(home, 1, approved_by="user1")
    assert back.status == versions.KEPT and versions.latest(home)["app"]["html"] == PAGE
    assert versions.history(home)[0]["said"] == ["Brought the app back"]


def test_a_published_custom_app_is_read_and_copied_by_a_reader_it_reaches(monkeypatch):
    owner, reader = f"u{uuid.uuid4().hex[:6]}", f"r{uuid.uuid4().hex[:6]}"
    home = _home(owner)
    _keep(home, _app(test=_passed()))
    group = [{"kind": "role", "id": "analyst", "name": "Analysts"}]
    versions.publish(home, group, approved_by=owner)
    monkeypatch.setattr(sharing, "audience_of", lambda user: {"groups": [], "roles": [{"kind": "role", "id": "analyst"}]})
    listed = [a for a in sharing.shared_with("thelook", reader) if a["dashboard_id"] == _id(home)]
    assert listed and listed[0]["kind"] == versions.CUSTOM_APP and listed[0]["title"] == "Orders"
    read = sharing.read_shared("thelook", owner, _id(home), reader=reader)
    assert read["cockpit"]["app"]["html"] == PAGE
    copied = sharing.copy_for("thelook", owner, _id(home), reader=reader, approved_by=reader)
    assert copied["kept"].status == versions.KEPT
    copy_id = versions.of_person("thelook", reader)[0]["dashboard_id"]
    mine = versions.latest(Home("thelook", reader, copy_id))
    assert mine["app"]["html"] == PAGE and "test" not in mine["app"], "a copy is the reader's own, untested"


def test_the_frame_has_no_network_and_loads_only_from_the_allowed_cdns():
    policy = page.content_policy()
    assert "connect-src 'none'" in policy and "default-src 'none'" in policy
    assert "https://cdn.jsdelivr.net" in policy and "form-action 'none'" in policy
    assert page.read(PAGE).accepted and page.read(PAGE).blocks == 1
    assert not page.read(PAGE.replace("Pramanyx.query", "window.query")).noted == ()


def test_a_page_is_held_to_the_house_its_fonts_sizes_colours_and_charts():
    """The user, 2026-12-02: "Our team design styles, font selections font sizes are not followed … The chart style is also
    not Vega Light, which we have everywhere else."
    """
    off = PAGE.replace("<title>Orders</title>", "<title>Orders</title><style>h1{font-family:Georgia;font-size:17px;"
                       "color:#ff0044}</style><script src='https://cdn.jsdelivr.net/npm/echarts@6.1.0/dist/echarts.min.js'>"
                       "</script>")
    said = " ".join(page.read(off).refused)
    for token in ("another chart library (echarts)", "its own colours (#ff0044)", "its own fonts (Georgia)",
                  "off the type scale (17px)"):
        assert token in said, token
    house = PAGE.replace("<title>Orders</title>", "<title>Orders</title><style>h1{font-family:var(--font-mono);"
                         "font-size:22px;color:var(--t1)}</style>")
    assert page.read(house).accepted

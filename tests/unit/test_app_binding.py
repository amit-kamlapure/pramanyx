"""A kept live app references the sheet. It never carries its rows or a write instruction."""
import pytest

from pramanyx.apps import edits

PAGE = '<html><head></head><body><script>Pramanyx.setting("target",50)</script></body></html>'
LINK = {"sheet": "a12de9", "fields": ["c1", "c3"], "settings": {"target": "c3"}, "action": "update_plan"}


def test_round_trip_and_rebuild():
    draft = {**edits.empty(), "binding": LINK}
    assert not edits.check(draft)
    html = edits.with_edits(PAGE, draft)
    assert edits.of(html) == draft
    assert edits.still_reads(draft, PAGE) == draft
    assert edits.still_reads(draft, "<html></html>")["binding"] == {**LINK, "settings": {}}
    assert edits.with_edits(html, edits.empty()) == PAGE
    assert not edits.check({"binding": {"sheet": "", "fields": [], "settings": {}, "action": "send_plan"}})


@pytest.mark.parametrize("patch", [
    {"sheet": "../other"}, {"fields": ["c1", "c1"]}, {"settings": {"target": "c4"}},
    {"settings": {"__proto__": "c3"}}, {"rows": [[42]]}, {"sql": "change"},
    {"action": "https://example.org"}, {"settings": None}, {"fields": [None]}, {"sheet": ""},
])
def test_refuses_bad_targets_or_data(patch):
    assert edits.check({"binding": {**LINK, **patch}})

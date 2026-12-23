"""Keep the local calendar gate sensitive to sustained slowdowns."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.year_one import retail


@pytest.mark.parametrize(
    ("peak", "expected"),
    [((3.01, 3.02), "fail"), ((3.01, 2.5), "pass"), ((3.0, 3.0), "pass")],
)
def test_pressure_verdict_includes_dispatch_and_survives_backoff(monkeypatch, peak, expected):
    observer = Mock(url="http://127.0.0.1:3211/")
    # Only the verdict is under test. The calendar exercises the real UI.
    monkeypatch.setattr(retail, "expect", Mock())
    ticks = []
    for wave, duration in enumerate([1, 1, 1, 1, *peak, 1, 1]):
        start = wave * 10
        ticks.extend((start, start + 0.5, start + duration, start + duration + 0.1))
    monkeypatch.setattr(retail, "time", SimpleNamespace(monotonic=iter(ticks).__next__))
    capture = Mock()
    status, note = retail.pressure(observer, capture)
    assert status == expected
    assert ("over 3 s at 4" in note) == (expected == "fail")
    capture.assert_called_once_with(observer, "peak")

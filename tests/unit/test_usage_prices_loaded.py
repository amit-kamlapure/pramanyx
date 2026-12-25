"""The usage read prices its calls only after the provider's catalogue was asked (`routers.governance.get_usage`).

Measured 2026-10-12 on a freshly restarted API: Spend read "$0.00 at least" — `GET /usage` priced every call before
anything had loaded the catalogue's rates (only the obs summary asked), then $0.95 once something else did. The reader
now asks first, at most hourly, as the obs summary does; an unreachable catalogue still leaves its models `unpriced`.
"""
from __future__ import annotations

from pramanyx.obs import usage
from pramanyx.routers import governance


def test_the_catalogue_is_asked_before_the_calls_are_priced(monkeypatch):
    said: list[str] = []
    monkeypatch.setattr(usage, "ensure_catalogue_prices", lambda **k: said.append("prices") or 3)

    class _Report:
        def to_dict(self):
            return {"rows": []}

    monkeypatch.setattr(usage, "usage_report", lambda **k: said.append("priced") or _Report())
    assert governance.get_usage(by="provider,model", scan=10, org_id=None) == {"rows": []}
    assert said == ["prices", "priced"]


def test_usage_is_pinned_to_current_org_before_reading(monkeypatch):
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException
    from pramanyx.obs import usage
    from pramanyx.org.context import using_org
    from pramanyx.routers import governance

    calls = []
    monkeypatch.setattr(usage, "ensure_catalogue_prices", lambda: None)
    monkeypatch.setattr(usage, "usage_report", lambda **kw: SimpleNamespace(to_dict=lambda: calls.append(kw["org_id"])))
    with using_org("west"):
        governance.get_usage(by="model", scan=10)
        with pytest.raises(HTTPException) as denied:
            governance.get_usage(by="model", scan=10, org_id="east")
        assert denied.value.status_code == 403
    assert calls == ["west"]

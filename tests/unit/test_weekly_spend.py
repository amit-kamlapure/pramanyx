"""A normalized weekly bill must remain separate from estimates and unknown spend."""

import pytest
from pydantic import ValidationError

from pramanyx.obs import week


def bill(*rows, total="0.10"):
    return week.Week.model_validate(
        dict(
            org="default",
            start="2026-01-01",
            total_usd=total,
            charges=[
                dict(
                    {
                        "line": str(i),
                        "day": "2026-01-07",
                        "service": "model",
                        "usd": "0.10",
                    },
                    **row,
                )
                for i, row in enumerate(rows)
            ],
        )
    )


@pytest.mark.parametrize(
    "entry",
    [
        dict(day="2026-01-08"),
        dict(day="2025-12-31"),
        dict(usd="1e-2"),
        dict(usd=0.1),
        dict(usd="0.1234567"),
        dict(usd="NaN"),
        dict(usd=""),
        dict(service="tax"),
        dict(run="q"),
        dict(service="warehouse", run="q", trace="t"),
        dict(secret="extra"),
    ],
)
def test_malformed_charges_fail(entry):
    with pytest.raises(ValidationError):
        bill(entry)


def test_bill_identity_and_refused_requests():
    with pytest.raises(ValidationError):
        bill({}, dict(line="0"))
    report = week.reconcile(
        bill(
            dict(trace="disabled"),
            dict(trace="untraced:foo"),
            dict(trace="other"),
            dict(service="warehouse", run="q", usd="-0.20"),
        ),
        [
            dict(trace_id="disabled", payload={"refused": True}),
            dict(trace_id="untraced:foo", model="x"),
        ],
        [dict(id="q", trace_id="other")],
    )
    assert report["balanced"] and report["matched_usd"] == "-0.20"
    assert report["unallocated_usd"] == "0.30"
    assert (
        report["estimate_usd"] is None
        and report["calls"] == report["missing_tokens"] == 1
    )


def test_priced_partial_and_multiple_lines_do_not_inflate_tokens(monkeypatch):
    monkeypatch.setattr(week, "cost_of_call", lambda event: (0.01, True))
    calls = [
        dict(
            trace_id="x",
            total_tokens=12,
            prompt_tokens=11,
            completion_tokens=1,
            retries=1,
        ),
        dict(trace_id="y", total_tokens=3, prompt_tokens=3),
    ]
    result = week.reconcile(
        bill(dict(trace="x"), dict(trace="x", service="egress", usd="0.000001")),
        calls,
        [],
    )
    assert result["estimate_usd"] == "0.010000" and result["unpriced_calls"] == 1
    assert result["reported_tokens"] == 15 and result["retries"] == 1
    assert (
        result["matched_usd"] == "0.100001" and result["difference_usd"] == "-0.000001"
    )
    assert not result["balanced"]


def test_organization_and_period_boundaries(monkeypatch):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.org.context import using_org
    from pramanyx.rbac.policy import POLICY

    with using_org("example51"):
        data = bill(dict(trace="t"))
        with pytest.raises(PermissionError):
            week.report(data)
        data.org = "example51"
        for org, at in [
            ("example51", "2026-01-01"),
            ("example51", "2026-01-08"),
            ("other", "2026-01-05"),
        ]:
            Ledger.default().session_event_insert(
                dict(org_id=org, at=at + "T00:00:00Z", kind="llm_call", trace_id="t")
            )
        assert week.report(data)["calls"] == 1
        monkeypatch.setattr(week, "_LIMIT", 0)
        with pytest.raises(OverflowError):
            week.report(data)
    assert POLICY["POST", "/usage/reconcile"] == POLICY["GET", "/usage"]

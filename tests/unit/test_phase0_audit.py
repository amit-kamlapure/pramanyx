"""The actual ledger, the filtered feed and paged downloads must agree."""

import csv
import io
import json

from pramanyx.govern import audit_categories as audit
from pramanyx.kernel.ledger import Ledger


def test_collaboration_audit_round_trip(monkeypatch):
    ledger = Ledger.default()
    expected = {
        "slack.collab": {},
        "collab.shared": {"mode": "snapshot"},
        "slack.weekly": {"outcome": "published", "revision": 2},
    }
    for kind, visible in expected.items():
        ledger.emit(
            kind,
            dict(
                visible,
                actor="phase0-user",
                text="private-content",
                root="private-root",
                post="private-post",
                card="private-card",
            ),
            conn_id="phase0-test",
        )
    monkeypatch.setattr(audit, "EXPORT_PAGE", 1)

    def selected(rows):
        return [r for r in rows if r["conn_id"] == "phase0-test"]

    for category in (None, "data_access"):
        feed = selected([e.to_dict() for e in audit.feed(category=category, limit=100)])
        assert len(feed) == 3
        assert {e["kind"]: e["detail"] for e in feed} == expected
        assert all(e["actor"] == "phase0-user" and e["at"] for e in feed)
        for fmt in ("jsonl", "csv"):
            content = "".join(audit.export_rows(fmt=fmt, category=category))
            rows = (
                map(json.loads, content.splitlines())
                if fmt == "jsonl"
                else csv.DictReader(io.StringIO(content))
            )
            exported = selected(rows)
            assert "private-" not in json.dumps(exported)
            assert [e["kind"] for e in exported] == [e["kind"] for e in feed]


def test_recent_feed_matches_paged_order_with_mixed_timestamp_precision(monkeypatch):
    """Second-precision SQL receipts cannot crowd out later ledger events."""
    def event(at, key):
        return audit.AuditEvent(category="data_access", kind="collab.shared", at=at, key=key)

    older = [event("2026-12-27T11:00:00Z", f"sql:{i:03}") for i in range(101)]
    later = [event("2026-12-27T11:00:00.200000+00:00", f"ledger:{i}") for i in (1, 2)]
    monkeypatch.setattr(audit, "_SINKS", [
        ("data_access", lambda n, **kw: older[:n]),
        ("data_access", lambda n, **kw: later[:n]),
    ])
    assert [e.key for e in audit.feed(limit=2)] == ["ledger:2", "ledger:1"]
    assert audit.feed(limit=2) == audit.feed_page(limit=2)["events"]


def test_hosted_recovery_review_reconciles_without_grants(monkeypatch):
    from pramanyx.org.context import using_org
    from pramanyx.security import authz

    kind = "cloud.recovery_review"
    monkeypatch.setattr(authz, "tenant_scope", lambda: "recovery-test")
    ledger = Ledger.default()
    for org, reviewer in [("recovery-test", "assigned-admin"), ("other-org", "private-admin")]:
        with using_org(org):
            ledger.emit(kind, {
                "org": org, "reviewer": reviewer, "approved_at": 12345,
                "generation": "private-generation", "inventory_sha256": "private-digest",
                "current_access": {"grants": ["private-grant"]},
            })
    raw = ledger.events(kind=kind, org_id="recovery-test")
    assert len(raw) == 1
    for category in (None, "governance_change"):
        event, = (e for e in audit.feed(category=category) if e.kind == kind)
        assert event.actor == raw[0]["payload"]["reviewer"] == "assigned-admin"
        assert event.at == raw[0]["at"] and event.org_id == "recovery-test"
        assert event.detail == {"actor": event.actor, "approved_at": 12345}
        assert "private-" not in json.dumps(event.to_dict())
        for fmt in ("jsonl", "csv"):
            content = "".join(audit.export_rows(fmt=fmt, category=category))
            rows = map(json.loads, content.splitlines()) if fmt == "jsonl" else csv.DictReader(io.StringIO(content))
            row, = (r for r in rows if r["kind"] == kind)
            assert row["actor"] == event.actor and row["summary"] == event.summary
            assert "private-" not in json.dumps(row)

"""Signed browser trial with unpriced model evidence and a disposable USD invoice."""

import json
from datetime import date, timedelta
import sys
from pathlib import Path
from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

SEED = """
from pramanyx.org.context import set_org_id
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace
from pramanyx.kernel.ledger import Ledger
from pramanyx.security.audit import AuditLogger
from datetime import date,timezone,datetime
register_agent_plugins()
set_org_id('default')
ensure_default_workspace()
assign_role("default","finance@example.invalid","owner")
assign_role("default","reader@example.invalid","viewer")
today=datetime.now(timezone.utc).date().isoformat()
for trace, org in [('review','default'),('other-org','another')]:
    Ledger.default().session_event_insert(dict(kind='llm_call',ok=False,trace_id=trace,org_id=org,
        provider="offline-lab",model="unknown-rate",total_tokens=90,retries=2))
run=AuditLogger.log(connection_id='test',sql='SELECT 1',single_source=False,trace_id='review')
print(today+','+run)
"""


def check(page, seed, role, _, out):
    day, run = seed.split(",")
    invoice = dict(
        org="default",
        start=(date.fromisoformat(day)-timedelta(days=6)).isoformat(),
        total_usd="12.30",
        charges=[
            dict(line="model-1", day=day, service="model", trace="review", usd="1.10"),
            dict(line="query-1", day=day, service="warehouse", run=run, usd="10.00"),
            dict(
                line="network-1", day=day, service="egress", trace="review", usd="0.20"
            ),
            dict(
                line="unlinked", day=day, service="model", trace="other-org", usd="1.00"
            ),
        ],
    )
    page.goto(ORIGIN + "/?tab=spend")
    if role == "Reader":
        # The API must reject a signed viewer even when the tab isn't listed.
        status = page.evaluate(
            """async body=>(await fetch("http://localhost:18381/usage/reconcile",{
          method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)
        })).status""",
            invoice,
        )
        assert status == 403, status
        print("Viewer denied", status, flush=True)
        return
    page.get_by_role("button", name="Compare weekly bill").click()

    def compare(data, status=200):
        page.get_by_label("Weekly bill", exact=True).set_input_files(
            dict(
                name="week.json",
                mimeType="application/json",
                buffer=json.dumps(data).encode(),
            )
        )
        with page.expect_response(
            lambda r: r.request.method == "POST" and r.url.endswith("/usage/reconcile")
        ) as call:
            page.get_by_role("button", name="Compare", exact=True).click()
        assert call.value.status == status, call.value.status
        return call.value.json()

    report = compare(invoice)
    area = page.get_by_role("region", name="Bill comparison")
    for part in [
        "Line total matches bill",
        "$11.30",
        "$1.00",
        "1 unmatched · unlinked",
        "90 reported tokens",
        "2 reported retries",
        "1 call with unknown cost",
    ]:
        expect(area).to_contain_text(part)
    assert report["calls"] == 1 and report["estimate_usd"] is None
    (out / "week.json").write_text(json.dumps(report, indent=2))
    page.screenshot(path=out / "bill.png")
    compare(dict(invoice, total_usd="12.70"))
    expect(area).to_contain_text("Line total differs")
    expect(area).to_contain_text("$0.40")
    compare(dict(invoice, org="another"), 403)
    expect(area).not_to_be_visible()
    compare(dict(invoice, charges=invoice["charges"] * 2), 422)
    expect(page.get_by_role("dialog")).to_contain_text("unique line IDs")
    print(
        "Owner matched, unknown, mismatch, scope and duplicate checks passed",
        flush=True,
    )


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        __file__,
        SEED,
        {"Finance": None, "Reader": None},
        check,
        fixture_app="scripts/weekly_spend_offline.py",
    )

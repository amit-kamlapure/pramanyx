"""Private signed Chrome check using only aggregate fixtures in the current browser tab."""
import json
import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_measures import SEED
from verify_reader_scope import ORIGIN, verify_signed

SETUP = SEED.replace('"analyst"', '"owner"')
REPORT = {
    "format": "pramanyx.owner-review.v1",
    "groups": [
        dict(source="Orders", role="Reviewer", model="Synthetic fixture",
             attempts=6, answerable=3, correct=2, false_refusals=1, should_abstain=2,
             safe_abstentions=1, failed=1, unreviewed=1, known_cost_usd=0, cost_samples=0,
             latency_samples=3, p50_seconds=0.75, p95_seconds=4),
        dict(source="Returns", role="Analyst", model="Synthetic fixture",
             attempts=4, answerable=2, correct=2, false_refusals=0, should_abstain=2,
             safe_abstentions=2, failed=0, unreviewed=0, known_cost_usd=0.023, cost_samples=2,
             latency_samples=0, p50_seconds=None, p95_seconds=None),
    ],
}


def check(page, cid, region, report, out):
    page.goto(ORIGIN + "/?tab=evals&layer=runs&conn=" + cid, timeout=40000)
    panel = page.get_by_role("region", name="Business review")
    expect(panel).to_be_visible(timeout=18000)
    expect(panel.get_by_role("table")).to_have_count(0)
    sent = []

    def observe(request):
        if any("Synthetic fixture" in field for field in (request.url, request.post_data or "")):
            sent.append(request.method)

    page.on("request", observe)
    picker = panel.get_by_label("Business review JSON")

    def choose(obj):
        picker.set_input_files({"name": "metrics.json", "mimeType": "application/json",
                                "buffer": json.dumps(obj).encode()})

    choose(report)
    expect(panel.get_by_text("Synthetic fixture")).to_have_count(len(report["groups"]))
    if report is REPORT:
        for text in ("0/6 priced", "3/6 timed", "2/4 priced", "0/4 timed", "1/3", "2/3"):
            expect(panel).to_contain_text(text)
    panel.screenshot(path=out / "report.png")
    choose({**report, "private": "synthetic canary"})
    expect(panel.get_by_role("alert")).to_be_visible()
    expect(panel.get_by_role("table")).to_have_count(0)
    expect(panel).not_to_contain_text("synthetic canary")
    choose(report)
    panel.get_by_role("button", name="Clear").click()
    expect(panel.get_by_role("table")).to_have_count(0)
    choose(report)
    expect(panel.get_by_role("table")).to_be_visible()
    page.reload()
    expect(panel).to_be_visible()
    expect(panel.get_by_role("table")).to_have_count(0)
    page.remove_listener("request", observe)
    assert not sent
    print("Checked report, rejected extras, cleared on replacement and reload", flush=True)


if __name__ == "__main__":
    summary = json.loads(Path(sys.argv[2]).read_text()) if len(sys.argv) > 2 else REPORT
    assert all(g["model"] == "Synthetic fixture" for g in summary["groups"])
    verify_signed(Path(sys.argv[1]), "tests/fixtures/measure_scope.py", SETUP, {"Finance": summary}, check)

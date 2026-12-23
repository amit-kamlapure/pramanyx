"""Evaluate unfiltered CI reports. Remove this wrapper when Pillow is patched."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

# https://github.com/advisories/GHSA-rr9w-vmjp-9cg9
# ImageMath is unused. Upgrade as soon as python-pillow/Pillow#10641 ships.
ADVISORY = "GHSA-rr9w-vmjp-9cg9"
VERSION = "13.0.0"
EXPIRES = datetime(2027, 1, 5, 23, 16, tzinfo=timezone.utc)
APP = Path(__file__).resolve().parents[1] / "pramanyx"


def findings(report: dict) -> list[tuple]:
    if "dependencies" in report:  # pip-audit
        if not report["dependencies"] or report["fixes"]:
            raise ValueError("Expected a complete, read-only pip-audit report")
        rows = []
        for dep in report["dependencies"]:
            if "skip_reason" in dep or not isinstance(dep["vulns"], list):
                raise ValueError(f"Incomplete audit for {dep['name']}")
            for vuln in dep["vulns"]:
                rows.append((dep["name"], dep["version"], vuln["id"], vuln["fix_versions"]))
        return rows

    summary = report["summary"]  # uv audit
    if (summary["audited_packages"] < 1 or summary["adverse_statuses"] != 0
            or report["adverse_statuses"] != []
            or summary["vulnerabilities"] != len(report["vulnerabilities"])):
        raise ValueError(f"Incomplete audit or adverse package status: {summary}")
    return [(v["dependency"]["name"], v["dependency"]["version"], v["id"], v["fix_versions"])
            for v in report["vulnerabilities"]]


def latest_pillow() -> str:
    # Catch a new release even before advisory feeds list fixed versions.
    with urlopen("https://pypi.org/pypi/pillow/json", timeout=20) as response:
        return json.load(response)["info"]["version"]


def check(result: subprocess.CompletedProcess, now: datetime, app: Path) -> None:
    if result.returncode not in (0, 1):
        raise ValueError(f"Scanner failed with status {result.returncode}")
    rows = findings(json.loads(result.stdout))
    if not rows and result.returncode == 0:
        print("No vulnerabilities reported")
        return
    for name, version, advisory, fixes in rows:
        print(f"{name} {version} {advisory} fixes={fixes}")
    if result.returncode != 1 or rows != [("pillow", VERSION, ADVISORY, [])]:
        raise ValueError("Audit failed outside the approved Pillow exception")
    if now >= EXPIRES:
        raise ValueError("Pillow exception expired")
    files = list(app.rglob("*.py"))
    if not files:
        raise ValueError("Missing application sources")
    for path in files:
        source = path.read_bytes().lower()
        if b"imagemath" in source or b"_imagingmath" in source:
            raise ValueError(f"Review ImageMath usage in {path}")
    if latest_pillow() != VERSION:
        raise ValueError("Pillow release changed. Review and upgrade the lockfile.")
    print(f"::warning::Pillow {VERSION} {ADVISORY} temporarily accepted until {EXPIRES.isoformat()}")


if __name__ == "__main__":
    scan = subprocess.run(sys.argv[1:], stdout=subprocess.PIPE)
    check(scan, datetime.now(timezone.utc), APP)

"""The dependency workflow checks the entire lock, even after one scan fails.

Found 2026-11-08: from its first run on 2026-11-05, `pip-audit --strict` stopped on the project's own `-e .` line
(`pramanyx 0.1.0`, not on PyPI) before auditing anything, and the npm audit after it was skipped — red on every push
to main, read by nobody as "the scan never ran". Run whole, it found 186 advisories in 23 Python packages and 29 in
npm. These pin the two causes; the advisories themselves are the scan's to report, not this test's.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from subprocess import CompletedProcess

import pytest
import yaml

from scripts import check_python_audit as audit

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "security.yml"


def _steps() -> dict[str, dict]:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    return {s.get("name", ""): s for s in jobs["dependency-audit"]["steps"]}


def test_the_python_audit_leaves_out_the_project_itself():
    run = _steps()["pip-audit over uv.lock"]["run"]
    export = next(line for line in run.splitlines() if "uv export" in line)
    assert "--no-emit-project" in export, (
        "uv export writes the project's own `-e .`; pip-audit --strict fails on it and audits nothing")
    assert run.splitlines()[-1].strip() == (
        "python3 scripts/check_python_audit.py uvx pip-audit@2.9.0 -r requirements-audit.txt --strict --desc on --format json"
    )


def test_dependency_prs_also_audit_versions_not_selected_on_the_runner():
    # A Python patch-level marker hid a vulnerable Soup Sieve from the single-interpreter audit.
    workflow = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
    paths = workflow["on"]["pull_request"]["paths"]
    for folder in ("web", "bots/slack"):
        assert {f"{folder}/package.json", f"{folder}/package-lock.json"} <= set(paths)
    assert {"pyproject.toml", "uv.lock"} <= set(paths)
    step = _steps()["Audit all locked Python variants"]
    assert "pramanyx/**/*.py" in paths
    assert "scripts/check_python_audit.py" in paths
    assert step["run"] == "python3 scripts/check_python_audit.py uv audit --locked --output-format json"
    assert "!cancelled()" in step["if"]


def test_the_npm_audit_runs_whatever_the_python_audit_found():
    step = _steps()["npm audit (production)"]
    assert "!cancelled()" in str(step.get("if", "")) or "always()" in str(step.get("if", "")), (
        "a failed pip-audit skips the npm audit unless the step runs regardless")


def test_every_tracked_node_lockfile_is_audited():
    """Found 2026-12-08: only web/ was audited; the Slack bot's lockfile was never looked at. Every
    package-lock.json the repository tracks has an `npm audit` step in its folder, run regardless."""
    import subprocess

    repo = WORKFLOW.parents[2]
    tracked = subprocess.run(["git", "ls-files", "*package-lock.json"], cwd=repo, capture_output=True,
                             text=True, check=True).stdout.split()
    folders = {str(Path(p).parent) for p in tracked}
    assert {"web", "bots/slack"} <= folders, f"the lockfiles this test was written for went missing: {folders}"
    audited = {s.get("working-directory"): s for s in _steps().values() if "npm audit" in str(s.get("run", ""))}
    assert folders <= set(audited), f"no npm audit step for: {sorted(folders - set(audited))}"
    for folder in folders:
        step = audited[folder]
        assert "--omit=dev" in step["run"] and "--audit-level=high" in step["run"]
        assert "!cancelled()" in str(step.get("if", "")) or "always()" in str(step.get("if", ""))


@pytest.fixture(params=["pip", "uv"])
def report(request, tmp_path, monkeypatch):
    (tmp_path / "export.py").write_text("from PIL import Image")
    monkeypatch.setattr(audit, "latest_pillow", lambda: "13.0.0")
    package = {"name": "pillow", "version": "13.0.0"}
    vuln = {"id": "GHSA-rr9w-vmjp-9cg9", "fix_versions": []}
    if request.param == "pip":
        data = {"dependencies": [{**package, "vulns": [vuln]}], "fixes": []}
    else:
        data = {"summary": {"audited_packages": 1, "vulnerabilities": 1, "adverse_statuses": 0},
                "vulnerabilities": [{**vuln, "dependency": package}], "adverse_statuses": []}
    return CompletedProcess([], 1, stdout=json.dumps(data))


def test_pillow_exception_is_time_limited(report, tmp_path, capsys):
    deadline = datetime(2027, 1, 5, 23, 16, tzinfo=timezone.utc)
    audit.check(report, deadline - timedelta(seconds=1), tmp_path)
    assert "::warning::" in capsys.readouterr().out
    with pytest.raises(ValueError, match="expired"):
        audit.check(report, deadline, tmp_path)


@pytest.mark.parametrize("before,after", [
    ("pillow", "other"), ("13.0.0", "12.0.0"), ("rr9w", "xxxx"),
    ('"fix_versions": []', '"fix_versions": ["13.0.1"]'),
])
def test_no_other_exceptions(report, tmp_path, before, after):
    report.stdout = report.stdout.replace(before, after)
    with pytest.raises(ValueError, match="outside"):
        audit.check(report, audit.EXPIRES - timedelta(days=1), tmp_path)


def test_incomplete_scan_blocks(report, tmp_path):
    data = json.loads(report.stdout)
    if "dependencies" in data:
        data["dependencies"].append({"name": "other", "version": "1", "skip_reason": "unknown"})
    else:
        data["adverse_statuses"].append({"name": "other"})
    now = audit.EXPIRES - timedelta(days=1)
    with pytest.raises(ValueError):
        audit.check(CompletedProcess([], 1, stdout=json.dumps(data)), now, tmp_path)
    report.returncode = 2
    with pytest.raises(ValueError, match="Scanner failed"):
        audit.check(report, now, tmp_path)
    report.returncode = 1
    report.stdout = "{"
    with pytest.raises(json.JSONDecodeError):
        audit.check(report, now, tmp_path)


def test_second_finding_blocks(report, tmp_path):
    data = json.loads(report.stdout)
    if "dependencies" in data:
        data["dependencies"][0]["vulns"].append({"id": "other", "fix_versions": []})
    else:
        data["vulnerabilities"].append({**data["vulnerabilities"][0], "id": "other"})
        data["summary"]["vulnerabilities"] += 1
    report.stdout = json.dumps(data)
    with pytest.raises(ValueError, match="outside"):
        audit.check(report, audit.EXPIRES - timedelta(days=1), tmp_path)


def test_release_lookup_failure_blocks(report, tmp_path, monkeypatch):
    def unavailable():
        raise OSError("offline")

    monkeypatch.setattr(audit, "latest_pillow", unavailable)
    with pytest.raises(OSError, match="offline"):
        audit.check(report, audit.EXPIRES - timedelta(days=1), tmp_path)


def test_image_math_and_new_releases_block(report, tmp_path, monkeypatch):
    now = audit.EXPIRES - timedelta(days=1)
    monkeypatch.setattr(audit, "latest_pillow", lambda: "13.0.1")
    with pytest.raises(ValueError, match="release changed"):
        audit.check(report, now, tmp_path)
    for module in ("ImageMath", "_imagingmath"):
        (tmp_path / "new.py").write_text(f"from PIL import {module}")
        with pytest.raises(ValueError, match="ImageMath usage"):
            audit.check(report, now, tmp_path)


def test_clean_scan_needs_no_exception_after_expiry(report, tmp_path):
    data = json.loads(report.stdout)
    if "dependencies" in data:
        data["dependencies"][0]["vulns"] = []
    else:
        data["vulnerabilities"] = []
        data["summary"]["vulnerabilities"] = 0
    report.stdout = json.dumps(data)
    with pytest.raises(ValueError):
        audit.check(report, audit.EXPIRES, tmp_path)
    report.returncode = 0
    audit.check(report, audit.EXPIRES, tmp_path)

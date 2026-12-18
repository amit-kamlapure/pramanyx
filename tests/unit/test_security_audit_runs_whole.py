"""The dependency workflow checks the entire lock, even after one scan fails.

Found 2026-11-08: from its first run on 2026-11-05, `pip-audit --strict` stopped on the project's own `-e .` line
(`pramanyx 0.1.0`, not on PyPI) before auditing anything, and the npm audit after it was skipped — red on every push
to main, read by nobody as "the scan never ran". Run whole, it found 186 advisories in 23 Python packages and 29 in
npm. These pin the two causes; the advisories themselves are the scan's to report, not this test's.
"""
from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "security.yml"


def _steps() -> dict[str, dict]:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    return {s.get("name", ""): s for s in jobs["dependency-audit"]["steps"]}


def test_the_python_audit_leaves_out_the_project_itself():
    run = _steps()["pip-audit over uv.lock"]["run"]
    export = next(line for line in run.splitlines() if "uv export" in line)
    assert "--no-emit-project" in export, (
        "uv export writes the project's own `-e .`; pip-audit --strict fails on it and audits nothing")
    assert "--strict" in run                      # an unauditable dependency is still a failure, said


def test_dependency_prs_also_audit_versions_not_selected_on_the_runner():
    # A Python patch-level marker hid a vulnerable Soup Sieve from the single-interpreter audit.
    workflow = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
    paths = workflow["on"]["pull_request"]["paths"]
    for folder in ("web", "bots/slack"):
        assert {f"{folder}/package.json", f"{folder}/package-lock.json"} <= set(paths)
    assert {"pyproject.toml", "uv.lock"} <= set(paths)
    step = _steps()["Audit all locked Python variants"]
    assert step["run"] == "uv audit --locked"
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

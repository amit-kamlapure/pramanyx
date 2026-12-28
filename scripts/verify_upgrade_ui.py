"""Check restart, interrupted upgrade, recovery and upgrade in signed Chrome.

Use a disposable checkout and HOME under /private/tmp, a fresh output directory,
and an independently started web server at localhost:3001. Disable schedulers
and dotenv as for verify_retail_case.py.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import chdir, contextmanager
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

import local_doctor
import verify_retail_case as retail
from verify_catalog_paths import sign_in
from verify_governance_ui import member
from verify_incremental_ui import ORIGIN, local_signing_keys


@contextmanager
def signed_pages(browser, credential, roles, *, provision=None):
    if provision:
        for role in roles:
            httpx.post(
                f"http://127.0.0.1:{retail.PORT}/scim/v2/Users",
                trust_env=False,
                headers={"Authorization": "Bearer " + provision},
                json={"userName": role + "@example.invalid", "active": True},
            ).raise_for_status()
        # All tokens must be issued after the last provisioning timestamp.
        time.sleep(1.1)
    pages = {}
    try:
        for role in roles:
            pages[role] = sign_in(
                browser,
                ORIGIN,
                retail.API,
                credential,
                role + "@example.invalid",
                [ORIGIN + "/", retail.API + "/"],
            )
        yield pages
    finally:
        for page in pages.values():
            page.context.close()


def reviewed_case(page, cid, saved, result):
    view = retail.visit(page, cid, saved)
    assert view["version"] == result["revision"] and not view["pending"]
    assert view["decision"] == result["decision"]
    assert view["events"] == saved["events"]
    change, check, review = view["history"][-3:]
    assert change["kind"] == "Correction" and check["kind"] == "Outcome checked"
    assert review["kind"] == "Reviewed" and review["text"] == retail.NOTE
    head = view["events"][0]
    readings = [head["prior"], head["current"], change["current"], check["current"]]
    assert [r["receipt"] for r in readings] == result["receipts"]
    assert [r["values"] for r in readings] == result["readings"]
    case = page.get_by_test_id("retail-case")
    for text in (
        retail.DECISION,
        "Corrected net sales · $90.00",
        "$30.00 posted refunds",
        "Unchanged net sales · $90.00",
        retail.NOTE,
    ):
        expect(case).to_contain_text(text)
    for receipt in result["receipts"]:
        expect(case).to_contain_text("SQL receipt " + receipt)
    return view


def reopen(pages, cid, reviewed, result, out, phase):
    owner = pages["finance"]
    retail.metric(owner, cid, retail.BEFORE, 15000)
    retail.metric(owner, cid, retail.DAY, 9000, cancelled=1, refunded=3000)
    owner.screenshot(path=out / f"{phase}-report.png")
    retail.inbox(owner, cid)
    assert reviewed_case(owner, cid, reviewed, result) == reviewed
    owner.get_by_test_id("retail-case").screenshot(path=out / f"{phase}-history.png")
    peer = pages["colleague"]
    shared = retail.visit(peer, cid, reviewed)
    assert shared["version"] == reviewed["version"] and shared["canControl"]
    assert shared["events"] == reviewed["events"]
    retail.private_to_starter(peer, shared, reviewed["decision"])
    retail.visit(pages["unauthorized"], cid, reviewed, denied=True)


def before_upgrade(browser, serve, root, cid, mapping, credential, token, out, times):
    with serve():
        with signed_pages(
            browser, credential, retail.MEMBERS, provision=token
        ) as pages:
            saved = retail.start(pages, cid, mapping, out)

    # Change the fixture while the API is down. finish verifies the old evidence
    # on a fresh visit before explicitly requesting the correction.
    retail.post_credit(root, mapping)
    started = time.monotonic()
    with serve():
        times["restart"] = time.monotonic() - started
        with signed_pages(browser, credential, retail.MEMBERS) as pages:
            result = retail.finish(pages, cid, saved, out)
            # finish verifies denial and leaves the owner on the open Finance group.
            member(pages["owner"], "finance@example.invalid", True)
            reviewed = reviewed_case(pages["finance"], cid, saved, result)
            assert reviewed["history"][:-3] == saved["history"]
    return result, reviewed


def operation(tool, root, command, expected, *, interrupt=False, export=None):
    args = [sys.executable, "-B", str(tool), command, "--root", str(root)]
    if export is not None:
        args.extend(["--export", str(export)])
    elif command != "rollback":
        args.extend(["--release", str(expected)])
    if interrupt:
        args.append("--fail-after-migration")
    env = dict(
        PATH=os.environ["PATH"],
        HOME=str(root.parent),
        TMPDIR=str(root.parent),
        PRAMANYX_SKIP_DOTENV="1",
        PRAMANYX_DISABLE_SCHEDULERS="1",
        PRAMANYX_EMBED_BACKEND="disabled",
        PRAMANYX_STATE_DIR=str(root / "data"),
    )
    started = time.monotonic()
    proc = subprocess.run(args, cwd=root, env=env, capture_output=True, text=True)
    if interrupt and proc.returncode == 75:
        return dict(
            command=command,
            exit_code=75,
            elapsed_ms=round((time.monotonic() - started) * 1000),
        )
    if proc.returncode:
        raise RuntimeError(proc.stderr[-500:])
    if interrupt:
        raise RuntimeError("Upgrade continued past the migration interruption")
    report = json.loads(proc.stdout)
    assert report["command"] == command and report["version"] == expected.name
    assert report["release"] == str(expected) and report["data"] == str(root / "data")
    assert type(report["schema"]) is int and report["elapsed_ms"] >= 0
    summary = {k: report[k] for k in ("command", "version", "schema", "elapsed_ms")}
    if "review_generation" in report:
        summary["review_generation"] = report["review_generation"]
    if export:
        assert report["verified"] and report["dry_run"] == (command == "retire-plan")
        summary.update(sha256=report["sha256"], manual_steps=report["manual_steps"])
    print(summary, flush=True)
    return summary


def rollback_access(
    browser,
    serve,
    root,
    tool,
    prior,
    after,
    issuer,
    credential,
    token,
    cid,
    reviewed,
    result,
    out,
):
    """Revoke a real synthetic account after activation. Keep the old Chrome session."""
    admin = "owner@example.invalid"
    removed = "regional@example.invalid"
    api = f"http://127.0.0.1:{retail.PORT}"
    env = {"PRAMANYX_SCIM_TOKEN": token, "PATH": os.environ["PATH"]}

    def offline(release, *flags, bearer="", denied=""):
        pin = hashlib.sha256(
            (release / "release-manifest.json").read_bytes()
        ).hexdigest()
        command = [
            sys.executable,
            "-IB",
            str(tool.with_name("local_api.py")),
            "--root",
            str(root),
            "--issuer",
            issuer,
            "--manifest-sha256",
            pin,
            *map(str, flags),
        ]
        proc = subprocess.run(
            command, input=bearer, capture_output=True, text=True, env=env, timeout=60
        )
        if denied:
            assert proc.returncode and denied in proc.stderr, (
                denied,
                proc.returncode,
                proc.stderr[-350:],
            )
            print("Guard verified", denied, flush=True)
        elif proc.returncode:
            raise RuntimeError(proc.stderr[-400:])
        else:
            return proc.stdout

    def inventory(label):
        target = root.parent / label
        offline(after, "--inventory-output", target)
        return json.loads(target.read_text())

    stale = inventory("before-offboarding")
    assert removed in [row[0] for row in stale["directory"] if row[1]]
    with signed_after_upgrade(browser, serve, after, credential) as old:
        with serve(after):
            session = old.context.request
            assert session.get(retail.API + "/rbac/me").status == 200
            grant = session.post(retail.API + "/auth/delegation")
            assert grant.status == 200, grant.status
            delegated = {"X-Pramanyx-Delegation": grant.json()["token"]}
            assert (
                httpx.get(
                    api + "/auth/delegation", headers=delegated, trust_env=False
                ).status_code
                == 200
            )
            original = credential(admin)
            with httpx.Client(
                base_url=api,
                headers={"Authorization": "Bearer " + token},
                trust_env=False,
            ) as client:
                users = "/scim/v2/Users"
                (found,) = (
                    client.get(users, params={"filter": f'userName eq "{removed}"'})
                    .raise_for_status()
                    .json()["Resources"]
                )
                assert client.delete(users + "/" + found["id"]).status_code == 204
        current = inventory("after-offboarding")
        assert removed not in [row[0] for row in current["directory"]]
        generation = operation(tool, root, "rollback", prior)["review_generation"]
        offline(prior, denied="Administrator review required")
        time.sleep(1.1)

        def review(who, roster, denied="", jwt=None):
            path = root.parent / "review.json"
            path.write_text(
                json.dumps(
                    dict(reviewer=who, generation=generation, current_access=roster)
                )
            )
            path.chmod(0o600)
            return offline(
                prior, "--review", path, bearer=jwt or credential(who), denied=denied
            )

        review(admin, current, "Sign in again after rollback", original)
        review("finance@example.invalid", current, "Administrator required")
        review(admin, stale, "Reconcile current users and grants")
        offline(prior, denied="Administrator review required")
        assert json.loads(review(admin, current))["status"] == "approved"
        time.sleep(1.1)
        with serve():
            assert session.get(retail.API + "/rbac/me").status == 401
            assert (
                httpx.get(
                    api + "/auth/delegation", headers=delegated, trust_env=False
                ).status_code
                == 401
            )
            for jwt in (original, credential(removed)):
                assert httpx.post(
                    api + "/auth/session",
                    headers={"Authorization": "Bearer " + jwt},
                    trust_env=False,
                ).status_code in (401, 403)
            with signed_pages(
                browser, credential, ("owner", "finance", "colleague", "unauthorized")
            ) as pages:
                reopen(pages, cid, reviewed, result, out, "reconciled")
        with serve():
            assert session.get(retail.API + "/rbac/me").status == 401
            assert (
                httpx.get(
                    api + "/auth/delegation", headers=delegated, trust_env=False
                ).status_code
                == 401
            )
            with signed_pages(browser, credential, ("owner",)):
                print("Post-approval restart verified", flush=True)
    return dict(
        retained_offboarding=True,
        stale_inventory_denied=True,
        non_admin_denied=True,
        quarantine_verified=True,
        old_credentials_denied=True,
        fresh_login_verified=True,
    )


@contextmanager
def signed_after_upgrade(browser, serve, after, credential):
    with serve(after):
        old = sign_in(
            browser,
            ORIGIN,
            retail.API,
            credential,
            "owner@example.invalid",
            [ORIGIN + "/", retail.API + "/"],
        )
    try:
        yield old
    finally:
        old.context.close()


def journey(browser, root, prior, after, tool, out):
    spec = importlib.util.spec_from_file_location("local_upgrade", tool)
    upgrade = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = upgrade
    spec.loader.exec_module(upgrade)

    # seed copies the package from its working directory for fixture setup.
    # Move that copy off the server import path before the first startup.
    with chdir(prior):
        cid, mapping = retail.seed(root, renamed=False)
    (root / "data").chmod(0o700)
    (root / "pramanyx").rename(root.parent / "seed-package")
    prepared = operation(tool, root, "prepare", prior)
    token = secrets.token_urlsafe(32)
    times = {}
    with local_signing_keys(root) as (issuer, credential):

        @contextmanager
        def serve(expected=prior):
            with upgrade.serving_lock(root) as active:
                assert active == expected
                pin = hashlib.sha256(
                    (active / "release-manifest.json").read_bytes()
                ).hexdigest()
                cmd = [
                    sys.executable,
                    "-IB",
                    str(tool.with_name("local_api.py")),
                    "--root",
                    str(root),
                    "--issuer",
                    issuer,
                    "--manifest-sha256",
                    pin,
                ]
                with (root / "api.log").open("w") as log:
                    proc = subprocess.Popen(
                        cmd,
                        env={"PRAMANYX_SCIM_TOKEN": token, "PATH": os.environ["PATH"]},
                        stdout=log,
                        stderr=log,
                    )
                    try:
                        deadline = time.monotonic() + 60
                        while (
                            "Uvicorn running on" not in (root / "api.log").read_text()
                        ):
                            if proc.poll() is not None or time.monotonic() > deadline:
                                raise RuntimeError(
                                    (root / "api.log").read_text()[-700:]
                                )
                            time.sleep(0.2)
                        health = local_doctor.check()
                        print("anonymous health", health, flush=True)
                        assert health["ready"]
                        yield
                    finally:
                        if proc.poll() is None:
                            proc.terminate()
                            try:
                                proc.wait(timeout=15)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                                proc.wait()

        result, reviewed = before_upgrade(
            browser, serve, root, cid, mapping, credential, token, out, times
        )
        interrupted = operation(tool, root, "upgrade", after, interrupt=True)
        try:
            with upgrade.serving_lock(root):
                raise AssertionError("Interrupted installation allowed serving")
        except ValueError as exc:
            assert "rollback" in str(exc).lower()
        operations = [prepared, interrupted]
        for command, expected in (("rollback", prior), ("upgrade", after)):
            report = operation(tool, root, command, expected)
            operations.append(report)
            if command == "rollback":
                assert report["schema"] == prepared["schema"]
            else:
                assert report["schema"] > prepared["schema"]
            started = time.monotonic()
            with serve(expected):
                roles = ("finance", "colleague", "unauthorized")
                with signed_pages(browser, credential, roles) as pages:
                    reopen(pages, cid, reviewed, result, out, command)
            times[command + "_verification"] = time.monotonic() - started
        dest = root.parent / "export"
        for command in ("export", "retire-plan"):
            operations.append(operation(tool, root, command, after, export=dest))
            assert dest.exists() and (root / "data").is_dir()
        assert operations[-2]["sha256"] == operations[-1]["sha256"]
        result["access_recovery"] = rollback_access(
            browser,
            serve,
            root,
            tool,
            prior,
            after,
            issuer,
            credential,
            token,
            cid,
            reviewed,
            result,
            out,
        )
    result.update(
        connection=cid,
        operations=operations,
        seconds=times,
        case_history_verified=["restart", "rollback", "upgrade"],
        lost_case_changes=0,
        remaining_manual_steps=operations[-1]["manual_steps"],
    )
    return result


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "output_dir",
        "prior_release_root",
        "next_release_root",
        "local_upgrade",
    ):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    out = args.output_dir.resolve()
    prior = args.prior_release_root.resolve()
    after = args.next_release_root.resolve()
    tool = args.local_upgrade.resolve()
    source = Path(__file__).resolve().parents[1]
    if (
        not __debug__
        or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1"
        or os.environ.get("PRAMANYX_DISABLE_SCHEDULERS") != "1"
        or Path.cwd() != source
        or not args.local_upgrade.is_absolute()
        or tool.name != "local_upgrade.py"
        or not tool.is_file()
        or not all(
            retail.SCRATCH in p.parents
            for p in (
                source,
                Path.home().resolve(),
                out,
                prior,
                after,
                tool,
            )
        )
        or prior.name == after.name
        or not all((p / "pramanyx/api.py").is_file() for p in (prior, after))
        or any(out.is_relative_to(p) for p in (prior, after))
        or out.exists()
        or args.output_dir.is_symlink()
    ):
        parser.error(
            "Use an isolated checkout, HOME, fresh output, two releases and an absolute "
            "local_upgrade.py path under /private/tmp with assertions enabled, "
            "schedulers and dotenv disabled."
        )
    return out, prior, after, tool


def main():
    out, prior, after, tool = arguments()
    out.mkdir(mode=0o700)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(dir=retail.SCRATCH, prefix="upgrade-ui-") as tmp:
        root = Path(tmp) / "installation"
        root.mkdir(mode=0o700)
        os.environ["TMPDIR"] = tmp
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                result = journey(browser, root, prior, after, tool, out)
            finally:
                browser.close()
    result["seconds"]["total"] = time.monotonic() - started
    (out / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    print("Signed Chrome restart, rollback and upgrade passed", out, flush=True)


if __name__ == "__main__":
    main()

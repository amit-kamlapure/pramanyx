"""Replay a retail year in visible Chromium. Invoke from the repository root."""

import argparse
import hashlib
import importlib
import json
import os
import subprocess
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from .lifecycle import CHECKS, signed_run
from .report import save

HERE = Path(__file__).parent
CALENDAR = json.loads((HERE / "calendar.json").read_text())
GROUPS = {
    "business": [0, 2, 4, 11, 13, 14, 15, 20, 21, 26, 39, 42, 45, 48, 51, 365],
    "operations": [23, 29, 30, 32, 33, 34, 35, 43],
    "engineering": [9, 18, 19, 36, 46],
    "analytics": [7, 8, 12, 22, 37, 41],
    "administration": [1, 6, 16, 17, 27, 28, 47, 49],
    "conversation": [5, 24, 31, 40, 44, 52],
    "governance": [3, 10, 25, 38, 50],
}
SMOKE = {2, 4, 11, 13, 45}
MODULE = {n: k for k, values in GROUPS.items() for n in values}
WEEKS = {int(code[1:]): code for code in CALENDAR}


def plan(selection):
    if (
        set(WEEKS) != {0, *range(1, 53), 365}
        or MODULE.keys() != WEEKS.keys()
        or sum(map(len, GROUPS.values())) != len(WEEKS)
        or len({v["role"] for v in CALENDAR.values()}) != 15
    ):
        raise ValueError("Invalid calendar or missing/duplicate workflow")
    if selection.upper() in {"P0", "P1", "P2"}:
        return [
            n
            for n, code in WEEKS.items()
            if CALENDAR[code]["priority"] == selection.upper()
        ]
    if selection == "all":
        return list(WEEKS)
    if selection == "smoke":
        return sorted(SMOKE)
    wanted = set()
    for item in selection.split(","):
        if item in GROUPS:
            wanted.update(GROUPS[item])
        else:
            wanted.add(int(item.lstrip("WD")))
    if not wanted or not wanted.issubset(WEEKS):
        raise ValueError("Unknown week or group")
    return sorted(wanted)


def build_info():
    info = {}
    for name, args in [
        ("revision", ["rev-parse", "HEAD"]),
        ("diff", ["diff", "--binary", "HEAD", "--", "pramanyx", "web"]),
    ]:
        try:
            raw = subprocess.check_output(["git", *args], cwd=HERE.parents[1])
            info[name] = (
                raw.decode().strip()
                if name == "revision"
                else hashlib.sha256(raw).hexdigest()
            )
        except (OSError, subprocess.CalledProcessError):
            info[name] = "unknown"
    try:
        root = HERE.parents[1]
        files = subprocess.check_output(
            [
                "git",
                "ls-files",
                "--others",
                "--exclude-standard",
                "-z",
                "--",
                "pramanyx",
                "web",
            ],
            cwd=root,
        ).split(b"\x00")
        sources = hashlib.sha256()
        for item in sorted(filter(None, files)):
            path = root / os.fsdecode(item)
            if (
                path.is_file()
                and not path.is_symlink()
                and path.suffix in {".py", ".ts", ".tsx", ".css", ".json"}
            ):
                sources.update(item)
                sources.update(hashlib.sha256(path.read_bytes()).digest())
        info["new_sources"] = sources.hexdigest()
    except (OSError, subprocess.CalledProcessError):
        info["new_sources"] = "unknown"
    suite = hashlib.sha256()
    for path in [*sorted(HERE.iterdir()), HERE.parent / "verify_identity_ui.py"]:
        if path.suffix in {".py", ".json"}:
            suite.update(path.name.encode() + b"\x00")
            suite.update(hashlib.sha256(path.read_bytes()).digest())
    info["suite"] = suite.hexdigest()
    return info


def home(page, url):
    page.set_viewport_size({"width": 1440, "height": 910})
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    switch = page.get_by_title("Switch workspace", exact=True)
    expect(switch).to_be_visible(timeout=60000)
    if "Default" not in switch.inner_text():
        switch.click()
        page.get_by_text("Default", exact=True).filter(visible=True).last.click()
        expect(switch).to_contain_text("Default")
    expect(
        page.get_by_text("Home", exact=True).filter(visible=True).first
    ).to_be_visible()
    expect(page.get_by_text("Recent work", exact=True).first).to_be_visible(
        timeout=18000
    )


def execute(page, n, args, lifecycle):
    code = WEEKS[n]
    start = time.monotonic()
    result = dict(CALENDAR[code], code=code, module=MODULE[n], status="fail")
    try:
        page.bring_to_front()
        home(page, args.origin)
        workflow = importlib.import_module("." + MODULE[n], __package__)

        def capture(tab, key):
            shot = args.out / f"{code}-{key}.png"
            tab.screenshot(
                path=shot,
                animations="disabled",
                mask=[tab.locator("input[type=password]:visible")],
            )
            result.setdefault("attachments", {})[shot.name] = hashlib.sha256(
                shot.read_bytes()
            ).hexdigest()

        if n in (9, 37) or MODULE[n] == "business":
            status, note = workflow.run(page, n, capture=capture)
        elif n in CHECKS and args.signed_profiles:
            if not lifecycle:
                raise RuntimeError(
                    "Signed profile drill failed. Review the lifecycle screenshots and log."
                )
            result["signed_images"] = CHECKS[n]
            status, note = workflow.run(page, n, signed=True)
        else:
            status, note = workflow.run(page, n)
        if n == 365 and status == "pass":
            from .retail import check_expiry

            evidence = check_expiry(args)
            expired = args.out / "D365-expired.png"
            expired.write_bytes(evidence)
            result.setdefault("attachments", {})[expired.name] = hashlib.sha256(
                evidence
            ).hexdigest()
            note += " A separate signed owner session expired and could no longer reopen administration."
        if status.lower() not in ("pass", "partial", "blocked", "fail") or not note:
            raise ValueError("Workflow must return an explicit status and evidence")
        result.update(status=status.lower(), note=note)
    except Exception as error:
        trace = traceback.extract_tb(error.__traceback__)
        line = next(
            (
                f"{Path(x.filename).name} {x.lineno}"
                for x in reversed(trace)
                if Path(x.filename).parent == HERE
            ),
            "browser",
        )
        result["note"] = f"{line} · {type(error).__name__} · {str(error)[:420]}"
    try:
        shot = args.out / (code + ".png")
        page.screenshot(
            path=shot,
            timeout=12000,
            animations="disabled",
            mask=[page.locator("input[type=password]:visible")],
        )
        result.update(
            image=shot.name, sha256=hashlib.sha256(shot.read_bytes()).hexdigest()
        )
    except Exception:
        result.update(
            status="fail", note=result["note"] + " · Missing browser evidence"
        )
    result["seconds"] = round(time.monotonic() - start, 2)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:3211/")
    parser.add_argument(
        "--isolated-demo",
        action="store_true",
        required=True,
        help="Confirm a disposable local training instance with no external delivery or model billing.",
    )
    parser.add_argument(
        "--weeks",
        default="all",
        help="all, smoke, P0, P1, P2 or comma-separated group names and week numbers",
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="New private evidence directory"
    )
    parser.add_argument(
        "--signed-profiles",
        action="store_true",
        help="Include a fresh signed organization for the access, transfer, rollback and archival checks",
    )
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--keep-open", action="store_true")
    parser.add_argument("--chromium", default=os.getenv("YEAR_ONE_CHROMIUM"))
    parser.add_argument(
        "--baseline", type=Path, help="Compare against results.json from a prior run"
    )
    parser.add_argument(
        "--gate",
        choices=["acceptance", "regression"],
        default="acceptance",
        help="Regression requires a baseline and never approves a release",
    )
    args = parser.parse_args()
    u = urlsplit(args.origin)
    if (
        u.scheme != "http"
        or u.hostname not in ("127.0.0.1", "localhost")
        or not u.port
        or u.username
        or u.password
        or u.path not in ("", "/")
        or u.query
        or u.fragment
    ):
        parser.error("Use a local HTTP origin with an explicit port")
    if args.keep_open and args.headless:
        parser.error("Choose a visible browser to keep open")
    if not __debug__:
        parser.error("Run Python without -O so evidence assertions are active")
    expect.set_options(timeout=12000)
    weeks = plan(args.weeks)
    if args.signed_profiles and (
        args.origin.rstrip("/") != "http://127.0.0.1:3211"
        or not set(weeks).intersection(CHECKS)
    ):
        parser.error(
            "Signed profiles require the local training frontend on 127.0.0.1:3211 and at least one of W01, W06, W16, W17, W27, W28, W47 or W49"
        )
    baseline = json.loads(args.baseline.read_text()) if args.baseline else {}
    previous = {r["code"]: r["status"] for r in baseline.get("results", [])}
    if args.gate == "regression" and (
        not baseline.get("finished")
        or any(previous.get(WEEKS[n]) not in ("partial", "pass") for n in weeks)
    ):
        parser.error(
            "Regression needs a finished baseline with pass or partial for each selected check"
        )
    os.umask(0o077)
    args.out.mkdir(parents=True, exist_ok=False)
    run = dict(
        origin=args.origin,
        mode=args.gate,
        started=datetime.now(timezone.utc).isoformat(),
        build=build_info(),
        selected=[WEEKS[n] for n in weeks],
        results=[],
        finished=False,
    )
    save(args.out, run)
    if args.signed_profiles:
        try:
            print("Starting disposable signed profile drill", flush=True)
            run["lifecycle"] = signed_run(args)
        except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
            print("Signed profile drill failed", error, flush=True)
            run["lifecycle"] = None
        save(args.out, run)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=args.headless,
            executable_path=args.chromium,
            args=["--window-size=1480,1010"],
        )
        sessions = {}
        # Validate the visible destination before running any workflow with writes.
        probe = browser.new_page()
        try:
            home(probe, args.origin)
            from .business import run as inspect_destination

            inspect_destination(probe, 0)
        finally:
            probe.close()
        for n in weeks:
            # Leave the role's browser context intact without running background
            # polling, event streams and a copy of the whole SPA in every tab.
            for tab in sessions.values():
                if not tab.is_closed() and tab.url != "about:blank":
                    tab.goto("about:blank")
            role = CALENDAR[WEEKS[n]]["role"]
            if role not in sessions or sessions[role].is_closed():
                sessions[role] = browser.new_context().new_page()
                sessions[role].set_default_timeout(14000)
            print(WEEKS[n], role, flush=True)
            r = execute(sessions[role], n, args, run.get("lifecycle"))
            r["previous"] = previous.get(r["code"])
            run["results"].append(r)
            print(" ", r["status"], r["note"][:170], flush=True)
            save(args.out, run)
        run["end_build"] = build_info()
        run["build_changed"] = run["build"] != run["end_build"]
        if run["build_changed"]:
            print(
                "Source or suite changed during the run. Both gates are held.",
                flush=True,
            )
        run.update(finished=True, ended=datetime.now(timezone.utc).isoformat())
        save(args.out, run)
        print(run["gate"], args.out.resolve(), flush=True)
        if args.keep_open:
            review = browser.new_page()
            review.goto((args.out / "index.html").resolve().as_uri())
            sessions[role].bring_to_front()
            while browser.is_connected() and any(
                not p.is_closed() for p in sessions.values()
            ):
                time.sleep(1)
                try:
                    next(
                        p for p in sessions.values() if not p.is_closed()
                    ).wait_for_timeout(200)
                except (IndexError, StopIteration):
                    break
        browser.close()
    if args.gate == "regression":
        return 0 if run["regression_gate"] == "stable" else 1
    return 0 if run["gate"] == "eligible" else 1


if __name__ == "__main__":
    raise SystemExit(main())

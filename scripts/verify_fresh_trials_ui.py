"""Run deterministic release tests in a fresh local installation without reusing a reserved cohort."""

import argparse
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

import verify_reliability_ui as reliability
import verify_studies_ui as studies


def verify(out, api):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        try:
            page = browser.new_page(viewport={"width": 1500, "height": 1100})
            page.set_default_timeout(22000)
            expect.set_options(timeout=20000)
            page.goto(reliability.BASE + "?tab=settings&layer=system", timeout=60000)
            page.get_by_role("tab", name="System", exact=True).click()
            page.get_by_label("Backend URL").fill(api)
            with page.expect_request(lambda r: r.url.startswith(api + "/")):
                page.get_by_role("button", name="Save", exact=True).first.click()
            for suite, group in [(reliability, "F"), (studies, "A")]:
                target = out / group
                target.mkdir(parents=True, exist_ok=True)
                with page.expect_response(lambda r: r.url.startswith(api + "/") and r.ok):
                    original = reliability.setup(page)
                try:
                    suite.exercise(page, target)
                finally:
                    if original not in ("On", "Default (on)"):
                        reliability.restore(page, original)
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        shutil.copytree("pramanyx", root / "pramanyx",
                        ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"))
        (root / "data").mkdir()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(PATH=os.environ["PATH"], HOME=temp, PRAMANYX_SKIP_DOTENV="1",
                   PRAMANYX_STATE_DIR=str(root / "data"), PRAMANYX_DISABLE_SCHEDULERS="1",
                   PRAMANYX_CORS_ORIGINS=reliability.BASE.rstrip("/"))
        with (root / "startup.log").open("w") as log:
            proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "pramanyx.api:app",
                                     "--port", str(port), "--host", "127.0.0.1"],
                                    cwd=root, env=env, stdout=log, stderr=log)
            try:
                for _ in range(120):
                    if proc.poll() is not None:
                        raise RuntimeError("Local test server failed to start")
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=1):
                            break
                    except OSError:
                        time.sleep(.5)
                else:
                    raise TimeoutError("Local test server startup timed out")
                verify(args.out, f"http://127.0.0.1:{port}")
            finally:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    main()

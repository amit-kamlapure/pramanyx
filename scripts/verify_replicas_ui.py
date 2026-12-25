"""A disposable Postgres-backed multi-worker service. Drive it solely via the retail UI.

Requires the local web UI, a local Docker postgres:16 image and a copy of
the retail DuckDB fixture. No hosted infrastructure or shared application state.
"""
import argparse
import os
from pathlib import Path
import secrets
import signal
import shutil
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

from verify_capacity_ui import select_metric, verify_reads
from verify_identity_ui import approve_fixture_metric


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--chromium")
    parser.add_argument("--elastic", action="store_true")
    parser.add_argument("--shots", type=Path, required=True)
    args = parser.parse_args()
    args.shots.mkdir(exist_ok=True, parents=True)
    password = secrets.token_hex(32)
    container = subprocess.check_output([
        "docker", "run", "--rm", "--pull=never", "--detach", "-p", "127.0.0.1::5432",
        "--env", "POSTGRES_PASSWORD", "postgres:16",
    ], text=True, env=dict(os.environ, POSTGRES_PASSWORD=password)).strip()
    try:
        port = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True).strip().split(":")[-1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree("pramanyx", root / "pramanyx",
                            ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"))
            (root / "data").mkdir()
            shutil.copyfile(args.fixture, root / "data" / "pramanyx.duckdb")
            env = dict(PATH=os.environ["PATH"], HOME=tmp, PRAMANYX_SKIP_DOTENV="1",
                       PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_CORS_ORIGINS="http://localhost:3001",
                       PRAMANYX_STATE_DIR=str(root / "data"),
                       PRAMANYX_FIXTURE_DB=str(root / "data" / "pramanyx.duckdb"),
                       PRAMANYX_DB_URL=f"postgresql://postgres:{password}@127.0.0.1:{port}/postgres")
            with open(root / "startup.log", "w") as log:
                def server(n):
                    if args.elastic and n > 1:
                        return subprocess.Popen([sys.executable, "-m", "pramanyx.elastic",
                                                "--port", "18186", "--maximum", "2",
                                                "--idle", "12", "--reads-per-worker", "1"],
                                                cwd=root, env=env, stdout=log, stderr=log)
                    return subprocess.Popen([sys.executable, "-m", "uvicorn", "pramanyx.api:app",
                                             "--host", "127.0.0.1", "--port", "18186", "--workers", str(n),
                                             "--timeout-graceful-shutdown", "4"],
                                            cwd=root, env=env, stdout=log, stderr=log)

                def stop(process):
                    process.terminate()
                    try:
                        process.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)

                time.sleep(3)
                proc = server(1)
                try:
                    with sync_playwright() as pw:
                        b = pw.chromium.launch(executable_path=args.chromium)
                        p = b.new_page(viewport={"width": 1440, "height": 1080})
                        p.set_default_timeout(18000)
                        try:
                            origin = "http://localhost:3001"
                            time.sleep(13)
                            p.goto(origin + "/?tab=settings&layer=system&conn=fixture")
                            p.get_by_role("tab", name="System").click()
                            p.get_by_label("Backend URL").fill("http://localhost:18186")
                            p.get_by_role("button", name="Save", exact=True).first.click()
                            p.wait_for_timeout(850)
                            p.goto(origin + "/?tab=settings&layer=system&conn=fixture")
                            expect(p.get_by_label("Backend URL")).to_have_value("http://localhost:18186")
                            expect(p.get_by_role("contentinfo").first.get_by_text("Fixture DB (demo)", exact=False).first).to_be_visible(timeout=22000)
                            approve_fixture_metric(p)
                            print("Approved fixture metric through the UI", flush=True)
                            p.goto('about:blank')
                            stop(proc)
                            proc = server(3)
                            time.sleep(14)
                            select_metric(p, origin, "Fixture DB (demo)", "Returned items")
                            panel = p.get_by_role("region", name="Concurrent reads")
                            if args.elastic:
                                verify_reads(p, "60", args.shots, "elastic-start", count=24)
                                expect(panel.get_by_text("API pool · 1 of 2 online")).to_be_visible()
                                p.wait_for_timeout(10500)
                                p.reload()
                                select_metric(p, origin, "Fixture DB (demo)", "Returned items")
                            verify_reads(p, "60", args.shots, "elastic-grown" if args.elastic else "replicas", count=24)
                            panel = p.get_by_role("region", name="Concurrent reads")
                            panel.get_by_text("Read timings", exact=True).click()
                            workers = set(panel.locator("tbody tr td:nth-child(2)").all_text_contents())
                            assert len(workers) > 1, "Only one worker served this run"
                            expect(panel.get_by_text("Peak workspace use · 2 of 2 slots")).to_be_visible()
                            print("Multiple workers served verified reads within the same workspace limit", flush=True)
                            if args.elastic:
                                expect(panel.get_by_text("API pool · 2 of 2 online")).to_be_visible()
                                p.goto("about:blank")
                                p.wait_for_timeout(18000)
                                select_metric(p, origin, "Fixture DB (demo)", "Returned items")
                                verify_reads(p, "60", args.shots, "elastic-idle", count=2)
                                expect(panel.get_by_text("API pool · 1 of 2 online")).to_be_visible()
                                panel.get_by_text("Read timings", exact=True).click()
                                before = panel.locator("tbody tr td:nth-child(2)").first.inner_text()
                                p.goto("about:blank")
                                # Terminate only the spawned child of this disposable supervisor.
                                listing = subprocess.check_output(
                                    ["ps", "-ax", "-o", "pid=,ppid=,command="], text=True)
                                children = [int(cols[0]) for line in listing.splitlines()
                                            if len(cols := line.split(None, 2)) == 3
                                            and cols[1] == str(proc.pid) and "spawn_main" in cols[2]]
                                if len(children) != 1 or proc.poll() is not None:
                                    raise RuntimeError("Expected one disposable API worker")
                                os.kill(children[0], signal.SIGTERM)
                                p.wait_for_timeout(14000)
                                select_metric(p, origin, "Fixture DB (demo)", "Returned items")
                                verify_reads(p, "60", args.shots, "elastic-restored", count=6)
                                panel.get_by_text("Read timings", exact=True).click()
                                assert before not in panel.locator("tbody tr td:nth-child(2)").all_text_contents()
                                print("Replacement worker returned the original result", flush=True)
                        except Exception:
                            print(p.locator("body").inner_text()[-630:], flush=True)
                            p.screenshot(path=args.shots / "replicas-error.png")
                            raise
                        finally:
                            b.close()
                except Exception:
                    diagnostics = (root / "startup.log").read_text().replace(password, "[redacted]")
                    print("\n".join(line[:170] for line in diagnostics.splitlines()
                                    if line.startswith(("psycopg", "Runtime", "Value", "Type", "duckdb"))
                                    or "admission.py" in line)[-1250:])
                    print("\n".join(x[:145] for x in diagnostics.splitlines() if "Started server" in x or "startup complete" in x or "Application startup" in x or "Traceback" in x or "Exception" in x)[-750:])
                    print("\n".join(line[:190] for line in diagnostics.splitlines()
                                    if "Error" in line or "ERROR" in line)[-1100:], flush=True)
                    raise
                finally:
                    stop(proc)
    finally:
        subprocess.run(["docker", "stop", container], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()

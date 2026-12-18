"""Build a fresh retail ontology via the local UI and check live join evidence.

Run from the repo root with a retail.duckdb fixture and an optional --chromium
executable. Requires the web demo on localhost:3001 and a free port 18188.
The backend, fixture copy and browser context are disposable. No model keys,
existing ontology cache, overrides, approvals or published edits are needed.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

WEB = "http://localhost:3001"
PORT = "18188"
BACKEND = "http://localhost:" + PORT


@contextmanager
def isolated_backend(fixture):
    with tempfile.TemporaryDirectory(prefix="pr74-ontology-") as tmp:
        root = Path(tmp)
        shutil.copytree(
            "pramanyx", root / "pramanyx",
            ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"),
        )
        state = root / "data"
        state.mkdir()
        shutil.copyfile(fixture, state / "pramanyx.duckdb")
        env = dict(
            PATH=os.environ["PATH"],
            HOME=tmp,
            PRAMANYX_SKIP_DOTENV="1",
            PRAMANYX_DISABLE_SCHEDULERS="1",
            PRAMANYX_CORS_ORIGINS=WEB,
            PRAMANYX_STATE_DIR=str(state),
        )
        log = root / "startup.log"
        with log.open("w") as output:
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "pramanyx.api:app", "--port", PORT, "--host", "127.0.0.1"],
                env=env, cwd=root, stdout=output, stderr=output,
            )
            try:
                # Never point the browser at another process if the port is taken.
                for _ in range(300):
                    if proc.poll() is not None:
                        raise RuntimeError("Isolated backend could not start. Check port " + PORT)
                    if "Uvicorn running on http://127.0.0.1:" + PORT in log.read_text(errors="replace"):
                        break
                    time.sleep(0.2)
                else:
                    raise TimeoutError("Timed out starting the disposable backend")
                yield proc
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=20)


def capture(page, name):
    page.screenshot(path=f"/private/tmp/pr74-ontology-fresh-{name}.png")


def choose(page, label, value):
    page.get_by_label(label, exact=True).first.click()
    page.get_by_role("option", name=value, exact=True).click()


def build(page, proc):
    page.goto(WEB + "/?tab=settings&layer=system&conn=fixture")
    page.get_by_role("tab", name="System").click()
    backend = page.get_by_label("Backend URL")
    backend.fill(BACKEND)
    backend.press("Enter")
    expect(page.get_by_text("Connected", exact=True).first).to_be_visible()
    page.reload()
    expect(backend).to_have_value(BACKEND)
    expect(page.get_by_text(BACKEND, exact=True).first).to_be_visible()
    capture(page, "system")
    page.goto(WEB + "/?tab=ontology&conn=fixture")
    page.get_by_label("Which ontology", exact=True).get_by_text("Connection", exact=True).first.click()
    expect(page.get_by_test_id("ontology-build-door")).to_be_visible()
    scope = page.get_by_test_id("ontology-schema-scope")
    expect(scope).to_be_visible(timeout=30000)
    if scope.inner_text().strip() != "thelook":
        choose(page, "Schema scope", "thelook")
    expect(scope).to_have_text("thelook")
    expect(page.get_by_text("No ontology has been built for this connection yet.")).to_be_visible()
    door = page.get_by_role("button", name="Build the ontology for thelook", exact=True)
    expect(door).to_be_visible()
    capture(page, "empty")
    door.click()
    if proc.poll() is not None:
        raise RuntimeError("The isolated backend stopped before the build")
    page.get_by_role("button", name="Rebuild ontology now", exact=True).click()
    created = page.get_by_test_id("ontology-new")
    expect(created.or_(page.get_by_text("Ontology could not be rebuilt.", exact=False))).to_be_visible(timeout=90000)
    expect(created).to_be_visible()
    expect(page.get_by_text("4 entities · 4 links", exact=True)).to_be_visible(timeout=20000)
    expect(page.get_by_text("4 of 4 links measured", exact=False).first).to_be_visible()
    expect(page.get_by_text("No release yet", exact=True)).to_be_visible()
    # In particular, a unique pair containing an already unique ID must not
    # obscure the single-column grain or remove its joins from suggestions.
    for table, rows, key in (
        ("orders", "300", "order_id"), ("order_items", "600", "id"),
        ("products", "50", "id"), ("users", "100", "id"),
    ):
        row = page.get_by_test_id("ontology-type-row").filter(has_text="thelook." + table)
        expect(row.get_by_role("cell", name=rows, exact=True)).to_be_visible()
        expect(row.get_by_role("cell", name="✓ " + key, exact=True)).to_be_visible()
    capture(page, "register")
    print("Fresh register · four measured identities, four measured links, no release")


def verify_joins(page):
    page.get_by_label("Ontology view", exact=True).get_by_text("Impact", exact=True).first.click()
    finder = page.get_by_role("region", name="Find a join path")
    review = page.get_by_role("region", name="Review join keys")
    table = page.get_by_role("table", name="Impact by relationship")

    def press(name):
        page.get_by_role("button", name=name, exact=True).click()

    def simulate(total):
        expect(table).to_have_count(0)
        expect(review).not_to_contain_text("Live counts")
        press("Simulate impact")
        expect(table).to_be_visible(timeout=30000)
        expect(review).to_contain_text("Live counts")
        expect(page.get_by_text(total, exact=True)).to_be_visible()

    def clear_path():
        press("Remove from step 1")
        expect(table).to_have_count(0)
        expect(review).to_have_count(0)
        expect(page.get_by_role("button", name="Simulate impact", exact=True)).to_be_disabled()

    choose(page, "Source entity", "Order")
    choose(page, "Destination entity", "Product")
    expect(finder).to_contain_text("Multiple paths")
    expect(finder).to_contain_text("Order → OrderItem → Product")
    expect(finder).to_contain_text("May include other records sharing the same User.id")
    expect(finder).not_to_contain_text("_at =")
    capture(page, "paths")
    press("Use path 1")
    expect(review).to_contain_text("1 · Order.order_id → OrderItem.order_id")
    expect(review).to_contain_text("2 · OrderItem.product_id → Product.id")
    simulate("300 → 600")
    expect(review).to_contain_text("Measured 1:N · 300 of 300 source rows match")
    expect(review).to_contain_text("Measured N:1 · 600 of 600 source rows match")
    expect(review).to_contain_text("Fanout can inflate totals")
    expect(page.get_by_text("200 matched more than once · Peak 3", exact=False)).to_be_visible()
    capture(page, "impact")
    press("Count each source once")
    expect(page.get_by_text("300 → 300", exact=True)).to_be_visible()
    print("Preferred order path · 600 rows, 200 repeated orders, 300 counted once")
    clear_path()

    choose(page, "Destination entity", "Product")
    press("Use path 2")
    simulate("300 → 1,800")
    expect(review).to_contain_text("other records sharing User.id")
    capture(page, "shared-user")
    print("Alternate path through User · 1,800 rows with a shared-key warning")
    clear_path()

    choose(page, "Next relationship", "Try other keys · OrderItem")
    choose(page, "Join 1 left", "user_id")
    choose(page, "Join 1 right", "user_id")
    simulate("300 → 1,800")
    expect(review).to_contain_text("Measured N:N")
    expect(review).to_contain_text("Both keys repeat")
    expect(review).to_contain_text("Extra rows · 1,500")
    capture(page, "many")
    choose(page, "Join 1 left", "returned_at")
    choose(page, "Join 1 right", "returned_at")
    simulate("300 → 60")
    expect(review).to_contain_text("30 of 300 source rows match (10.0%)")
    expect(review).to_contain_text("Null keys · 270 → 540")
    capture(page, "time")
    choose(page, "Review keys for step 1", "order_id = order_id")
    simulate("300 → 600")
    expect(page.get_by_text("Previous simulation with Order.returned_at", exact=False)).to_contain_text(
        "30 source rows matched · Final value 60"
    )
    capture(page, "comparison")
    print("Custom keys · many-to-many fanout, timestamp row loss and comparison after switching keys")
    clear_path()

    choose(page, "Source entity", "OrderItem")
    choose(page, "Next relationship", "Order · order_id = order_id")
    simulate("600 → 600")
    expect(review).to_contain_text("Measured N:1 · 600 of 600 source rows match")
    expect(review).to_contain_text("Extra rows · 0")
    expect(page.get_by_text("No release yet", exact=True)).to_be_visible()
    capture(page, "reverse")
    print("Reverse order join · all 600 items preserved, no release")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    with isolated_backend(args.fixture) as proc, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        context = browser.new_context(viewport={"width": 1550, "height": 1300}, color_scheme="dark")
        page = context.new_page()
        page.set_default_timeout(15000)
        try:
            build(page, proc)
            verify_joins(page)
        except Exception:
            capture(page, "failure")
            print(page.locator("body").inner_text()[:3200])
            raise
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    main()

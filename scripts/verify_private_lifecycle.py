"""Exercise directory suspension and fresh sign-in in four disposable Chrome contexts.

Run from an isolated source tree. Set NEXT_PUBLIC_API_URL=http://localhost:18381
when launching the web server on localhost:3001. No external directory or messages.
"""
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import time

import httpx
from playwright.sync_api import expect, sync_playwright

from verify_incremental_ui import ORIGIN, local_signing_keys, service

PORT = 18381
USERS = ("owner@example.invalid", "reader@example.invalid")


def test_sessions(browser, root, output):
    key = secrets.token_urlsafe(40)
    controls = {"Authorization": "Bearer " + key}
    people = {}
    with local_signing_keys(root) as (issuer, credential), httpx.Client(
            base_url=f"http://127.0.0.1:{PORT}/scim/v2/", headers=controls, trust_env=False) as directory:
        def activate(name, active):
            row = directory.patch("Users/" + people[name], json={
                "Operations": [{"op": "replace", "path": "active", "value": active}]})
            assert row.raise_for_status().json()["active"] is active

        def signed_out(page):
            button = page.get_by_role("button", name="Sign in", exact=True).first
            expect(button).to_be_visible(timeout=20000)
            return button

        def login(page, name):
            signed_out(page).click()
            expect(page.get_by_role("dialog")).to_contain_text(issuer)
            page.get_by_label("ID token").fill(credential(name))
            page.get_by_role("button", name="Continue", exact=True).click()
            expect(page.get_by_title(name, exact=True)).to_be_visible(timeout=20000)

        def visit(page):
            page.goto(ORIGIN + "/?tab=home", timeout=50000)

        def verify_suspended(pages, name):
            for page in pages[name]:
                visit(page)
                signed_out(page)
                expect(page.get_by_title(name, exact=True)).to_have_count(0)

        with service(root, PORT, issuer=issuer, scim_token=key):
            for name in USERS:
                result = directory.post("Users", json={"userName": name, "active": True})
                people[name] = result.raise_for_status().json()["id"]
            time.sleep(1.1)  # sign-in must be newer than the provisioning second
            pages = {name: [browser.new_page(), browser.new_page()] for name in USERS}
            for name in USERS:
                for page in pages[name]:
                    visit(page)
                    login(page, name)
            print("Two users each signed in twice.", flush=True)
            for name in USERS:
                activate(name, False)
                verify_suspended(pages, name)
                print("Both sessions signed out for", name, flush=True)
            pages[USERS[0]][0].screenshot(path=output / "suspended.png")

        with service(root, PORT, issuer=issuer, scim_token=key):
            for name in USERS:
                verify_suspended(pages, name)
                activate(name, True)
                verify_suspended(pages, name)
            print("Suspension survived restart. Restoration did not restore sessions.", flush=True)
            time.sleep(1.1)
            for name in USERS:
                login(pages[name][0], name)
                signed_out(pages[name][1])
                print("Fresh sign-in confirmed. The other browser remained signed out.", flush=True)
            pages[USERS[1]][0].screenshot(path=output / "fresh-sign-in.png")
        for pair in pages.values():
            for page in pair:
                page.close()


if __name__ == "__main__":
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="private-lifecycle-") as tmp, sync_playwright() as playwright:
        root = Path(tmp)
        shutil.copytree("pramanyx", root / "pramanyx", ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.duckdb*"))
        (root / "data").mkdir()
        chrome = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            print("Chrome", chrome.version, flush=True)
            test_sessions(chrome, root, output)
        finally:
            chrome.close()
    print("PASS")

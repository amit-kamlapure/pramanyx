"""Two disposable OIDC organizations. Run verify_identity_ui.py --portfolio."""
from playwright.sync_api import expect

from verify_reliability_ui import TRAINING, setup


def button(page, label):
    return page.get_by_role("button", name=label, exact=True)


def exercise(browser, check, capture):
    pages = []
    for name in ("owner", "neighbor"):
        page = check(browser, name)
        page.set_default_timeout(20000)
        pages.append(page)
        try:
            setup(page)
            control = page.get_by_role("combobox", name=TRAINING)
            if control.inner_text().strip() != "On":
                control.click()
                page.get_by_role("option", name="On", exact=True).click()
                save = page.get_by_test_id("org-save")
                button(save, "Save").click()
                expect(save).to_contain_text("Saved")
            print("Signed training admin", name, flush=True)
        except Exception:
            capture(page, "settings-failure.png")
            raise

    from verify_l12_ui import SAMPLES, create_release, examples, fill_batch

    owner, neighbor = pages
    for sample in ("Northwind", "theLook"):
        try:
            for who, page in zip(("Primary", "Second"), pages):
                create_release(page, sample, f"{who} · {sample}")
                expect(page.get_by_text("Compact v1 active", exact=True)).to_be_visible()
            panel = owner.get_by_test_id("task-portfolio")
            button(panel, "Monitor outcomes").click()
            fill_batch(panel, examples(sample)[2], sample + " monitoring", "Check drift")
            expect(panel.get_by_text("Compact routing stopped", exact=True)).to_be_visible()
            expect(panel.get_by_text("Returned to reference", exact=True)).to_be_visible()
            capture(owner, f"{sample}-drift-stop.png")
            button(owner, "Retire v1").click()
            button(owner, "Retire version").click()
            expect(owner.get_by_text("Reference active", exact=True)).to_be_visible()
            for who, page, route, foreign in [
                ("Primary", owner, "Reference active", "Second"),
                ("Second", neighbor, "Compact v1 active", "Primary"),
            ]:
                button(page, "All tasks").click()
                row = page.get_by_role("row").filter(has_text=f"{who} · {sample}")
                expect(row).to_contain_text(route)
                expect(button(page, f"{foreign} · {sample}")).to_have_count(0)
                button(page, f"{who} · {sample}").click()
                expect(page.get_by_text(route, exact=True)).to_be_visible()
                panel = page.get_by_test_id("task-portfolio")
                panel.get_by_label("Input value").fill(str(SAMPLES[sample][3]))
                button(panel, "Run prediction").click()
                expect(panel.get_by_role("status")).to_contain_text(route.split()[0] + " · Prediction")
                capture(page, f"L15-{sample}-signed-{who}.png")
                print("Verified", sample, who, route, flush=True)
        except Exception:
            for index, page in enumerate(pages):
                capture(page, f"portfolio-failure-{index}.png")
                print(page.locator("body").inner_text()[-700:])
            raise

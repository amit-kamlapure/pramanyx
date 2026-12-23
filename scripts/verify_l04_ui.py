"""L04/L05 UI-only regression. Use the disposable year-one localhost installation."""
import argparse
import os
import re
from statistics import mean
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def exercise(page, out, dataset, tag):
    retail = dataset == "theLook"
    table, key, shipped, placed, group = (
        ("thelook.orders", "order_id", "shipped_at", "created_at", "num_of_item") if retail else
        ("main.Orders", "OrderID", "ShippedDate", "OrderDate", "ShipVia")
    )
    name = f"{dataset} · Shipment planning {tag}"

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def pick(label, value):
        page.get_by_role("combobox", name=label, exact=True).click()
        page.get_by_role("option", name=value, exact=True).click()

    def fill(label, value):
        page.get_by_label(label, exact=True).fill(value)

    def tab(label):
        page.get_by_role("tab", name=label, exact=True).click()

    def shot(case, description):
        path = out / f"{case}-{dataset}-{description}.png"
        page.screenshot(path=path, animations="disabled")
        print("Verified", path, flush=True)

    page.goto("http://127.0.0.1:3000/?tab=missions", timeout=60000)
    button("Write a mission").click()
    pick("Mission connection", dataset)
    page.locator("#mi-name").fill(name)
    page.locator("#mi-metric").fill("Shipped orders")
    page.locator("#mi-name").click()
    button("Write it").click()
    button("Forecasts & trials").click()
    pick("Source table", table)
    pick("Record key", key)
    pick("Completion date", shipped)
    if not retail:
        pick("Forecast window", "One week")
    fill("Affected share (%)", "50")
    fill("Volume change (%)", "20")
    save = button("Save forecast and alternative")
    expect(save).to_be_disabled()
    fill("What-if assumption", "Extra dispatch capacity covers half of orders.")
    expect(save).to_be_enabled()
    shot("L04", "inputs")
    save.click()
    result = page.get_by_test_id("mission-trial-result")
    for text in ["Observed completions", "80% prediction interval", "Scaled interval", table, "changed by 20%"]:
        expect(result).to_contain_text(text)
    initial = result.inner_text()
    totals = [int(v) for v in re.findall(r"^\d+$", initial, re.M)]
    assert totals == ([22, 21, 22, 22, 21, 22] if retail else [11, 16, 21, 16, 17, 17]), totals

    def check_values(factor):
        text = result.inner_text()
        baseline, simulated = [float(v) for v in re.findall(r"^([\d.]+) completions$", text, re.M)]
        assert abs(baseline - mean(totals)) < .006 and abs(simulated - mean(totals) * factor) < .006
        intervals = re.findall(r"interval · ([\d.]+) – ([\d.]+)", text)
        assert len(intervals) == 2
        low, high = map(float, intervals[0])
        assert low < baseline < high
        for expected, actual in zip((low * factor, high * factor), intervals[1]):
            assert abs(float(actual) - expected) < .012

    check_values(1.1)
    print(initial, flush=True)
    shot("L04", "forecast-and-what-if")
    button("Change assumptions").click()
    fill("Volume change (%)", "-10")
    fill("What-if assumption", "A shorter shift reduces capacity on half the orders.")
    save.click()
    expect(result).to_contain_text("changed by -10%")
    check_values(.95)
    tab("Service trial")
    fill("Hypothesis", "Two-item orders ship as quickly as single items." if retail else
         "Carrier 2 ships as quickly as carrier 1.")
    pick("Start date", placed)
    pick("Group field", group)
    fill("Comparison value", "1")
    fill("Candidate value", "1")
    fill("Record budget per group", "30")
    fill("Maximum mean hours to complete", "18" if retail else "48")
    register = button("Register trial")
    expect(register).to_be_disabled()
    fill("Candidate value", "2")
    register.click()
    expect(result).to_contain_text("Trial #3 · registered")
    expect(result).to_contain_text("0 of 30")
    shot("L05", "registered")
    advance = button("Compare next batch")
    advance.click()
    expect(result).to_contain_text("Halted on service breach")
    expect(result).to_contain_text("10 of 30")
    hours = re.findall(r"([\d.]+) hours to complete", result.inner_text())
    assert hours == (["24", "24"] if retail else ["182.4", "184.8"]), hours
    expect(advance).to_have_count(0)
    print(result.inner_text(), flush=True)
    page.reload(timeout=60000)
    button("Forecasts & trials").click()
    expect(result).to_contain_text("changed by -10%")
    tab("Service trial")
    expect(result).to_contain_text("Halted on service breach")
    expect(advance).to_have_count(0)
    shot("L05", "service-halt")
    tab("History 4")
    for label in ["#3 · Trial #3 · registered", "#4 · Trial #3 · halted"]:
        expect(page.get_by_text(label, exact=False)).to_be_visible()
    page.get_by_text("#1 · Forecast", exact=False).click()
    opened = page.locator("details[open]").get_by_test_id("mission-trial-result")
    expect(opened).to_contain_text("changed by 20%")
    assert opened.inner_text() == initial
    shot("L04", "history")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--only", choices=("theLook", "Northwind"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    expect.set_options(timeout=15000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(15000)
        try:
            for source in ([args.only] if args.only else ["theLook", "Northwind"]):
                exercise(page, args.out, source, uuid4().hex[:6])
        except Exception:
            print(page.locator("body").inner_text()[-1900:])
            raise
        finally:
            browser.close()

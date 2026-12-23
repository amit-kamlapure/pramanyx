"""Open or create two private retail review drafts. Exercise only the visible local UI."""
import argparse
import os
import re
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright


def exercise(page, conn, name, title, metric, out):
    page.set_default_timeout(14000)
    page.goto("http://127.0.0.1:3000/?" + urlencode(dict(tab="documents", conn=conn)), timeout=60000)
    tree = page.get_by_role("complementary", name="Page tree")
    expect(tree).to_be_visible(timeout=30000)

    def btn(label):
        return page.get_by_role("button", name=label, exact=True)

    def shot(label):
        page.screenshot(path=out / f"{name}-{label}.png", animations="disabled")

    body = page.get_by_label("Page body", exact=True)
    reader = page.get_by_role("article")
    entry = tree.get_by_role("button").filter(has_text=title).filter(has_text="Draft")
    if not entry.count():
        tree.get_by_role("button", name="New page", exact=True).click()
        expect(body).to_be_visible()
        expect(body).to_have_text("")
        page.get_by_label("Title", exact=True).fill(title)
        body.click()
        page.keyboard.type("Start with ")
        btn("Cite").click()
        page.get_by_label("Find a citation").fill(metric)
        results = page.get_by_test_id("discover-finder")
        results.get_by_role("button").filter(has_text=re.compile(re.escape(metric),re.I)).first.click()
        expect(body).to_contain_text(metric)
        expect(body).not_to_contain_text("Reference")
        page.keyboard.type("and review the next steps :)")
        expect(body).to_contain_text("🙂")
        btn("Emoji").click()
        search = page.get_by_label("Search emoji",exact=True)
        search.fill("rocket")
        rocket = page.get_by_role("button", name=re.compile("^rocket$",re.I)).first
        expect(rocket).to_be_visible()
        shot("emoji")
        rocket.click()
        expect(body).to_contain_text("🚀")
        btn("Templates").click()
        btn("Prioritization matrix").click()
        btn("Append template").click()
        expect(body.get_by_role("table")).to_be_visible()
        expect(body.get_by_role("columnheader")).to_have_count(4)
        expect(body.get_by_role("rowheader")).to_have_count(3)
        first = body.get_by_role("cell",name="Do first",exact=True)
        first.get_by_text("Do first", exact=True).click(click_count=3)
        page.keyboard.type("Review returns" if name=="theLook" else "Review freight")
        btn("Cell color green").click()
        shot("table")
        btn("Continue below").click()
        description=page.get_by_label("Description",exact=True)
        description.fill("Weekly review :)")
        description.press("Tab")
        expect(description).to_have_value("Weekly review 🙂")
        btn("Save as draft").click()
        expect(reader.get_by_role("heading",level=1)).to_have_text(title,timeout=20000)
        print("Saved",name,page.url,flush=True)
        page.reload()
        expect(tree).to_be_visible(timeout=30000)
    entry.click()
    expect(reader.get_by_role("heading", level=1)).to_have_text(title)
    expect(reader.get_by_role("columnheader")).to_have_count(4)
    expect(reader.get_by_role("rowheader")).to_have_count(3)
    expect(reader.get_by_role("link",name=metric,exact=True).first).to_be_visible()
    expect(reader).to_contain_text("Weekly review 🙂")
    expect(reader).to_contain_text("Review returns" if name=="theLook" else "Review freight")
    expect(reader).not_to_contain_text("Reference")
    expect(reader).to_contain_text("🚀")
    btn("Hide page tree").click()
    shot("review")
    btn("Edit").click()
    expect(body).to_contain_text(metric)
    expect(body).not_to_contain_text("Reference")
    expect(body.get_by_role("columnheader")).to_have_count(4)
    expect(body.get_by_role("rowheader")).to_have_count(3)
    expect(body.locator("td[data-tone=green]").first).to_be_visible()
    shot("editor")
    btn("Emoji").click()
    expect(page.get_by_label("Search emoji",exact=True)).to_be_visible()
    expect(page.get_by_role("group",name="Emoji options").get_by_role("button").nth(8)).to_be_visible()
    shot("picker")
    btn("Close options").click()
    btn("Format").click()
    shot("formatting")
    btn("Cancel").click()
    print("Verified",name,page.url,flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--thelook")
    parser.add_argument("--northwind")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        for conn,name,title,metric in [
            (args.thelook,"theLook","Returns · Weekly priorities","Orders with returns"),
            (args.northwind,"Northwind","Freight · Weekly priorities","Order freight"),
        ]:
            if not conn:
                continue
            tab = browser.new_page(viewport={"width":1512,"height":1000})
            try:
                exercise(tab,conn,name,title,metric,args.out)
            except Exception:
                tab.screenshot(path=args.out / (name+"-debug.png"))
                raise
            finally:
                tab.close()

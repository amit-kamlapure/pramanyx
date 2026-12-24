"""Exercise a private local training instance from two browsers. No external sends."""
import argparse
import os
import time
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from verify_coworker_channels_ui import button, choose


def exercise(browser, out, name):
    tag = uuid4().hex[:6]
    channel = "Order desk " + tag
    writer, reader = [browser.new_page(viewport={"width": 1400, "height": 900}) for _ in range(2)]
    events = []
    reader.on("response", lambda r: events.append(r) if "/changes?" in r.url and r.request.method == "GET" else None)
    try:
        writer.goto("http://127.0.0.1:3000/coworker?view=channels")
        choose(writer, "Connection", name)
        pane = writer.get_by_test_id("coworker-channels")
        button(pane, "New channel").click()
        button(pane, "New team channel").click()
        pane.get_by_label("Channel name").fill(channel)
        button(pane, "Create channel").click()
        expect(pane.get_by_label("Team message", exact=True)).to_be_enabled()
        expect(pane.get_by_role("combobox", name="Team channel")).to_contain_text(channel)
        writer.wait_for_timeout(400)
        reader.goto(writer.url)
        view = reader.get_by_test_id("coworker-channels")
        draft = view.get_by_label("Team message", exact=True)
        expect(view.get_by_role("combobox", name="Team channel")).to_contain_text(channel)
        draft.fill("Checking the packing list")
        field = pane.get_by_label("Team message", exact=True)
        field.fill("**Order review** · " + tag)
        field.press("End")
        field.press("Shift+Enter")
        field.press_sequentially("Please check the freight total before dispatch. ")
        button(pane, "Emoji").click()
        writer.get_by_label("Search emoji").fill("truck")
        writer.get_by_role("group", name="Emoji results").get_by_role("button").first.click()
        file = b"order,review\n51,dispatch\n"
        pane.locator('input[type=file]').set_input_files({"name": "dispatch.csv", "mimeType": "text/csv", "buffer": file})
        expect(button(pane, "Remove attachment")).to_be_visible()
        start = time.monotonic()
        button(pane, "Post message").click()
        thread = view.get_by_test_id("channel-thread").filter(has_text=tag)
        expect(thread).to_contain_text("freight total", timeout=5500)
        print("Live delivery", name, round(time.monotonic() - start, 3), "seconds", flush=True)
        assert any(r.ok and r.json().get("changed") for r in events), "No relay wake-up"
        expect(draft).to_have_value("Checking the packing list")
        expect(thread.locator("strong").filter(has_text="Order review")).to_be_visible()
        with reader.expect_download() as download:
            button(thread, "Download dispatch.csv").click()
        assert download.value.path().read_bytes() == file
        draft.fill("")
        button(thread, "Add reaction").click()
        button(reader, "👍").click()
        expect(thread).to_contain_text("👍 1")
        button(thread, "Save message").click()
        button(thread, "Reply").click()
        draft.fill("Freight checked. Ready to ship.")
        button(view, "Post reply").click()
        expect(thread).to_contain_text("Ready to ship.")
        reader.reload()
        expect(thread).to_contain_text("👍 1")
        expect(thread).to_contain_text("Ready to ship.")
        expect(thread).to_have_count(1)
        expect(view.locator("iframe")).to_have_count(0)
        reader.screenshot(path=out / (name + "-team.png"))
        button(view, "Saved").click()
        expect(view).to_contain_text("1 result")
        button(view, "Clear filters").click()
        view.get_by_label("Search messages").fill("freight checked")
        expect(view).to_contain_text("1 result")
        button(view, "Clear filters").click()
        button(thread, "Pin message").first.click()
        expect(button(thread, "Unpin message")).to_be_visible()
        button(view, "Channel details").click()
        expect(view.get_by_role("complementary", name="Channel details")).to_contain_text("dispatch.csv")
        reader.screenshot(path=out / (name + "-details.png"))
        button(view, "Close details").click()
        conversations = reader.get_by_role("complementary", name="Conversations")
        expect(conversations).to_be_visible()
        draft.fill("Checking the packing list")
        navigation = reader.get_by_role("navigation", name="Coworker")
        width = navigation.bounding_box()["width"]
        button(reader, "Collapse navigation").click()
        expect(navigation).to_be_visible()
        expect(button(navigation, "Collab")).to_be_visible()
        assert navigation.bounding_box()["width"] < width
        expect(conversations).to_be_visible()
        button(reader, "Expand navigation").click()
        assert navigation.bounding_box()["width"] == width
        button(reader, "Hide conversations").click()
        expect(navigation).to_be_visible()
        expect(conversations).to_be_hidden()
        expect(draft).to_have_value("Checking the packing list")
        button(reader, "Ask Coworker").click()
        expect(button(reader, "Close Coworker")).to_be_visible()
        reader.screenshot(path=out / (name + "-split.png"))
        button(reader, "History").click()
        button(reader, "Messages").click()
        button(reader, "Close Coworker").click()
        expect(draft).to_have_value("Checking the packing list")
        draft.fill("")
        reader.reload()
        expect(button(reader, "Show conversations")).to_be_visible()
        expect(conversations).to_be_hidden()
        button(reader, "Show conversations").click()
        button(reader, "View Threads").click()
        card = reader.get_by_role("article").filter(has_text=tag)
        expect(card).to_contain_text("Ready to ship.")
        card.get_by_role("button").first.click()
        expect(thread).to_have_count(1)
        reader.set_viewport_size({"width": 390, "height": 844})
        button(reader, "Show conversations").click()
        expect(conversations).to_be_visible()
        button(reader, "Close conversations").click()
        expect(conversations).to_be_hidden()
        reader.wait_for_timeout(300)
        reader.screenshot(path=out / (name + "-mobile.png"))
        assert reader.evaluate("document.documentElement.scrollWidth <= innerWidth")
        print("Verified", name, writer.url, flush=True)
    except Exception:
        for page, who in [(writer, "writer"), (reader, "reader")]:
            page.screenshot(path=out / (name + "-" + who + "-failure.png"))
        raise
    finally:
        reader.close()
        writer.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--connection", choices=["Northwind", "theLook"])
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    expect.set_options(timeout=16000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        for name in [args.connection] if args.connection else ["theLook", "Northwind"]:
            exercise(browser, args.out, name)
        browser.close()

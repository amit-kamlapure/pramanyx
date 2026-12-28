"""Keyboard and narrow screen checks of the signed Coworker source view."""

import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_measures import SEED
from verify_reader_scope import ORIGIN, verify_signed

WITH_SAMPLE_DM = SEED.replace(
    "print(seed())",
    """
from pathlib import Path
from pramanyx.org.context import set_user_id, set_actor
from pramanyx.workspace.context import set_workspace_id
from pramanyx.db.connection import result_cache_tenancy
from pramanyx.record import collab_agents, mission_review

assert Path.cwd().name.startswith("reader-scope-")
cid = seed()
user = "finance@example.invalid"
set_actor(user)
set_user_id(user)
set_workspace_id("default")
scope = ("default", "default", "user:"+user, result_cache_tenancy() or "")
team = mission_review.TeamChannels(cid, scope, lambda value: value == cid)
room = collab_agents.AgentChat(team, collab_agents.directory(cid)[0])
room._write("collab_started", "dm", {}, room.subject)
question = "Revenue by country?"
def sample(key, warnings):
    root = room._write("mission_post", key, dict(sender=room.who, channel="General", question=question,
       text=question, addressed=room.agent["id"], ask_connection=cid, slack_root=True), room.subject)
    room._write("mission_post", key + "-answer", dict(
        text="France led.", sender="agent:Coworker", channel="General", agent=room.agent["id"],
        answer_to=root, reply_to=root, warnings=warnings,
        grid=dict(columns=["country","revenue"], rows=[["France",12],["UK",4]]),
        origin=dict(source="Slack", at="2026-04-30T10:00:00Z", question=question, connection=cid,
            schema="main", figures=[], chart=dict(chart_type="bar"))), room.subject)
    return root
current = sample("sample", ["Incomplete result. Some requested data could not be included."])
legacy = sample("legacy", [])
print(cid,room.subject,current,legacy)
""",
)


def check(page, seed, reader, expected, out):
    cid, room, current, legacy = seed.split()
    mobile = out.name == "restart"
    if mobile:
        page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{ORIGIN}/coworker?workspace_id=default&conn={cid}", timeout=48000)
    box = page.get_by_placeholder("Ask a question", exact=False).first
    box.fill("What is Net Revenue?", timeout=24000)
    box.press("Enter")
    expect(page.get_by_text("160 USD", exact=False).last).to_be_visible(timeout=22000)
    source = page.get_by_test_id("answer-foot-source").last
    expect(source).to_be_visible()
    # Start at the real post-submit position. Locator.press would move focus
    # to the answer first and hide the cost of reaching it by keyboard.
    expect(page.get_by_label("Your question", exact=True)).to_be_focused()
    shortcut = page.get_by_role("button", name="Show source for latest answer")
    page.screenshot(path=out / "answered.png")
    page.keyboard.press("Tab")
    expect(shortcut).to_be_focused()
    expect(shortcut).to_be_in_viewport(ratio=1)
    page.screenshot(path=out / "shortcut.png")
    page.keyboard.press("Enter")
    drawer = page.get_by_test_id("result-source")
    expect(drawer).to_be_visible()
    panel = drawer.get_by_role("region", name="Answer source")
    expect(panel).to_be_focused()
    terms = panel.get_by_test_id("metric-source")
    expect(terms).to_contain_text("Source · orders")
    expect(terms).to_contain_text("Metric filters · status <> 'Cancelled'")
    expect(terms).to_be_in_viewport(ratio=1)
    assert terms.evaluate(
        "node => node.clientWidth >= node.scrollWidth && node.clientHeight >= node.scrollHeight"
    )
    page.screenshot(path=out / "source.png")
    print("Tab and Enter from the composer", terms.inner_text(), flush=True)
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()
    expect(shortcut).to_be_focused()
    if mobile:
        source.click()
        expect(terms).to_be_in_viewport(ratio=1)
        panel.get_by_role("button", name="Close", exact=True).click()
        expect(drawer).to_be_hidden()

    review(page, cid, room, current, "Incomplete result", out / "review.png")
    review(page, cid, room, legacy, "Coverage unknown", out / "legacy.png")


def review(page, cid, room, root, warning, screenshot):
    # No confirmation or delivery. Review only the isolated synthetic snapshot.
    page.goto(
        f"{ORIGIN}/coworker?view=channels&workspace_id=default&conn={cid}"
        f"&missionChannel={room}&missionMessage={room}.{root}&thread=1"
    )
    page.get_by_role("button", name="Discuss with team").click(timeout=18000)
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("combobox", name="Share to channel").click()
    page.get_by_role("option", name="#General").click()
    dialog.get_by_role("radio", name="Note and reviewed figures").check()
    dialog.get_by_label("Team note").fill("Which regions need another check?")
    dialog.get_by_role("button", name="Review post").click()
    limits = dialog.get_by_role("note", name="Result limitations")
    expect(limits).to_be_focused()
    expect(limits).to_contain_text(warning)
    expect(limits).to_be_in_viewport(ratio=1)
    expect(dialog.get_by_role("cell", name="France")).to_be_visible()
    assert limits.evaluate("node => !!(node.compareDocumentPosition(node.parentElement.querySelector('table')) & Node.DOCUMENT_POSITION_FOLLOWING)")
    page.screenshot(path=screenshot)
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()
    print(warning, "visible before figures. Cancelled.", flush=True)


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        "tests/fixtures/measure_scope.py",
        WITH_SAMPLE_DM,
        {"Finance": None},
        check,
    )

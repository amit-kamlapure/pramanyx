"""Signed, disposable Chrome test for private clarification and withheld replies."""

import os
import re
import sys
from pathlib import Path

from verify_roadmap_35 import CHOICE, MIXED, PROMPT, SUBJECT, april, contaminated, parts

if __name__ == "fixture_app":
    if not Path.cwd().name.startswith("reader-scope-"):
        raise RuntimeError("Disposable reader fixture required")
    os.environ.update(
        PRAMANYX_BACKEND="faux",
        PRAMANYX_LLM_MAX_RETRIES="0",
        PRAMANYX_FALLBACK_BACKENDS="none",
        PRAMANYX_LLM_MODEL_FETCH="0",
        PRAMANYX_EMBED_BACKEND="disabled",
        PRAMANYX_DISABLE_SCHEDULERS="1",
    )
    from pramanyx.api import app as product
    from pramanyx.llm import faux

    refusal = (
        "I can’t verify the requested total. The provisional figures are below.\n\n"
        "| Region | Amount |\n|---|---|\n| East | 781249 |\n| West | 682347 |"
    )

    async def app(scope, receive, send):
        # Only the Indigo request scripts an untrusted model response. Background
        # suggestions must never consume a response intended for the DM.
        if (
            scope.get("method") == "POST"
            and scope["path"].startswith("/record/collab/")
            and scope["path"].endswith("/ask")
        ):
            from pramanyx.db.registry import list_connections

            if any(
                c["name"] == "Indigo" and c["id"] == scope["path"].split("/")[-2]
                for c in list_connections()
            ):
                faux.set_responses(
                    [{"sql": "", "headline": "No verified answer."}, refusal, refusal]
                )
        await product(scope, receive, send)
else:
    from playwright.sync_api import expect
    from verify_clarification_ui import SEED_CONNECTIONS
    from verify_reader_scope import ORIGIN, PORT, verify_signed

    SEED = (
        SEED_CONNECTIONS
        + """
seed("Indigo",40)
assign_role("default","admin@example.invalid","owner")
ids={c["name"]:c["id"] for c in list_connections()}
print(ids["Cobalt"],ids["Indigo"])
"""
    )


def read(page, path):
    response = page.request.get(
        f"http://localhost:{PORT}" + path, headers={"X-Pramanyx-Workspace": "default"}
    )
    assert response.ok, (path, response.status)
    data = response.json()
    assert not contaminated(data)
    return data


def post(page, cid, message, reply=False):
    field = page.get_by_label("Private message", exact=True)
    field.fill(message)
    with page.expect_response(
        lambda r: r.request.method == "POST" and f"/record/collab/{cid}/ask" in r.url,
        timeout=30000,
    ) as response:
        page.get_by_role(
            "button", name="Post reply" if reply else "Post message", exact=True
        ).click()
    assert response.value.ok and response.value.json()["saved"], response.value.status


def check(page, ids, reader, expected, out):
    failures = []

    def observe(response):
        if response.status >= 500:
            failures.append((response.status, response.url.split("?")[0]))

    page.on("response", observe)
    cobalt, indigo = ids.split()
    body = page.locator("body")
    for cid, message in ((indigo, MIXED), (cobalt, SUBJECT)):
        base = f"{ORIGIN}/coworker?workspace_id=default&conn={cid}"
        path = f"/record/private-channels/{cid}"
        page.goto(base + "&view=channels", timeout=48000)
        page.get_by_role("complementary", name="Conversations").get_by_text(
            "Coworker", exact=True
        ).first.click(timeout=25000)
        expect(page.get_by_label("Private message", exact=True)).to_be_enabled()
        if out.name == "initial":
            post(page, cid, message)
        channel = next(
            c
            for c in read(page, path + "?agents=true&with_activity=true")["channels"]
            if c.get("agent", {}).get("id") == "coworker"
        )
        room = path + "/" + channel["id"]
        posts = read(page, room)["posts"]
        question = next(p for p in posts if p["text"] == message)
        answer = next(p for p in posts if p.get("answer_to") == question["id"])
        assert not answer.get("failed"), answer["text"]
        if cid == indigo:
            assert (
                answer.get("unverified")
                and not answer.get("grid")
                and not answer.get("details")
            ), answer["text"]
            assert answer["text"] == channel["preview"]
        else:
            assert answer["text"] == PROMPT
        expect(page.get_by_test_id("mission-thread")).to_contain_text(
            answer["text"], timeout=20000
        )
        assert not contaminated(body.inner_text())
        page.screenshot(path=out / ("refusal.png" if cid == indigo else "pending.png"))
        print(out.name, message, answer["text"], flush=True)
        if out.name == "initial":
            continue
        if cid == indigo:
            page.goto(base, timeout=48000)
            with page.expect_response(
                lambda r: (
                    "/chat-sessions/" in r.url
                    and "/messages" in r.url
                    and r.request.method == "GET"
                )
            ) as restored:
                page.get_by_title(re.compile("Show the order amounts")).first.click()
            messages = restored.value.json()
            assert not contaminated(messages)
            result = parts(messages, "envelope")[-1]["envelope"]
            assert not result.get("chart") and not result.get("grid")
            expect(body).to_contain_text(answer["text"])
            assert not contaminated(body.inner_text())
            page.screenshot(path=out / "library.png")
        else:
            page.get_by_role(
                "button", name=re.compile("Reply in thread|View thread")
            ).first.click()
            post(page, cid, CHOICE, reply=True)
            posts = read(page, room)["posts"]
            followup = next(p for p in posts if p["text"] == CHOICE)
            answer = next(p for p in posts if p.get("answer_to") == followup["id"])
            assert answer["reply_to"] == question["id"] and april(
                answer["grid"]["rows"]
            )
            expect(body).to_contain_text(answer["text"])
            assert "195763" not in body.inner_text()
            page.screenshot(path=out / "answer.png")
            print("Reopened thread", answer["grid"]["rows"], flush=True)

    page.remove_listener("response", observe)
    assert not failures, failures


def withdraw(page, reader, out, admin):
    path = "/workspaces/default/readers"
    readers = admin.get(path).raise_for_status().json()["readers"]
    (grant,) = [
        r["id"] for r in readers if r["principal"] == "user:analyst@example.invalid"
    ]
    admin.delete(path + "/" + grant).raise_for_status()
    with page.expect_response(lambda r: "/profiles/me?" in r.url) as refresh:
        page.evaluate("window.dispatchEvent(new Event('focus'))")
    assert refresh.value.status == 403
    expect(
        page.get_by_text("You no longer have access to this workspace.")
    ).to_be_visible()
    for text in (SUBJECT, CHOICE, PROMPT, MIXED):
        expect(page.locator("body")).not_to_contain_text(text)
    page.screenshot(path=out / "withdrawn.png")
    print("Workspace access withdrawn after restart", flush=True)


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        "scripts/verify_roadmap_35.py",
        SEED,
        {"Analyst": None},
        check,
        fixture_app=__file__,
        after_restart=withdraw,
    )

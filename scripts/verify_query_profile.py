"""Private signed Chrome rehearsal. Use the isolated checkout and web in verify_reader_scope."""

from pathlib import Path
import re
import sys

from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

SQL = (
    "SELECT region, COUNT(DISTINCT buyer) AS unique_buyers FROM orders "
    "GROUP BY region ORDER BY region"
)
DRAFT = SQL + " -- review tomorrow"
SEED = """
import duckdb
from pathlib import Path
from pramanyx.org.context import set_org_id
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace
from pramanyx.db.registry import add_connection
from pramanyx.savedquery.store import create_saved_query
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
user = "finance@example.invalid"
assign_role("default", user, "analyst")
path = Path("sales.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("CREATE TABLE orders AS SELECT i % 5 AS region, i AS buyer FROM range(2000000) t(i)")
cid = add_connection("Profile lab", "duckdb", str(path))
create_saved_query(cid, "Regional buyers", SAVED_SQL, owner=user, schema_name="main")
print(cid)
""".replace("SAVED_SQL", repr(SQL))


def button(parent, name):
    return parent.get_by_role("button", name=name, exact=True)


def main(out):
    reads = []
    captured = {}

    def check(page, cid, role, _, folder):
        editor = (
            page.get_by_test_id("sql-editor-column")
            .locator(".cm-content:visible")
            .first
        )
        if folder.name == "initial":
            page.on(
                "request",
                lambda req: (
                    reads.append(req.method)
                    if req.url.endswith("/query/run") and req.method == "POST"
                    else None
                ),
            )
            page.goto(f"{ORIGIN}/?tab=saved-queries&conn={cid}")
            expect(page.get_by_text("Regional buyers", exact=True)).to_be_visible(
                timeout=18000
            )
            button(page, "Open draft").click()
            expect(editor).to_have_text(SQL, timeout=18000)
            editor.click()
            with page.expect_response(
                lambda r: r.url.endswith("/query/run") and r.request.method == "POST"
            ) as run:
                page.keyboard.press("ControlOrMeta+Enter")
            result = run.value.json()
            assert (
                result["run_id"]
                and not result.get("cached")
                and not result.get("error")
            )
            assert [[int(x) for x in row] for row in result["rows"]] == [
                [i, 400000] for i in range(5)
            ]
            captured["run_id"] = result["run_id"]
            print("One saved statement executed", result["run_id"], flush=True)
            button(page, "View query profile").first.click()
            dialog = page.get_by_role("dialog", name="Query profile")
            expect(dialog).to_contain_text(
                re.compile(r"DuckDB [\d.]+ reported physical operators"), timeout=17000
            )
            button(dialog, "Back to results").click()
            editor.click()
            page.keyboard.press("ControlOrMeta+End")
            page.keyboard.insert_text(" -- review tomorrow")
            page.keyboard.press("Escape")
            expect(editor).to_have_text(DRAFT)
        else:
            page.reload()
            expect(editor).to_have_text(DRAFT, timeout=18000)
        button(page, "Open full history").first.click()
        history = page.get_by_role("region", name="Query History")
        expect(history).to_be_visible(timeout=15000)
        button(history, "Duration").click()
        row = history.get_by_role("row").filter(has_text="unique_buyers").first
        expect(row).to_be_visible(timeout=15000)
        with page.expect_response(
            lambda r: "run_id=" + captured["run_id"] in r.url
        ) as detail:
            row.get_by_role("button").click()
        (run,) = detail.value.json()["items"]
        profile = run["profile"]
        assert run["id"] == captured["run_id"] and profile["engine"].startswith(
            "DuckDB "
        )
        assert profile["latency"] > 0 and not profile.get("native_id")
        assert any(
            n["name"] == "HASH_GROUP_BY" and n["rows"] == 5 for n in profile["nodes"]
        )
        assert any(
            n["name"] == "SEQ_SCAN" and n["rows"] == 2000000 for n in profile["nodes"]
        )
        assert "no-store" in detail.value.headers["cache-control"]
        if "profile" in captured:
            assert profile == captured["profile"]
        captured["profile"] = profile
        print(
            "Retained",
            len(profile["nodes"]),
            "operators, engine ms",
            profile["latency"],
            flush=True,
        )
        expect(history).to_contain_text("Measured by Pramanyx")
        button(history, "View query profile").click()
        button(history, "Top operators").click()
        expect(history.get_by_label("Rank operators by")).to_be_visible()
        page.screenshot(path=folder / "operators.png")
        button(history, "Back to SQL Editor").click()
        expect(editor).to_have_text(DRAFT, timeout=17000)
        page.screenshot(path=folder / "draft.png")
        assert len(reads) == 1, reads
        print("Returned to unsaved draft. No second execution.", flush=True)

    verify_signed(
        out, "scripts/verify_query_profile.py", SEED, {"Finance": None}, check
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))

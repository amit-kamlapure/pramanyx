"""Signed Chrome, synthetic sales. Run against the isolated web build from verify_reader_scope."""

import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

SQL = "SELECT category, SUM(amount) AS revenue FROM orders WHERE region = :region GROUP BY category ORDER BY revenue DESC"
MULTI_SQL = "SELECT region, SUM(amount) AS revenue FROM orders WHERE region IN :regions GROUP BY region ORDER BY region"
TITLE = "Revenue by category"
MULTI_TITLE = "Regional sales"
START = '"001", "North, East"'
MULTI_ROWS = {"001": 100, "1": 9901, "North, East": 13, "West": 7}
SEED = (
    """
from pathlib import Path
import duckdb
from pramanyx.org.context import set_org_id
from pramanyx.rbac import groups
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace
from pramanyx.savedquery.store import create_saved_query
register_agent_plugins()
set_org_id('default')
ensure_default_workspace()
path = Path("sales.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("""
    + repr("""CREATE TABLE orders AS SELECT * FROM (VALUES
       ('North','Footwear',850),('North','Footwear',425),('North','Denim',940),
       ('North','Accessories',630),('North','Activewear',390),('North','Outerwear',1120),
       ('South','Denim',9901), ('001','A',100), ('1','B',9901),
       ('North, East','C',13), ('West','D',7)) s(region,category,amount)""")
    + """)
cid = add_connection("Sales demo", "duckdb", str(path))
groups.upsert_group("default","sales","Sales")
owner = "owner@example.invalid"
assign_role("default", "admin@example.invalid", "owner")
for user, role in [(owner,"owner"), ("reader@example.invalid","viewer")]:
    assign_role("default",user,role)
    groups.add_member("default","sales","user:" + user)
create_saved_query(cid, "Revenue by category", SAVED_SQL, owner=owner, schema_name="main",
                   param_defs={"region":{"widget":"text","label":"Region"}})
options = create_saved_query(cid, "Region picker", "SELECT DISTINCT region FROM orders ORDER BY region",
                             owner=owner, schema_name="main")
create_saved_query(cid, "Regional sales", MULTI_SQL, owner=owner, schema_name="main",
                   param_defs={"regions":{"widget":"multiselect","label":"Regions","optionsQueryId":options.id}})
print(cid)
""".replace("SAVED_SQL", repr(SQL)).replace("MULTI_SQL", repr(MULTI_SQL))
)


def verify_regions(rows, selection):
    assert len(rows) == len(selection)
    assert {code: int(n) for code, n in rows} == {
        code: MULTI_ROWS[code] for code in selection
    }, rows


def create(page, cid, multi):
    page.goto(f"{ORIGIN}/?tab=saved-queries&conn={cid}")
    page.locator("section").filter(
        has=page.get_by_text(MULTI_TITLE if multi else TITLE, exact=True)
    ).get_by_role("button", name="Open draft", exact=True).click(timeout=30000)
    editor = (
        page.get_by_test_id("sql-editor-column").locator(".cm-content:visible").first
    )
    expect(editor).to_have_text(MULTI_SQL if multi else SQL, timeout=18000)
    if multi:
        page.get_by_role("button", name="— pick —", exact=True).click()
        for label in ("001", "North, East"):
            page.get_by_role("button", name=label, exact=True).click()
        # The first click outside closes the multiselect popover.
        area = editor.bounding_box()
        page.mouse.click(area["x"] + 4, area["y"] + 4)
    else:
        page.get_by_label("region", exact=True).fill("North")
    editor.click()
    with page.expect_response(
        lambda r: r.url.endswith("/query/run") and r.request.method == "POST"
    ) as run:
        page.keyboard.press("ControlOrMeta+Enter")
    result = run.value.json()
    if multi:
        verify_regions(result["rows"], ["001", "North, East"])
    else:
        assert [int(x[1]) for x in result["rows"]] == [1275, 1120, 940, 630, 390], (
            result
        )
    page.get_by_test_id("results-view-chart").click()
    if not multi:
        page.get_by_label("region", exact=True).fill("South")
    with page.expect_response(
        lambda r: "/dashboards/queries/start?" in r.url and r.request.method == "POST"
    ) as kept:
        page.get_by_role("button", name="Create dashboard").click()
    d = kept.value.json()
    assert (
        kept.value.ok
        and d["kept"] and d["version"] == 1
        and d["card"]["query_ref"]
        and d["preview"]["reads"] == ["regions" if multi else "region"]
    ), d
    if multi:
        verify_regions(d["preview"]["rows"], ["001", "North, East"])
    else:
        assert [int(x[1]) for x in d["preview"]["rows"]] == [1275, 1120, 940, 630, 390]
    link = page.get_by_role("link", name="Open private dashboard")
    href = link.get_attribute("href")
    dashboard_id = d["cockpit_id"]
    assert parse_qs(urlsplit(href).query)["dashboard"] == [dashboard_id]
    return dashboard_id, d["card"]["query_ref"]


def main(out, multi=False):
    state = {}

    def check(page, cid, role, _, folder):
        if role == "Owner" and folder.name == "initial":
            state["id"], state["ref"] = create(page, cid, multi)
        shared = role == "Reader"
        key = state["id"]
        address = ("shared:owner@example.invalid/" if shared else "") + key

        def is_run(r):
            return (
                "/cards/" in r.url
                and urlsplit(r.url).path.endswith(("/published", "/run"))
                and r.request.method == "POST"
            )

        with (
            page.expect_response(is_run) as run,
            page.expect_response(
                lambda r: (
                    urlsplit(r.url).path.endswith("/" + key)
                    and r.request.method == "GET"
                )
            ) as response,
        ):
            page.goto(
                f"{ORIGIN}/?tab=intelligence&layer=dashboards&dashboard={address}&conn={cid}"
            )
        data = response.value.json()
        dashboard = data["cockpit"]
        name = "regions" if multi else "region"
        assert dashboard["spec"]["values"][name]["value"] == (
            ["001", "North, East"] if multi else "North"
        )
        card = next(
            c for c in data["cards"] if c["title"] == (MULTI_TITLE if multi else TITLE)
        )
        assert card["query_ref"] == (None if shared else state["ref"])
        assert "{{" + name + "}}" in card["sql"] and "North" not in card["sql"]
        print(
            role,
            folder.name,
            dashboard["version"],
            card["render"]["shown"]["as"],
            flush=True,
        )
        expect(page.get_by_test_id("dashboard-reader-bar")).to_be_visible()

        def check_total(response, expected):
            body = response.json()
            assert not body.get("error") and body["shown"]["as"] == "bar", body
            assert sum(int(row[1]) for row in body["rows"]) == expected, body["rows"]
            if multi:
                verify_regions(
                    body["rows"],
                    {
                        113: ["001", "North, East"],
                        120: ["001", "North, East", "West"],
                        9908: ["1", "West"],
                    }[expected],
                )
            print(role, folder.name, "bar total", expected, flush=True)

        check_total(run.value, 113 if multi else 4355)
        field = page.get_by_test_id("dashboard-reader-bar").locator("input")
        expect(field).to_have_value(START if multi else "North")
        expect(
            page.get_by_text("North, East" if multi else "Footwear", exact=True).first
        ).to_be_visible()
        if multi:
            field.focus()
            field.press("Tab")
            expect(field).to_have_value(START)
            expect(
                page.get_by_test_id("dashboard-reader-bar").get_by_role(
                    "button", name="Reset", exact=True
                )
            ).to_have_count(0)
        page.screenshot(path=folder / (role + ".png"))
        if shared:
            expect(page.get_by_role("button",name="Certify or deprecate",exact=True)).to_have_count(0)
            with page.expect_response(is_run) as changed:
                field.fill(START + ", West" if multi else "South")
                field.press("Tab")
            check_total(changed.value, 120 if multi else 9901)
            with page.expect_response(is_run) as refreshed:
                page.reload()
            check_total(refreshed.value, 120 if multi else 9901)
            expect(field).to_have_value(START + ", West" if multi else "South")
            if multi:
                assert field.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                page.screenshot(path=folder / "reloaded.png")
                page.set_viewport_size({"width": 390, "height": 844})
                expect(field).to_be_visible()
                page.screenshot(path=folder / "phone.png")
                bounds = field.bounding_box()
                assert 0 <= bounds["x"] and bounds["x"] + bounds["width"] <= 390, bounds
                page.set_viewport_size({"width": 1460, "height": 970})
                with page.expect_response(is_run) as codes:
                    field.fill('"1", West')
                    field.press("Tab")
                check_total(codes.value, 9908)
            with page.expect_response(is_run) as reset:
                page.get_by_role("button", name="Reset", exact=True).first.click()
            check_total(reset.value, 113 if multi else 4355)
            expect(field).to_have_value(START if multi else "North")
            assert dashboard["version"] == (2 if folder.name == "initial" else 3)
        if not shared:
            page.get_by_test_id("dashboard-publish-view").locator(
                "visible=true"
            ).first.click()
            page.get_by_label("Publish to Sales", exact=True).check()
            if folder.name == "restart":
                # Keep the same reader group, add the isolated owner's own role.
                page.get_by_label("Publish to Owner", exact=True).check()
            with page.expect_response(
                lambda r: (
                    urlsplit(r.url).path.endswith("/publish")
                    and r.request.method == "POST"
                )
            ) as pub:
                page.get_by_test_id("dashboard-publish-go").click()
            assert pub.value.ok, pub.value.text()

    def withdraw(page, role, folder, admin):
        if role != "Reader":
            return
        page.bring_to_front()
        label = "North, East" if multi else "Footwear"
        expect(page.get_by_text(label, exact=True).first).to_be_visible()
        assert (
            admin.delete(
                "/groups/sales/members",
                params={"principal": "user:reader@example.invalid"},
            )
            .raise_for_status()
            .json()["removed"]
        )
        expect(page.get_by_text(label, exact=True)).to_have_count(0, timeout=28000)
        expect(page.get_by_test_id("dashboard-reader-bar")).to_have_count(0)
        page.screenshot(path=folder / "withdrawn.png")
        page.reload()
        expect(page.get_by_text("This app is no longer published to you.",exact=False).first).to_be_visible(timeout=20000)
        expect(page.get_by_text(label, exact=True)).to_have_count(0)
        print("Reader lost the published chart after audience withdrawal", flush=True)

    verify_signed(
        out,
        __file__,
        SEED,
        {"Owner": None, "Reader": None},
        check,
        after_restart=withdraw,
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), "--multiselect" in sys.argv[2:])

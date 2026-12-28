"""Exercise six published SQL displays in signed Chrome on the disposable reader lab."""

from pathlib import Path
import sys

from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

FIXTURE = "web/lib/dashboards/premise.fixture.json"
KINDS = ["table", "figure", "bar", "line", "area", "scatter"]
SEED = r"""
import json, duckdb
from pathlib import Path
# Only verify_signed's temporary copy receives this fixture policy.
assert Path.cwd().name.startswith("reader-scope-")
with Path("pramanyx/rbac/row_policy.py").open("a") as stream:
    stream.write("\nROW_POLICIES['viewer'] = {'orders': \"region = 'North'\"}\n")
from pramanyx.org.context import set_org_id
from pramanyx.rbac import groups
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.dashboards import cards, versions
from pramanyx.dashboards.home import Home
from pramanyx.cards.models import StoredCard
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
path = Path("sales.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("create table orders as select * from (values ('North',113), ('South',998)) t(region,amount)")
cid = add_connection("Private reports", "duckdb", str(path))
groups.upsert_group("default","sales","Sales")
owner = "owner@example.invalid"
for user, role in [(owner,"owner"), ("admin@example.invalid","owner"),
                   ("reader@example.invalid","viewer"), ("analyst@example.invalid","analyst")]:
    assign_role("default",user,role)
    groups.add_member("default","sales","user:" + user)
home = Home(cid, owner, "reports")
spec = json.loads(Path("premise.fixture.json").read_text())
elements = spec["elements"]
root = spec["root"]
elements[root]["props"]["title"] = "Regional orders"
elements["tabs"]["children"] = ["tab-overview"]
for name in list(elements):
    if name not in (root, "tabs", "tab-overview", "sec-headline"):
        del elements[name]
elements["sec-headline"]["children"] = []
for index, kind in enumerate(KINDS):
    setup = {"as": kind, "x": "amount" if kind == "scatter" else "region",
             "series": [{"column": "amount", "agg": "sum"}]}
    sql = ("SELECT sum(amount) AS amount FROM orders" if kind == "figure" else
           "SELECT region, amount FROM orders ORDER BY region")
    card = cards.place(home, StoredCard(id=f"acd9000{index}", kind="chart", title=kind.title(),
                                      sql=sql, render={"shown": setup}))
    elements[kind] = {"type": "Card", "props": {"card": card.id}, "children": []}
    elements["sec-headline"]["children"].append(kind)
actor = "user:" + owner
saved = versions.keep(home, spec, approved_by=actor, source="fixture", written_by_model=False)
assert saved.kept, saved.sentences
assert versions.publish(home,[{"kind":"group","id":"sales","name":"Sales"}],approved_by=actor).kept
elements[root]["props"]["title"] = "Draft only"
assert versions.keep(home, spec, approved_by=actor, source="fixture", written_by_model=False).version == 3
print(cid)
""".replace("KINDS", repr(KINDS))


def check(page, cid, role, total, out):
    responses = []

    def remember(response):
        if (
            "/cards/acd9000" in response.url
            and "/published?" in response.url
            and response.request.method == "POST"
        ):
            responses.append(response)

    page.on("response", remember)
    page.goto(
        f"{ORIGIN}/?tab=intelligence&layer=dashboards&dashboard=shared:owner@example.invalid/reports&conn={cid}"
    )
    shared = page.get_by_test_id("dashboard-shared")
    who = role.lower() + "@example.invalid"
    expect(shared).to_contain_text(f"Reading as {who}", timeout=18000)
    expect(shared.get_by_text(f"Live data · {who} · v2", exact=True)).to_have_count(
        6, timeout=18000
    )
    expect(shared).to_contain_text("113")
    expect(shared).to_contain_text("1,111" if role == "Analyst" else "Figure")
    expect(shared).not_to_contain_text("Draft only")
    if role == "Reader":
        expect(shared).not_to_contain_text("South")
        expect(shared).not_to_contain_text("998")
    else:
        expect(shared).to_contain_text("South")
    page.remove_listener("response", remember)
    seen = set()
    for response in responses:
        assert response.ok and "no-store" in response.headers["cache-control"]
        data = response.json()
        kind = KINDS[int(response.url.split("/published?")[0][-1])]
        assert not data.get("error") and data["shown"]["as"] == kind
        assert sum(int(row[-1]) for row in data["rows"]) == total
        if role == "Reader":
            assert "998" not in str(data["rows"]) and "South" not in str(data["rows"])
        seen.add(kind)
    assert seen == set(KINDS), seen
    print(role, total, sorted(seen), flush=True)
    page.screenshot(path=out / (role + ".png"))


def withdraw(page, role, out, admin):
    if role != "Reader":
        return
    assert (
        admin.delete(
            "/groups/sales/members", params={"principal": "user:reader@example.invalid"}
        )
        .raise_for_status()
        .json()["removed"]
    )
    page.bring_to_front()
    expect(page.locator("body")).not_to_contain_text("113", timeout=28000)
    expect(page.locator("body")).not_to_contain_text("North")
    page.screenshot(path=out / "withdrawn.png")
    print("Open publication cleared after removal from Sales", flush=True)


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        FIXTURE,
        SEED,
        {"Analyst": 1111, "Reader": 113},
        check,
        after_restart=withdraw,
    )

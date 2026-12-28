"""Publish a definition in a disposable workspace. Two readers calculate different totals."""
import re
import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_measures import SEED
from verify_reader_scope import ORIGIN, verify_signed

SETUP = SEED.replace("print(seed())", """
from pramanyx.custom_agents.store import create_agent
from pramanyx.ontology.store import load_ontology, save_ontology
from pramanyx.ontology.models import RowPolicy
from pramanyx.rbac import groups
assign_role("default","reviewer@example.invalid","analyst")
assign_role("default","admin@example.invalid","owner")
cid = seed()
graph = load_ontology(cid, "main", "orders")
policies = []
for member, region in [("finance", "West"), ("reviewer", "East")]:
    groups.upsert_group("default", region.lower(), region)
    groups.add_member("default", region.lower(), "user:"+member+"@example.invalid")
    policies.append(RowPolicy(group=region.lower(), conditions=[{"path":"region","op":"=","value":region}]))
graph.entities["Order"].row_policies = policies
save_ontology(cid, "main", "orders", graph)
agent = create_agent("Retail review", connection_id=cid, schema_scope="main",
                     instructions="Review approved revenue measures.", owner="default")
print(cid+"|"+agent.id)
""")


def check(page, keys, role, expected, out):
    cid, agent = keys.split("|")
    page.goto(f"{ORIGIN}/?tab=agentic-ops&layer=agents&agent={agent}&kind=custom&conn={cid}", timeout=48000)
    page.get_by_role("tab", name="Runs", exact=True).click(timeout=25000)
    group = page.get_by_role("region", name="Metric instances")
    expect(group).to_be_visible()

    def button(title):
        return group.get_by_role("button", name=title, exact=True)

    if role == "Finance" and out.name == "initial":
        page.get_by_label("Instance name").fill("Private December review")
        button("Pin new instance").click()
        group.get_by_label("Session task").click()
        page.get_by_role("option", name=re.compile("Gross Revenue", re.I)).click()
        button("Run session").click()
        button("Publish result").click()
    publication = group.get_by_role("region", name="Gross Revenue", exact=True)
    expect(publication).to_contain_text("Published by finance@example.invalid", timeout=15000)
    if role == "Reviewer":
        expect(group).not_to_contain_text("Private December review")
        expect(button("Publish result")).to_have_count(0)
        expect(button("Operator transcript")).to_have_count(0)
    else:
        expect(button("Publish result")).to_be_visible()
    with page.expect_response(lambda r: "/publications/" in r.url and "/calculate?" in r.url) as response:
        publication.get_by_role("button", name="Calculate for me").click()
    assert response.value.ok, response.value.status
    reading = response.value.json()
    assert set(reading) == {"value", "unit", "calculated_at"} and reading["value"] == expected
    expect(publication).to_contain_text("Calculated for you")
    expect(publication).to_contain_text(str(expected))
    group.screenshot(path=out / (role + ".png"))
    print(role, publication.inner_text(), flush=True)


def revoke(page, region, out, admin):
    if region != "Reviewer":
        return
    # Only the temporary fixture's group changes. The browser keeps its existing session.
    who = "user:reviewer@example.invalid"
    assert admin.delete("/groups/east/members", params={"principal": who}).raise_for_status().json()["removed"]
    publication = page.get_by_role("region", name="Gross Revenue", exact=True)
    with page.expect_response(lambda r: "/publications/" in r.url and "/calculate?" in r.url) as response:
        publication.get_by_role("button", name="Recalculate").click()
    assert response.value.status in {403, 404, 409, 422}, response.value.status
    expect(publication.get_by_role("alert")).to_be_visible()
    expect(publication).not_to_contain_text("Calculated for you")
    assert "value" not in response.value.json()
    print("Membership removed", response.value.status, publication.inner_text(), flush=True)
    publication.screenshot(path=out / "withdrawn.png")
    path = "/workspaces/default/readers"
    readers = admin.get(path).raise_for_status().json()["readers"]
    grant, = [row["id"] for row in readers if row["principal"] == who]
    admin.delete(path + "/" + grant).raise_for_status()
    with page.expect_response(lambda r: "/profiles/me?" in r.url) as refresh:
        page.evaluate("window.dispatchEvent(new Event('focus'))")
    assert refresh.value.status == 403
    expect(page.get_by_text("You no longer have access to this workspace.")).to_be_visible()
    expect(publication).to_have_count(0)
    page.screenshot(path=out / "open-tab-revoked.png")
    print("Open tab removed the publication on profile refresh", flush=True)
    notice = page.get_by_text("Ask an organization administrator to give you access to a workspace.")
    for route, name in [("/", "platform"), ("/coworker", "coworker")]:
        if name == "coworker":
            page.set_viewport_size({"width": 390, "height": 844})
        page.goto(ORIGIN + route)
        expect(notice).to_be_visible()
        expect(page.get_by_text("Gross Revenue", exact=True)).to_have_count(0)
        page.screenshot(path=out / (name + "-no-access.png"))
        print(name, "refused without a workspace", flush=True)
    page.set_viewport_size({"width": 1460, "height": 970})
    admin.post(path, json={"principal": who}).raise_for_status()
    page.get_by_role("button", name="Retry", exact=True).click()
    expect(page.get_by_text("How can I help you?", exact=True)).to_be_visible(timeout=20000)
    print("Coworker reopened after explicit workspace grant", flush=True)


if __name__ == "__main__":
    verify_signed(Path(sys.argv[1]), "tests/fixtures/measure_scope.py", SETUP,
                  {"Finance": 160, "Reviewer": 70}, check, after_restart=revoke)

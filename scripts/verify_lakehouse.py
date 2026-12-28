"""Read-only signed-in Chrome checks on the disposable loopback Trino fixture.

Use the same private checkout and web build as verify_reader_scope.py.
The table owner prepares the data separately. No source mutation here.
"""

import argparse
import json
from pathlib import Path

from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

SEED = """
from pramanyx.org.context import set_org_id
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace
from pramanyx.db.registry import add_connection
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
assign_role("default","finance@example.invalid","analyst")
print(",".join(add_connection(fmt + " private", "trino", "trino://127.0.0.1:PORT_NUMBER",
  {"catalog":fmt,"schema_name":"retail","user":"px_reader"}) for fmt in ("delta","iceberg")))
"""
SQL = "SELECT SUM(amount) AS total FROM retail.orders"


def check(page, connections, role, expected, folder):
    records = []
    for fmt, cid in zip(("delta", "iceberg"), connections.split(","), strict=True):
        check_one(page, fmt, cid, expected, folder, records)
    (folder / "results.json").write_text(json.dumps(records, indent=2))


def check_one(page, fmt, cid, expected, folder, records):
    delta = fmt == "delta"
    label = "Version" if delta else "Snapshot ID"
    page.goto(f"{ORIGIN}/pipelines?view=sql&workspace_id=default&conn={cid}")
    editor = page.get_by_role("textbox", name="SQL", exact=True)
    field = page.get_by_role("textbox", name=label, exact=True)
    expect(editor).to_be_visible(timeout=24000)
    expect(field).to_have_value("")
    editor.fill(SQL)
    area = page.get_by_role("region", name="Trino query")

    def run(expected_value, requested=None):
        with page.expect_response(
            lambda r: r.url.endswith("/lakehouse/query") and r.request.method == "POST",
            timeout=42000,
        ) as response:
            area.get_by_role("button", name="Run on Trino").click()
        res = response.value
        data = res.json()
        assert res.request.post_data_json["conn_id"] == cid
        if expected_value is None:
            assert res.status in (409, 410) and "unavailable" in data["detail"], data
            expect(area.get_by_role("alert")).to_contain_text("unavailable")
            expect(area.get_by_role("table")).to_have_count(0)
            records.append(
                {
                    "catalog": fmt,
                    "requested": requested,
                    "status": res.status,
                    "sql": res.request.post_data_json["sql"],
                    "detail": data["detail"],
                }
            )
        else:
            assert (
                res.ok and data["catalog"] == fmt and data["table"] == "retail.orders"
            ), data
            assert data["rows"] == [[str(expected_value)]], data
            version = data["version"]
            assert isinstance(version, str) and version.isdigit()
            assert requested is None or version == requested
            assert f"FOR VERSION AS OF {version} " in data["sql"], data
            expect(
                area.get_by_role("cell", name=str(expected_value), exact=True)
            ).to_be_visible()
            expect(area.get_by_role("status")).to_contain_text(version)
            records.append(data)
        print(folder.name, fmt, requested, expected_value, res.status, flush=True)
        return data.get("version")

    current = run(expected["current"])
    area.get_by_role("button", name="Pin version" if delta else "Pin snapshot").click()
    expect(field).to_have_value(current)
    pinned = run(expected["current"], current)
    assert pinned == current
    area.get_by_text("Submitted SQL", exact=True).click()
    page.screenshot(path=folder / f"{fmt}-current.png")
    old = expected.get(fmt)
    if old is not None:
        assert current != old
        field.fill(old)
        prior = None if expected["expired"] else 30
        run(prior, old)
        if prior:
            area.get_by_text("Submitted SQL", exact=True).click()
        page.screenshot(path=folder / f"{fmt}-prior.png")
        field.fill("")
        editor.fill(f"{SQL} FOR VERSION AS OF {old}")
        run(prior, old)
        editor.fill(
            f"SELECT COUNT(*) AS total FROM retail.orders FOR VERSION AS OF {old}"
        )
        run(None if prior is None else 2, old)
        page.screenshot(path=folder / f"{fmt}-count.png")
    else:
        run_value = "9223372036854775807"
        field.fill(run_value)
        run(None, run_value)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--current", required=True, type=int)
    parser.add_argument("--delta")
    parser.add_argument("--iceberg")
    parser.add_argument("--expired", action="store_true")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Specify the disposable local Trino port")
    verify_signed(
        args.output,
        "scripts/verify_lakehouse.py",
        SEED.replace("PORT_NUMBER", str(args.port)),
        {"Finance": vars(args)},
        check,
    )


if __name__ == "__main__":
    main()

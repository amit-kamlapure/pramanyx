"""Private Chrome run using an audited question and a deterministic interpreter.

The interpreter commits new data during answer writing. No model call, delivery,
or installed workspace. Pass a scratch directory for the screenshots.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path.cwd() / "scripts"))
from verify_incremental_ui import service, ORIGIN, local_signing_keys

base = Path(sys.argv[1])
base.mkdir(exist_ok=True, parents=True)
temp_root = tempfile.TemporaryDirectory(prefix="private-replay-")
root = Path(temp_root.name)
shutil.copytree(
    "pramanyx",
    root / "pramanyx",
    ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.duckdb*"),
)
(root / "data").mkdir()
ext = Path(os.environ.get("PX_EXTENSIONS", str(Path.home() / ".duckdb/extensions")))
shutil.copytree(
    ext, root / ".duckdb/extensions", ignore=shutil.ignore_patterns("*.tmp")
)
env = dict(
    PATH=os.environ["PATH"],
    HOME=str(root),
    PRAMANYX_SKIP_DOTENV="1",
    PRAMANYX_DISABLE_SCHEDULERS="1",
    PRAMANYX_REQUIRE_IDENTITY="1",
    PRAMANYX_EMBED_BACKEND="disabled",
    OLLAMA_BASE_URL="http://127.0.0.1:1",
    PRAMANYX_STATE_DIR=str(root / "data"),
)


def run(source):
    return (
        subprocess.check_output(
            [sys.executable, "-c", source], cwd=root, env=env, text=True
        )
        .strip()
        .splitlines()[-1]
    )


cid = run("""
from pathlib import Path
from pramanyx.db.registry import add_connection
from pramanyx.workspace.store import ensure_default_workspace
from pramanyx.db.ducklake import DuckLakeConnection
from pramanyx.db.snapshot import data_version
from pramanyx.explorer.agent import SchemaExplorer
from pramanyx.explorer import store
from pramanyx.kernel.ledger import Ledger
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.org.context import set_actor
register_agent_plugins()
from pramanyx.org.context import set_user_id
from pramanyx.rbac.store import assign_role
who = "finance@example.invalid"
assign_role("default", who, "analyst")
set_user_id(who)
set_actor("user:"+who)
from pramanyx.rbac.groups import upsert_group,add_member
upsert_group("default","sales","Sales")
add_member("default","sales","user:finance@example.invalid")
path=Path("orders.ducklake").resolve()
ensure_default_workspace()
from pramanyx.metastore.store import add_grant
add_grant("user:"+who, "workspace:default", privilege="catalog_read", source="explicit", org_id="default")
cid=add_connection('Retail pilot','ducklake',str(path))
db=DuckLakeConnection(path,connection_id=cid)
db._conn.execute('create table orders as select 30 as amount')
sql='select sum(amount) as sales from orders'
import asyncio
from types import SimpleNamespace
from unittest.mock import patch
agent=SchemaExplorer(cid,db,schema_name="main")
question="What was total order revenue?"
profile=SimpleNamespace(key_questions=[question],key_question_sql=[sql],metrics=[])
writer=SimpleNamespace(schema="TABLE: orders (amount INTEGER)",table_cols={"orders":["amount"]})
token=data_version(db,['orders'])
assert token.startswith("dl:")
def interpret(*,system,user,response_model):
 assert "30" in user
 db._conn.execute('insert into orders values (30)')
 return response_model(finding="Order revenue totaled $30.",novelty=4)
with patch("pramanyx.llm.provider.get_provider",return_value=SimpleNamespace(complete=interpret)):
 assert asyncio.run(agent._pass_pinned_questions(profile,writer,""))==1,agent._state.get("insights")
item=agent._state["insights"][0]
d=Ledger.default().receipt(f'insight:{cid}:'+item["id"])["artifact"]["payload"]["dossier"]
assert d["data_version"]==token!=data_version(db,["orders"])
assert agent._read_prior_pinned(0) is None
agent._state["phase"]="complete"
store.save(cid+"__main",agent._state)
Path("version").write_text(token.split(":")[-1])
db.close()
print(cid)
""")
port = 18381
with local_signing_keys(root) as (issuer, credential), sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True)
    print(b.version, flush=True)
    page = b.new_page(viewport={"width": 1440, "height": 950})
    page.set_default_timeout(14000)
    page.on("pageerror", lambda e: print(str(e)[:220], flush=True))
    page.on(
        "response",
        lambda r: (
            print(r.status, r.url[:114], flush=True)
            if r.status >= 400 or "/revalidate" in r.url
            else None
        ),
    )

    def btn(name):
        return page.get_by_role("button", name=name, exact=True).first

    def snap(name):
        page.screenshot(path=base / (name + ".png"))
        print(name, page.locator("body").inner_text()[-1500:], flush=True)

    def open_receipt():
        page.goto(ORIGIN + "/?tab=intelligence&layer=hub&conn=" + cid, timeout=70000)
        page.get_by_text("Key Questions", exact=True).first.click()
        page.get_by_text("Order revenue totaled", exact=False).first.click()
        page.get_by_text("Evidence", exact=True).first.click()

    def check(label):
        open_receipt()
        btn("Re-validate").click()
        expect(page.get_by_text(label, exact=True)).to_be_visible(timeout=18000)
        snap("replay-" + label.split()[-1].lower())

    try:
        with service(root, port, issuer=issuer):
            who = "finance@example.invalid"
            page.goto(ORIGIN + "/?tab=home", timeout=55000)
            btn("Sign in").click(timeout=25000)
            page.get_by_label("ID token").fill(credential(who))
            btn("Continue").click()
            expect(page.get_by_title(who, exact=True)).to_be_visible(timeout=20000)
            check("Pinned snapshot")
            expect(
                page.get_by_text("reproduced the recorded rows", exact=False)
            ).to_be_visible()
            expect(page.get_by_text("Drifted", exact=False)).to_be_visible()
        run("""
from pramanyx.db.ducklake import DuckLakeConnection
from pathlib import Path
db=DuckLakeConnection(Path("orders.ducklake").resolve())
v=int(Path("version").read_text())
db._conn.execute(f"call ducklake_expire_snapshots('lake', versions => [{v}])")
db.close()
print('expired')
""")
        with service(root, port, issuer=issuer):
            check("Snapshot expired")
            expect(
                page.get_by_text("Only current data was checked", exact=False)
            ).to_be_visible()
        run("""
from pramanyx.rbac.groups import remove_member
assert remove_member("default","sales","user:finance@example.invalid")
print("removed")
""")
        with service(root, port, issuer=issuer):
            btn("Re-validate").click()
            expect(
                page.get_by_text("Historical evidence unavailable", exact=False)
            ).to_be_visible()
            expect(
                page.get_by_text("select sum(amount) as sales from orders", exact=True)
            ).to_have_count(0)
            expect(
                page.get_by_text("Order revenue totaled", exact=False)
            ).to_have_count(0)
            snap("replay-withheld")
            page.reload()
            expect(page.get_by_text("No domains yet.", exact=True)).to_be_visible(
                timeout=20000
            )
            expect(
                page.get_by_text("Order revenue totaled", exact=False)
            ).to_have_count(0)
            snap("replay-list")
        print("PASS", flush=True)
    except Exception:
        snap("replay-failure")
        raise
    finally:
        b.close()
        temp_root.cleanup()

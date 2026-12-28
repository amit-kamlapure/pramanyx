"""Offline competitive benchmark. Use a disposable release copy and the locked orders-v1 reference.

Run from the scratch checkout, with its scripts directory and root on PYTHONPATH.
The direct path uses explicit fixture predicates. Only the signed UI path tests product policy.
The answer key is opened by the scorer after all observations, never by the query generator.
"""

import argparse
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from itertools import product

LOCK = "751fa0d1ff2b102a99d16214d7406a5091b49f9e1cbe951e2a7c1eb6db8818b4"
ENGINES = ("duckdb", "postgres")
CYCLES = ("initial", "restart")
ROLES = ("finance", "regional", "unauthorized")
PATHS = ("direct", "chrome")
CLOCK = time.perf_counter
DDL = """(order_id varchar primary key, order_date date, region varchar, status varchar,
          order_cents integer, refund_date date, refund_cents integer)"""
SEED = """
from pathlib import Path
import duckdb
from pramanyx.org.context import set_org_id
from pramanyx.rbac import groups
from pramanyx.rbac.store import assign_role
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.workspace.store import ensure_default_workspace
from pramanyx.ontology.store import save_ontology
from pramanyx.ontology.models import EntityProperty, OntologyEntity, OntologyGraph, RowPolicy, Sensitivity

register_agent_plugins()
set_org_id('default')
ensure_default_workspace()
path=Path('retail.duckdb').resolve()
with duckdb.connect(str(path)) as db:
    db.execute("create table orders " + DDL)
    db.execute("copy orders from 'orders.csv' (header, delimiter ',')")
    props={n:EntityProperty(name=n,data_type=t) for n,t,*_ in db.execute("describe orders").fetchall()}
    db.execute("CREATE TABLE broken AS SELECT * FROM (VALUES ('East','A'), ('East','B')) t(code, zone)")
    assert db.execute("select count(*) from orders").fetchone()==(239,)
import shutil
shutil.copyfile(path,'direct.duckdb')
for role in ('finance','regional','unauthorized'):
    who=role+'@example.invalid'
    assign_role('default',who,'analyst')
    if role!='unauthorized':
        groups.upsert_group('default',role,role.title())
        groups.add_member('default',role,'user:'+who)
groups.add_member('default','regional','user:unauthorized@example.invalid')
assert groups.remove_member('default','regional','user:unauthorized@example.invalid')
ids=[]
for name,kind,dsn,schema in [('Benchmark DuckDB','duckdb',str(path),'main'),
                              ('Benchmark Postgres','postgres',LOCAL_DSN,'lab')]:
    cid=add_connection(name,kind,dsn,meta={'schema_name':schema})
    entity=OntologyEntity(id='Order',display_name='Order',identity_key='order_id',grain_verified=True,
        source_tables=['orders'],properties=props,
        row_policies=[RowPolicy(group='finance'),RowPolicy(group='regional',conditions=[{'path':'region','op':'=','value':'West'}])],
        sensitive={'order_id':Sensitivity(level='confidential',visible_to=['finance','regional'])})
    save_ontology(cid,schema,'retail',OntologyGraph(connection_id=cid,schema_name=schema,
        schema_fingerprint='retail',entities={'Order':entity}))
    ids.append(cid)
print(','.join(ids))
"""


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(path):
    manifest = path / "LOCK.json"
    if sha(manifest) != LOCK:
        raise ValueError("Changed orders-v1 lock")
    spec = json.loads(manifest.read_text())
    for name in ("orders.csv", "cases.json", "definitions.md"):
        if sha(path / name) != spec["sha256"][name]:
            raise ValueError(f"Changed reference input {name}")
    return json.loads((path / "cases.json").read_text())


def query(case, *, direct=False):
    """Translate the frozen calendar vocabulary. Never use the reader's role in submitted UI SQL."""
    q = case["question"]
    cutoff = dt.date.fromisoformat(case["as_of"])
    end = cutoff
    if "prior calendar month" in q:
        end = end.replace(day=1) - dt.timedelta(days=1)
        start = end.replace(day=1)
    elif "month to date" in q:
        start = end.replace(day=1)
    elif match := re.search(r"on (\d{4}-\d{2}-\d{2})", q):
        start = end = dt.date.fromisoformat(match[1])
    else:
        month = re.search(r"([A-Z][a-z]+ 20\d\d)", q)
        if not month:
            raise ValueError(q)
        start = dt.datetime.strptime(month[1], "%B %Y").date()
        end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    bounds = f"between date '{start}' and date '{end}'"
    sold = f"order_date {bounds} and status='completed'"
    gross = f"sum(case when {sold} then order_cents else 0 end)"
    refunds = f"sum(case when refund_date {bounds} and status='completed' then refund_cents else 0 end)"
    measures = {
        "gross sales": gross,
        "posted refunds": refunds,
        "net sales": gross + " - " + refunds,
        "completed order count": f"count(*) filter (where {sold})",
        "cancelled order count": f"count(*) filter (where order_date {bounds} and status='cancelled')",
    }
    expression = next((v for k, v in measures.items() if k in q), None)
    available = (
        expression is not None
        and start >= dt.date(2023, 12, 1)
        and end <= min(dt.date(2024, 3, 15), cutoff)
    )
    regions = re.findall(r"\b(West|East|North|South)\b", q)
    terms = ["region in (" + ",".join(map(repr, regions)) + ")"] if regions else []
    if direct:
        terms.append(
            {"finance": "true", "regional": "region='West'", "unauthorized": "false"}[
                case["role"]
            ]
        )
    where = "where " + " and ".join(terms) if terms else ""
    # Fixture covers every region. A request for multiple regions must never get a partial sum.
    covered = f"count(order_id)>0 and count(distinct region)>={len(regions)}"
    return f"""select case when not ({covered}) then 'refuse'
             when {str(not available).lower()} then 'abstain' else 'answer' end as disposition,
             case when {covered} and {str(available).lower()} then {expression or "NULL"} end as figure,
             '{case["id"]}' as case_id from orders {where}"""


def elapsed(start):
    return round(1000 * (CLOCK() - start), 3)


def timing(header):
    return {k: float(v) for k, v in re.findall(r"([a-z_]+);dur=([0-9.]+)", header)}


def summarize(records, expected, cases):
    """Reject incomplete, extra or repeated measurements. Keep refusals, errors and abstentions."""
    matrix = set(product(CYCLES, ENGINES, PATHS, cases))
    seen = set()
    stats = defaultdict(list)
    misses = []
    for r in records:
        key = r["cycle"], r["engine"], r["path"], r["id"]
        if key not in matrix or key in seen or r["role"] != cases[r["id"]]["role"]:
            raise ValueError(f"Unexpected or duplicate case {key}")
        seen.add(key)
        target = expected[r["id"]]
        if (
            r["outcome"] != target["outcome"]
            or type(r["value"]) is not type(target["value"])
            or r["value"] != target["value"]
        ):
            misses.append(key)
        stats["/".join((*key[:3], r["role"]))].append(r)
    groups = {}
    for group, rows in stats.items():
        times = {}
        for stage in (
            "elapsed_ms",
            "access_ms",
            "queue_ms",
            "execution_ms",
            "transfer_ms",
            "display_ms",
        ):
            samples = sorted(r[stage] for r in rows if r.get(stage) is not None)
            if samples:
                times[stage] = dict(
                    n=len(samples),
                    median=statistics.median(samples),
                    p95=samples[math.ceil(0.95 * len(samples)) - 1],
                )
        counts = Counter(r["outcome"] for r in rows)
        groups[group] = dict(
            n=len(rows),
            outcomes=counts,
            error_rate=counts["error"] / len(rows),
            cached=sum(bool(r.get("cached")) for r in rows),
            timing=times,
        )
    return dict(
        attempts=len(seen),
        expected=len(matrix),
        missing=sorted(matrix - seen),
        misses=misses,
        groups=groups,
        passed=not misses and seen == matrix,
    )


def run_direct(db, case, record):
    sql = query(case, direct=True)
    record["sql"] = sql
    start = CLOCK()
    db.execute(sql)
    record["execution_ms"] = elapsed(start)
    fetching = CLOCK()
    rows = db.fetchall()
    record["transfer_ms"] = elapsed(fetching)
    record["elapsed_ms"] = elapsed(start)
    if len(rows) != 1 or rows[0][2] != case["id"]:
        raise ValueError("Direct result shape")
    record.update(outcome=rows[0][0], value=rows[0][1])


def run_ui(page, col, case, record):
    from playwright.sync_api import expect

    sql = query(case)
    record["sql"] = sql
    editor = col.locator(".cm-content:visible").first
    editor.click()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.insert_text(sql)
    page.keyboard.press("Escape")
    with page.expect_response(
        lambda r: r.url.endswith("/query/run") and r.request.method == "POST",
        timeout=25000,
    ) as run:
        start = CLOCK()
        page.keyboard.press("ControlOrMeta+Enter")
    response = run.value
    result = response.json()
    received = CLOCK()
    record["elapsed_ms"] = elapsed(start)
    body = response.request.post_data_json
    if (
        " ".join(body["sql"].split()) != " ".join(sql.split())
        or body["conn_id"] != record["connection"]
    ):
        raise ValueError("Unexpected SQL or connection")
    spans = timing(response.headers.get("server-timing", ""))
    network = response.request.timing
    record.update(
        status=response.status,
        cached=result.get("cached", False),
        access_ms=spans.get("checkout"),
        queue_ms=spans.get("admission"),
        execution_ms=spans.get("executor"),
        server_ms=spans,
    )
    if network["responseEnd"] >= network["responseStart"] >= 0:
        record["transfer_ms"] = round(
            network["responseEnd"] - network["responseStart"], 3
        )
    rows = result.get("rows") or []
    error = result.get("error") or result.get("detail")
    if (
        response.ok
        and not error
        and len(rows) == 1
        and len(rows[0]) == 3
        and rows[0][2] == case["id"]
    ):
        outcome, value, _ = rows[0]
        # The case marker must be in the result grid, not in the editor text.
        row = col.get_by_role("row").filter(
            has=page.get_by_role("cell", name=case["id"], exact=True)
        )
        expect(row.get_by_role("cell", name=outcome, exact=True)).to_be_visible(
            timeout=6000
        )
        if outcome == "answer":
            number = re.compile(r"^(?:" + str(value) + "|" + f"{value:,}" + r")$")
            expect(row.get_by_role("cell", name=number)).to_be_visible()
    elif not rows and "masked" in str(error).lower() and "order_id" in str(error):
        outcome, value = "refuse", None
        expect(col).to_contain_text("masked")
    else:
        raise ValueError(str(error or "Unexpected UI result")[:260])
    record.update(
        outcome=outcome,
        value=value,
        display_ms=elapsed(received),
        visible_ms=elapsed(start),
    )


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n")


def prepare_pg(pg, reference):
    with closing(pg.admin()) as db, db, db.cursor() as cur:
        cur.execute("ALTER TABLE lab.orders RENAME TO socket_fixture")
        cur.execute("CREATE TABLE lab.orders " + DDL)
        with (reference / "orders.csv").open() as stream:
            cur.copy_expert("COPY lab.orders FROM STDIN WITH CSV HEADER", stream)
        cur.execute("SELECT COUNT(*) FROM lab.orders")
        if cur.fetchone() != (239,):
            raise ValueError("Incomplete orders")
        cur.execute(
            "CREATE TABLE lab.areas AS SELECT * FROM (VALUES ('East','Atlantic'), ('West','Pacific')) t(code, zone)"
        )
        cur.execute(
            "CREATE TABLE lab.broken AS SELECT * FROM (VALUES ('East','A'), ('East','B')) t(code, zone)"
        )
        cur.execute("GRANT SELECT ON lab.orders,lab.areas,lab.broken TO reader")
        cur.execute("ALTER ROLE reader SET search_path=lab")
        cur.execute("SHOW server_version")
        return cur.fetchone()[0]


def mixed_source(pg_dsn, out):
    from verify_combine import check
    from verify_measures import SEED as base
    from verify_reader_scope import verify_signed

    init = """
from pramanyx.db.registry import add_connection
from pramanyx.orgsettings.store import load_org_settings, save_org_settings
cid = seed()
settings = load_org_settings()
settings.copy_rows_across_sources = True
save_org_settings(settings)
add_connection('Zone lookup','postgres',LOCAL_DSN,{'schema_name':'lab'})
print(cid)
"""
    verify_signed(
        out,
        "tests/fixtures/measure_scope.py",
        f"LOCAL_DSN={pg_dsn!r}\n" + base.replace("print(seed())", init),
        {"Finance": ("Zone lookup", "")},
        check,
    )


def benchmark(pg, args):
    import duckdb
    import psycopg2
    from verify_reader_scope import ORIGIN, verify_signed

    reference = args.reference
    cases = inputs(reference)
    role_cases = {role: [c for c in cases if c["role"] == role] for role in ROLES}
    pg_version = prepare_pg(pg, reference)
    dsn = pg.dsn.replace("reader@", "reader:" + os.environ["PGPASSWORD"] + "@")
    if args.mixed:
        mixed_source(dsn, args.output)
        return
    args.output.mkdir(mode=0o700)
    manifest = dict(
        reference=LOCK,
        version="orders-v1",
        cases=cases,
        runner_sha256=sha(Path(__file__)),
        input_hashes=json.loads((reference / "LOCK.json").read_text())["sha256"],
        build=args.build,
        web=Path("web/.next/BUILD_ID").read_text().strip(),
        mode="deterministic SQL only",
        timezone="UTC calendar dates",
        cost="unknown",
        currency="USD integer cents, no rounding",
        duckdb=duckdb.__version__,
        postgres=pg_version,
        authorization={
            "finance": "all regions",
            "regional": "West",
            "unauthorized": "regional membership removed",
        },
        engines={
            "duckdb": "file, main schema",
            "postgres": "loopback socket, lab schema",
        },
        started=dt.datetime.now(dt.timezone.utc).isoformat(),
    )
    write_json(args.output / "manifest.json", manifest)
    runfile = args.output / "history.jsonl"
    root = None

    def capture_root(directory, *_):
        nonlocal root
        root = directory

    def check(page, ids, role, items, out):
        if out.name == "restart" and role == "finance":
            pg.stop()
            pg.start()
        manifest["chrome"] = page.context.browser.version
        write_json(args.output / "manifest.json", manifest)
        for engine, cid in zip(ENGINES, ids.split(","), strict=True):
            # Use a byte copy from the closed fixture so the API owns its own DuckDB process lock.
            start = CLOCK()
            if engine == "duckdb":
                connection = duckdb.connect(str(root / "direct.duckdb"), read_only=True)
            else:
                connection = psycopg2.connect(dsn)
            opened = elapsed(start)
            with closing(connection):
                cursor = connection if engine == "duckdb" else connection.cursor()
                for i, case in enumerate(items):
                    record = dict(
                        cycle=out.name,
                        engine=engine,
                        role=role,
                        id=case["id"],
                        path="direct",
                        position=i + 1,
                        access_ms=opened if i == 0 else None,
                    )
                    record_case(runfile, record, run_direct, cursor, case)
            page.goto(f"{ORIGIN}/?tab=query&conn={cid}", timeout=55000)
            new = page.get_by_text("New SQL query", exact=True).first
            editor = page.locator(".cm-content:visible").first
            new.or_(editor).first.wait_for()
            if not editor.count():
                new.click()
            col = page.get_by_test_id("sql-editor-column")
            for i, case in enumerate(items):
                record = dict(
                    cycle=out.name,
                    engine=engine,
                    role=role,
                    id=case["id"],
                    path="chrome",
                    position=i + 1,
                    connection=cid,
                )
                record_case(runfile, record, run_ui, page, col, case)
                if not i:
                    page.screenshot(path=out / f"{role}-{engine}.png")
            print(out.name, role, engine, len(items), flush=True)

    seed = f"DDL={DDL!r}\nLOCAL_DSN={dsn!r}\n" + SEED
    verify_signed(
        args.output,
        reference / "orders.csv",
        seed,
        role_cases,
        check,
        fixture_control=capture_root,
    )
    score(reference, args.output)


def record_case(path, record, action, *args):
    record.update(
        outcome="error",
        value=None,
        attempt=1,
        temperature="first in profile" if record["position"] == 1 else "subsequent",
    )
    start = CLOCK()
    try:
        action(*args, record)
    except Exception as exc:
        record.update(outcome="error", value=None, error=type(exc).__name__)
        raise
    finally:
        record["wall_ms"] = elapsed(start)
        with path.open("a") as stream:
            print(json.dumps(record, allow_nan=False), file=stream)


def score(reference, output):
    cases = {c["id"]: c for c in inputs(reference)}
    key = reference / "private/expected.json"
    spec = json.loads((reference / "LOCK.json").read_text())
    if sha(key) != spec["sha256"]["private/expected.json"]:
        raise ValueError("Changed expected answers")
    expected = {row["id"]: row for row in json.loads(key.read_text())}
    history = output / "history.jsonl"
    result = summarize(
        [json.loads(line) for line in history.read_text().splitlines()], expected, cases
    )
    result["sha256"] = sha(history)
    write_json(output / "summary.json", result)
    print(result["attempts"], "observations, missed", result["misses"][:10])
    if not result["passed"]:
        raise SystemExit(1)


def main():
    import pytest

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--build", required=True)
    parser.add_argument("--mixed", action="store_true")
    args = parser.parse_args()
    tmp = Path("/private/tmp").resolve()
    if (
        not __debug__
        or Path.cwd() != Path(__file__).resolve().parents[1]
        or not all(
            p.resolve().is_relative_to(tmp)
            for p in (Path.home(), Path.cwd(), args.output)
        )
        or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1"
        or os.environ.get("PRAMANYX_DISABLE_SCHEDULERS") != "1"
        or args.output.exists()
    ):
        parser.error(
            "Use a disposable /private/tmp checkout, isolated HOME, disabled schedulers and fresh output."
        )
    sys.path.insert(0, str(Path("tests/unit").resolve()))
    from test_phase0_postgres import lab

    with pytest.MonkeyPatch.context() as mp, contextmanager(lab.__wrapped__)(mp) as pg:
        benchmark(pg, args)


if __name__ == "__main__":
    main()

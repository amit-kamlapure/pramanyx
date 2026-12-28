"""Durable admission for priced SQL runs, in the existing usage-cap database.

A write to the organization row precedes every decision. This acquires the
SQLite writer lock or a PostgreSQL row lock until commit. Never hold a lock
while waiting for the warehouse. An abandoned reservation remains visible and
charged until explicitly reconciled, including over a UTC day boundary.
"""

from contextlib import contextmanager
from datetime import date
import json
from decimal import Decimal
from hashlib import sha256

from pramanyx.db.store_pool import ensure_once
from pramanyx.govern import cap_store
from pramanyx.govern.run_cost import Attempt, Plan, cents, estimate, price, usd
from pramanyx.org.context import current_org_id
from pramanyx.util.time import now_iso


class Declined(Exception):
    """No dispatch is authorized."""


class Conflict(Exception):
    """The operation would change an existing record."""


def _schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS sql_budget_lock (
        org_id TEXT PRIMARY KEY, revision INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS sql_budget_plans (
        org_id TEXT NOT NULL, revision INTEGER NOT NULL, authored_by TEXT NOT NULL,
        authored_at TEXT NOT NULL, policy TEXT, PRIMARY KEY(org_id, revision))""")
    c.execute("""CREATE TABLE IF NOT EXISTS sql_budget_runs (
        org_id TEXT NOT NULL, ticket TEXT NOT NULL, actor TEXT NOT NULL,
        revision INTEGER NOT NULL, opened TEXT NOT NULL, quote TEXT NOT NULL,
        closed TEXT, resolution TEXT, history_id TEXT, receipt_id TEXT,
        PRIMARY KEY(org_id,ticket))""")
    c.execute("CREATE INDEX IF NOT EXISTS budget_day ON sql_budget_runs(org_id,closed)")
    c.execute(
        "CREATE INDEX IF NOT EXISTS budget_history ON sql_budget_runs(org_id,history_id)"
    )
    c.execute(
        "CREATE INDEX IF NOT EXISTS budget_receipt ON sql_budget_runs(org_id,receipt_id)"
    )
    c.execute("""CREATE TABLE IF NOT EXISTS sql_budget_bills (
        org_id TEXT NOT NULL, fingerprint TEXT NOT NULL, recorded TEXT NOT NULL,
        author TEXT NOT NULL, period_start TEXT NOT NULL, total TEXT NOT NULL, unallocated TEXT NOT NULL,
        PRIMARY KEY(org_id,fingerprint))""")
    c.execute("""CREATE TABLE IF NOT EXISTS sql_budget_lines (
        org_id TEXT NOT NULL, line_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
        history_id TEXT, amount TEXT NOT NULL, PRIMARY KEY(org_id,line_key))""")
    c.execute(
        "CREATE INDEX IF NOT EXISTS budget_billed ON sql_budget_lines(org_id,history_id)"
    )
    c.commit()


@contextmanager
def _db(*, lock=False):
    org = current_org_id()
    if not org:
        raise PermissionError("A current organization is required.")
    with cap_store._conn() as c:
        ensure_once(c, _schema)
        if lock:
            c.execute(
                """INSERT INTO sql_budget_lock(org_id,revision) VALUES(?,0)
                ON CONFLICT(org_id) DO UPDATE SET revision=sql_budget_lock.revision""",
                (org,),
            )
        yield c, org


def configure(plan: Plan | None, *, author: str, expected: int | None = None) -> int:
    if not author.strip():
        raise ValueError("A policy requires an author.")
    with _db(lock=True) as (c, org):
        if expected is not None and _current(c, org)[0] != expected:
            raise Conflict("The plan changed. Reload and review before saving.")
        stamp = now_iso()
        if plan and plan.card.effective > date.fromisoformat(stamp[:10]):
            raise ValueError("Use a rate card effective by today UTC.")
        c.execute(
            "UPDATE sql_budget_lock SET revision=revision+1 WHERE org_id=?", (org,)
        )
        version = c.execute(
            "SELECT revision FROM sql_budget_lock WHERE org_id=?", (org,)
        ).fetchone()["revision"]
        c.execute(
            """INSERT INTO sql_budget_plans(org_id,revision,authored_by,authored_at,policy)
                 VALUES(?,?,?,?,?)""",
            (org, version, author, stamp, plan.model_dump_json() if plan else None),
        )
    cap_store._audit(
        "sql_plan",
        dict(org_id=org, set_by=author, revision=version, active=plan is not None),
    )
    return version


def _current(c, org):
    row = c.execute(
        """SELECT revision,policy FROM sql_budget_plans WHERE org_id=?
             ORDER BY revision DESC LIMIT 1""",
        (org,),
    ).fetchone()
    if row is None:
        return 0, None
    return row["revision"], Plan.model_validate_json(row["policy"]) if row[
        "policy"
    ] else None


def policy():
    with _db() as (c, org):
        revision, plan = _current(c, org)
        return dict(
            revision=revision, plan=plan.model_dump(mode="json") if plan else None
        )


def _check(c, org, actor, stamp, plan, quote, *, replacing=None):
    total = personal = 0
    issues = []
    unknown = False
    rows = c.execute(
        """SELECT ticket,actor,quote,resolution FROM sql_budget_runs WHERE org_id=?
                AND (closed IS NULL OR closed>=?)""",
        (org, stamp[:10]),
    )
    for row in rows:
        if row["ticket"] == replacing:
            continue
        amount = cents(
            json.loads(row["resolution"])["measured"]["usd"]
            if row["resolution"]
            else json.loads(row["quote"])["high_usd"]
        )
        if amount is None:
            if plan.org_daily is not None or (
                plan.person_daily is not None and actor == row["actor"]
            ):
                unknown = True
            continue
        total += amount
        if actor == row["actor"]:
            personal += amount
    upper = cents(quote["high_usd"])
    if upper is None:
        issues.append(
            "Missing rates for this estimate. Supply rates before enforced admission."
        )
    if unknown:
        issues.append("An earlier run in this budget has unresolved cost.")
    if upper is not None:
        if plan.org_daily is not None and total + upper > cents(plan.org_daily):
            issues.append("This estimate would exceed the daily organization limit.")
        if plan.person_daily is not None and personal + upper > cents(
            plan.person_daily
        ):
            issues.append("This estimate would exceed your daily limit.")
    return issues


def quote_run(
    actor: str,
    *,
    cached=False,
    attempts=1,
    ticket: str | None = None,
    accepted_revision: int | None = None,
):
    """Omit ticket for a preview. Only a successful insert admits a new dispatch."""
    if not actor.strip() or (ticket is not None and not ticket.strip()):
        raise ValueError("Identify the actor and run.")
    with _db(lock=ticket is not None) as (c, org):
        revision, plan = _current(c, org)
        if (
            ticket is not None
            and c.execute(
                "SELECT 1 FROM sql_budget_runs WHERE org_id=? AND ticket=?",
                (org, ticket),
            ).fetchone()
        ):
            raise Conflict("Already reserved or completed. Check the original run.")
        if accepted_revision is not None and accepted_revision != revision:
            raise Declined("Pricing changed. Review the new estimate.")
        if plan is None:
            return None
        stamp = now_iso()
        quote = estimate(plan, cached, attempts)
        issues = _check(c, org, actor, stamp, plan, quote)
        allowed = not issues or plan.mode == "advisory"
        if ticket is not None:
            if not allowed:
                raise Declined(" ".join(issues))
            c.execute(
                """INSERT INTO sql_budget_runs(org_id,ticket,actor,revision,opened,quote)
               VALUES(?,?,?,?,?,?)""",
                (org, ticket, actor, revision, stamp, json.dumps(quote)),
            )
        return dict(
            ticket=ticket,
            revision=revision,
            mode=plan.mode,
            card=plan.card.model_dump(mode="json"),
            allowed=allowed,
            warnings=issues,
            estimate=quote,
            reserved_usd=quote["high_usd"] if ticket is not None else None,
        )


def extend_for_retry(actor, ticket):
    """Increase the existing hold under the same lock, before issuing repaired SQL."""
    with _db(lock=True) as (c, org):
        row = _lookup(c, org, "ticket", ticket, actor)
        previous = json.loads(row["quote"])
        version, plan = _current(c, org)
        if (
            row["closed"]
            or not plan
            or version != row["revision"]
            or previous["cached"]
        ):
            raise Declined("Run or pricing changed. Automatic retry withheld.")
        quote = estimate(plan, False, previous["attempts"] + 1)
        issues = _check(c, org, actor, now_iso(), plan, quote, replacing=ticket)
        if issues and plan.mode == "enforced":
            raise Declined("Automatic retry withheld. " + " ".join(issues))
        quote["original_high_usd"] = previous.get(
            "original_high_usd", previous["high_usd"]
        )
        c.execute(
            "UPDATE sql_budget_runs SET quote=? WHERE org_id=? AND ticket=?",
            (json.dumps(quote), org, ticket),
        )


def _lookup(c, org, key, value, actor):
    if key not in ("ticket", "history_id", "receipt_id") or not value or not actor:
        raise ValueError("Supply a run identifier and actor.")
    rows = c.execute(
        f"""SELECT r.*,p.policy FROM sql_budget_runs r JOIN sql_budget_plans p
        ON r.org_id=p.org_id AND r.revision=p.revision WHERE r.org_id=? AND r.{key}=? AND r.actor=? LIMIT 2""",
        (org, value, actor),
    ).fetchall()
    if len(rows) != 1:
        raise LookupError("Cost unavailable for this run.")
    return rows[0]


def _detail(row):
    plan = Plan.model_validate_json(row["policy"])
    quote = json.loads(row["quote"])
    result = json.loads(row["resolution"]) if row["resolution"] else None
    return dict(
        ticket=row["ticket"],
        history_id=row["history_id"],
        receipt_id=row["receipt_id"],
        revision=row["revision"],
        mode=plan.mode,
        card=plan.card.model_dump(mode="json"),
        opened=row["opened"],
        closed=row["closed"],
        estimate=quote,
        reserved_usd="0.00" if result else quote["high_usd"],
        resolution=result,
    )


def _with_bill(c, org, row):
    result = _detail(row)
    amounts = [
        Decimal(r["amount"])
        for r in c.execute(
            "SELECT amount FROM sql_budget_lines WHERE org_id=? AND history_id=?",
            (org, row["history_id"]),
        )
    ]
    result["invoiced_usd"] = str(sum(amounts)) if amounts else None
    result["billed_lines"] = len(amounts)
    measured = (result["resolution"] or {}).get("measured", {}).get("usd")
    result["bill_difference_usd"] = (
        str(sum(amounts) - Decimal(measured))
        if amounts and measured is not None
        else None
    )
    return result


def detail(actor, key, value):
    with _db() as (c, org):
        return _with_bill(c, org, _lookup(c, org, key, value, actor))


def spending(actor):
    """Return only one's own cost summaries, without SQL, history or receipt identifiers."""
    with _db() as (c, org):
        rows = c.execute(
            """SELECT r.*,p.policy FROM sql_budget_runs r JOIN sql_budget_plans p
                ON r.org_id=p.org_id AND r.revision=p.revision WHERE r.org_id=? AND r.actor=?
                ORDER BY r.opened DESC LIMIT 25""",
            (org, actor),
        ).fetchall()
        recent = []
        for row in rows:
            item = _with_bill(c, org, row)
            item.pop("history_id")
            item.pop("receipt_id")
            recent.append(item)
        invoices = c.execute(
            """SELECT recorded,period_start,total,unallocated FROM sql_budget_bills
            WHERE org_id=? ORDER BY recorded DESC LIMIT 25""",
            (org,),
        ).fetchall()
        return {
            "runs": recent,
            "bills": [
                {k: r[k] for k in ("recorded", "period_start", "total", "unallocated")}
                for r in invoices
            ],
        }


def record_bill(bill, *, author):
    """Explicit, immutable posting of a balanced normalized comparison.

    Line IDs must be stable and unique within an organization, including the
    provider and invoice namespace. Only digests, amounts and linked local
    history IDs are retained. No invoice causes a second budget debit.
    """
    from pramanyx.obs.week import report

    if not author.strip():
        raise ValueError("A recorded bill requires an author.")
    comparison = report(bill)
    if not comparison["balanced"]:
        raise Conflict(
            "The lines differ from the bill. Resolve the discrepancy before recording."
        )
    serialized = bill.model_dump(mode="json")
    serialized["charges"].sort(key=lambda r: r["line"])
    fingerprint = sha256(json.dumps(serialized, sort_keys=True).encode()).hexdigest()
    with _db(lock=True) as (c, org):
        if org != bill.org:
            raise PermissionError
        previous = c.execute(
            "SELECT unallocated FROM sql_budget_bills WHERE org_id=? AND fingerprint=?",
            (org, fingerprint),
        ).fetchone()
        if previous:
            return dict(recorded=False, unallocated_usd=previous["unallocated"])
        for line, status in zip(bill.charges, comparison["lines"], strict=True):
            key = sha256(line.line.encode()).hexdigest()
            if c.execute(
                "SELECT 1 FROM sql_budget_lines WHERE org_id=? AND line_key=?",
                (org, key),
            ).fetchone():
                raise Conflict("A line ID was already recorded. No lines were added.")
            c.execute(
                """INSERT INTO sql_budget_lines(org_id,line_key,fingerprint,history_id,amount)
                VALUES(?,?,?,?,?)""",
                (
                    org,
                    key,
                    fingerprint,
                    line.run if status["matched"] else None,
                    line.usd,
                ),
            )
        c.execute(
            """INSERT INTO sql_budget_bills(org_id,fingerprint,recorded,author,period_start,total,unallocated)
            VALUES(?,?,?,?,?,?,?)""",
            (
                org,
                fingerprint,
                now_iso(),
                author,
                comparison["start"],
                bill.total_usd,
                comparison["unallocated_usd"],
            ),
        )
    return dict(recorded=True, unallocated_usd=comparison["unallocated_usd"])


def settle(
    actor: str,
    ticket: str,
    attempts: tuple[Attempt, ...],
    *,
    history_id=None,
    receipt_id=None,
):
    """Settle all actual attempts once. Empty means cancelled before dispatch."""
    with _db(lock=True) as (c, org):
        row = _lookup(c, org, "ticket", ticket, actor)
        plan = Plan.model_validate_json(row["policy"])
        measured = price(plan.card, attempts)
        actual = cents(measured["usd"])
        upper = cents(json.loads(row["quote"])["high_usd"])
        overrun = (
            usd(max(0, actual - upper))
            if actual is not None and upper is not None
            else None
        )
        resolution = dict(
            attempts=[a.model_dump(mode="json") for a in attempts],
            measured=measured,
            overrun_usd=overrun,
            outcome=attempts[-1].outcome if attempts else "cancelled",
        )
        if row["closed"]:
            if (
                json.loads(row["resolution"]),
                row["history_id"],
                row["receipt_id"],
            ) != (resolution, history_id, receipt_id):
                raise Conflict(
                    "This run was already reconciled with different measurements."
                )
        else:
            c.execute(
                """UPDATE sql_budget_runs SET closed=?,resolution=?,history_id=?,receipt_id=?
                     WHERE org_id=? AND ticket=? AND closed IS NULL""",
                (
                    now_iso(),
                    json.dumps(resolution),
                    history_id,
                    receipt_id,
                    org,
                    ticket,
                ),
            )
        return _with_bill(c, org, _lookup(c, org, "ticket", ticket, actor))

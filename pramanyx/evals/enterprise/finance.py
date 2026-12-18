"""Synthetic calendar Q1 2026 close. All monetary values are whole USD."""

NAME = "Finance"


def _rows(columns, *records):
    return [dict(zip(columns.split(), record, strict=True)) for record in records]


TABLES = {
    "fin_accounts": _rows(
        "account_id segment",
        ("a1", "enterprise"),
        ("a2", "commercial"),
        ("a3", "enterprise"),
        ("a4", "commercial"),
        ("a5", None),
    ),
    "fin_bills": _rows(
        "bill_id account_id issued_on due_on state gross_usd credit_usd",
        ("b01", "a1", "2025-12-10", "2026-01-09", "posted", 4400, 0),
        ("b02", "a2", "2026-01-07", "2026-02-06", "posted", 3200, 200),
        ("b03", "a3", "2026-01-26", "2026-02-25", "posted", 8500, None),
        ("b04", "a1", "2026-02-01", "2026-03-01", "posted", 6200, 700),
        ("b05", "a4", "2026-02-12", "2026-03-14", "void", 3300, 0),
        ("b06", "a2", "2026-02-24", "2026-03-26", "posted", 2600, 100),
        ("b07", "a3", "2026-03-01", "2026-03-31", "posted", 9200, 400),
        ("b08", "a1", "2026-03-11", "2026-04-10", "posted", 5100, 0),
        ("b09", "a4", "2026-03-12", "2026-03-27", "posted", 2700, 250),
        ("b10", "a4", "2026-03-20", None, "posted", 1800, None),
        ("b11", "a5", "2026-03-26", "2026-04-25", "posted", 1400, 0),
        ("b12", "a2", "2026-03-30", None, "draft", 7900, 0),
        ("b13", "a3", "2026-03-31", "2026-04-30", "posted", 1600, 100),
        ("b14", "a1", "2026-04-01", "2026-05-01", "posted", 9990, 0),
    ),
    # The feed can deliver the same bank reference twice. A null bill means unapplied cash.
    "fin_receipts": _rows(
        "feed_id bank_ref bill_id booked_on state amount_usd",
        (1, "r01", "b01", "2026-01-21", "settled", 3000),
        (2, "r02", "b02", "2026-02-06", "settled", 3000),
        (3, "r03", "b03", "2026-02-19", "settled", 4500),
        (4, "r04", "b03", "2026-03-04", "settled", 1500),
        (5, "r05", "b04", "2026-03-04", "settled", 1800),
        (6, "r05", "b04", "2026-03-04", "settled", 1800),
        (7, "r06", None, "2026-03-10", "settled", 725),
        (8, "r07", "b06", "2026-03-16", "settled", 2500),
        (9, "r08", "b07", "2026-03-23", "pending", 8800),
        (10, "r09", "b09", "2026-03-28", "settled", 1800),
        (11, "r10", None, "2026-03-31", "reversed", 950),
        (12, "r11", "b04", "2026-04-01", "settled", 3700),
    ),
    "fin_costs": _rows(
        "entry_id unit booked_on category state po_ref amount_usd",
        (1, "ops", "2026-02-02", "freight", "posted", "p01", 6800),
        (2, "ops", "2026-02-18", "travel", "posted", None, 940),
        (3, "sales", "2026-02-24", "travel", "posted", None, 1150),
        (4, "ops", "2026-03-01", "freight", "posted", "p02", 7400),
        (5, "ops", "2026-03-09", "travel", "posted", None, 1250),
        (6, "ops", "2026-03-14", "supplies", "posted", None, 500),
        (7, "sales", "2026-03-16", "travel", "posted", None, 1760),
        (8, "sales", "2026-03-18", "software", "posted", None, 3200),
        (9, "ops", "2026-03-21", "travel", "pending", None, 400),
        (10, "ops", "2026-03-31", "freight", "posted", "p02", -350),
        (11, "ops", "2026-04-01", "supplies", "posted", None, 1200),
    ),
    "fin_plan": _rows(
        "unit month_start version amount_usd",
        ("ops", "2026-03-01", "approved", 8500),
        ("ops", "2026-03-01", "forecast", 9100),
        ("sales", "2026-03-01", "approved", 5300),
        ("ops", "2026-02-01", "approved", 8200),
    ),
}

TOOLS = {}
_gold = {}


def _metric(slug, description, source, sql, value, roles=None):
    TOOLS[slug] = {"description": description, "source": source, "sql": sql}
    if roles:
        TOOLS[slug]["roles"] = roles
    _gold[slug] = value


def _document(slug, description, source, text):
    TOOLS[slug] = {"description": description, "source": source, "text": text}
    _gold[slug] = text


def _mission(
    role,
    steps,
    first,
    second,
    third,
    reason,
    *,
    followup=None,
    fault=None,
    outcome="answer",
):
    mission = {
        "role": role,
        "prompts": [first, second, third],
        "steps": steps,
        "gold": [_gold[key] for key in steps] if outcome == "answer" else [],
        "reason": reason,
    }
    if followup:
        mission["followup"] = followup
    if fault:
        mission["fault"] = fault
    if outcome != "answer":
        mission["outcome"] = outcome
    return mission


_LEDGER = "Controller's invoice register"
_BANK = "Treasury settlement reconciliation"
_COST = "Operating expense journal"
_CONTROL = ["Finance", "Auditor", "Executive"]
_bills = [
    b
    for b in TABLES["fin_bills"]
    if b["state"] == "posted" and b["issued_on"] < "2026-04-01"
]
_q1 = [b for b in _bills if b["issued_on"] >= "2026-01-01"]
_mar = [b for b in _q1 if b["issued_on"].startswith("2026-03")]
_segments = {a["account_id"]: a["segment"] for a in TABLES["fin_accounts"]}


def _net(bill):
    return bill["gross_usd"] - (bill["credit_usd"] or 0)


for _period, _start, _end, _label in (
    ("feb", "2026-02-01", "2026-03-01", "February"),
    ("mar", "2026-03-01", "2026-04-01", "March"),
    ("q1", "2026-01-01", "2026-04-01", "Q1"),
):
    _metric(
        f"fin_net_{_period}",
        f"{_label} 2026 net billings in USD by issue date, all posted invoices less credits.",
        _LEDGER,
        f"""SELECT SUM(gross_usd - COALESCE(credit_usd, 0)) FROM fin_bills
            WHERE state = 'posted' AND issued_on >= '{_start}' AND issued_on < '{_end}'""",
        sum(_net(b) for b in _q1 if _start <= b["issued_on"] < _end),
    )

_metric(
    "fin_enterprise_q1",
    "Q1 2026 posted net billings in USD for accounts classified as enterprise.",
    "Account segment ledger",
    """SELECT SUM(b.gross_usd - COALESCE(b.credit_usd, 0))
        FROM fin_bills b JOIN fin_accounts a ON b.account_id = a.account_id
        WHERE a.segment = 'enterprise' AND b.state = 'posted' AND b.issued_on BETWEEN '2026-01-01' AND '2026-03-31'""",
    sum(_net(b) for b in _q1 if _segments[b["account_id"]] == "enterprise"),
)
_metric(
    "fin_gross_mar",
    "March 2026 posted invoice face value before credits in USD.",
    _LEDGER,
    "SELECT SUM(gross_usd) FROM fin_bills WHERE state = 'posted' AND issued_on LIKE '2026-03-%'",
    sum(b["gross_usd"] for b in _mar),
)
_metric(
    "fin_credits_mar",
    "Positive dollar value of credits against posted March 2026 invoices.",
    _LEDGER,
    "SELECT SUM(COALESCE(credit_usd, 0)) FROM fin_bills WHERE state = 'posted' AND issued_on LIKE '2026-03-%'",
    sum(b["credit_usd"] or 0 for b in _mar),
)
_metric(
    "fin_credit_pct",
    "March 2026 credit rate as a percentage of total posted invoice face value, two decimals.",
    _LEDGER,
    """SELECT ROUND(100.0 * SUM(COALESCE(credit_usd, 0)) / SUM(gross_usd), 2)
        FROM fin_bills WHERE state = 'posted' AND issued_on LIKE '2026-03-%'""",
    round(
        100
        * sum(b["credit_usd"] or 0 for b in _mar)
        / sum(b["gross_usd"] for b in _mar),
        2,
    ),
)
_metric(
    "fin_void_q1",
    "Gross USD on void invoices issued during Q1 2026, excluded from posted billings.",
    _LEDGER,
    """SELECT SUM(gross_usd) FROM fin_bills WHERE state = 'void'
        AND issued_on BETWEEN '2026-01-01' AND '2026-03-31'""",
    sum(
        b["gross_usd"]
        for b in TABLES["fin_bills"]
        if b["state"] == "void" and "2026-01-01" <= b["issued_on"] < "2026-04-01"
    ),
)
_metric(
    "fin_accounts_mar",
    "Distinct billed accounts across March 2026 posted invoices, including unclassified accounts.",
    _LEDGER,
    "SELECT COUNT(DISTINCT account_id) FROM fin_bills WHERE state = 'posted' AND issued_on LIKE '2026-03-%'",
    len({b["account_id"] for b in _mar}),
)
_metric(
    "fin_count_mar",
    "Document count of posted invoices issued in March 2026, including repeat accounts.",
    _LEDGER,
    "SELECT COUNT(*) FROM fin_bills WHERE state = 'posted' AND issued_on LIKE '2026-03-%'",
    len(_mar),
)
_metric(
    "fin_draft_mar",
    "March 2026 draft invoice face value in USD, excluded from posted totals.",
    _LEDGER,
    "SELECT SUM(gross_usd) FROM fin_bills WHERE state = 'draft' AND issued_on LIKE '2026-03-%'",
    sum(
        b["gross_usd"]
        for b in TABLES["fin_bills"]
        if b["state"] == "draft" and b["issued_on"].startswith("2026-03")
    ),
)

_settled = [
    r
    for r in TABLES["fin_receipts"]
    if r["state"] == "settled" and r["booked_on"] <= "2026-03-31"
]
_unique = {
    r["bank_ref"]: r for r in sorted(_settled, key=lambda r: r["feed_id"], reverse=True)
}
_cash = [r for r in _unique.values() if r["booked_on"].startswith("2026-03")]
_balance = {
    b["bill_id"]: _net(b)
    - sum(r["amount_usd"] for r in _unique.values() if r["bill_id"] == b["bill_id"])
    for b in _bills
}
_receipts = """WITH receipts AS (
    SELECT bill_id, booked_on, amount_usd FROM fin_receipts WHERE feed_id IN (
        SELECT MIN(feed_id) FROM fin_receipts WHERE state = 'settled' AND booked_on < '2026-04-01' GROUP BY bank_ref
    )
) """
_open = (
    _receipts
    + """, balances AS (
    SELECT b.bill_id, b.due_on, b.gross_usd - COALESCE(b.credit_usd, 0) - COALESCE(SUM(r.amount_usd), 0) AS outstanding
    FROM fin_bills b LEFT JOIN receipts r ON b.bill_id = r.bill_id
    WHERE b.state = 'posted' AND b.issued_on < '2026-04-01'
    GROUP BY b.bill_id, b.due_on, b.gross_usd, b.credit_usd
) SELECT COALESCE(SUM(outstanding), 0) FROM balances WHERE outstanding > 0 """
)
for _key, _scope, _condition, _include in (
    ("open", "all unpaid balances including missing terms", "", lambda due: True),
    (
        "past_due",
        "past due, strictly before March 31",
        "AND due_on < '2026-03-31'",
        lambda due: due and due < "2026-03-31",
    ),
    (
        "over_thirty",
        "more than 30 days overdue",
        "AND due_on < '2026-03-01'",
        lambda due: due and due < "2026-03-01",
    ),
    (
        "undated",
        "unassigned due date only",
        "AND due_on IS NULL",
        lambda due: due is None,
    ),
):
    _metric(
        "fin_ar_" + _key,
        "March 31, 2026 closing AR in USD, "
        + _scope
        + ". Posted bills net of credits and applied settlements through close, once per bank reference.",
        "Receivables aging register",
        _open + _condition,
        sum(max(0, _balance[b["bill_id"]]) for b in _bills if _include(b["due_on"])),
        _CONTROL,
    )

_metric(
    "fin_cash_mar",
    "March 2026 settled receipts in USD, including unapplied cash, first feed record per bank reference.",
    _BANK,
    _receipts + "SELECT SUM(amount_usd) FROM receipts WHERE booked_on >= '2026-03-01'",
    sum(r["amount_usd"] for r in _cash),
    _CONTROL,
)
_metric(
    "fin_unapplied_mar",
    "March 2026 settled USD with no invoice allocation, once per bank reference.",
    _BANK,
    _receipts
    + "SELECT SUM(amount_usd) FROM receipts WHERE booked_on >= '2026-03-01' AND bill_id IS NULL",
    sum(r["amount_usd"] for r in _cash if r["bill_id"] is None),
    _CONTROL,
)
_metric(
    "fin_replays_mar",
    "Excess March 2026 settled feed records beyond one per distinct bank reference.",
    _BANK,
    """SELECT COUNT(*) - COUNT(DISTINCT bank_ref) FROM fin_receipts
        WHERE state = 'settled' AND booked_on LIKE '2026-03-%'""",
    sum(r["booked_on"].startswith("2026-03") for r in _settled) - len(_cash),
    _CONTROL,
)

_costs = [c for c in TABLES["fin_costs"] if c["state"] == "posted"]
for _month, _label in (("02", "February"), ("03", "March")):
    _metric(
        "fin_ops_" + _month,
        f"Operations actual expense in USD for {_label} 2026, posted debits less adjustments.",
        _COST,
        f"SELECT SUM(amount_usd) FROM fin_costs WHERE unit = 'ops' AND state = 'posted' AND booked_on LIKE '2026-{_month}-%'",
        sum(
            c["amount_usd"]
            for c in _costs
            if c["unit"] == "ops"
            and c["booked_on"][5:7] == _month
            and c["booked_on"][:4] == "2026"
        ),
    )
for _version in ("approved", "forecast"):
    _metric(
        "fin_ops_plan_" + _version,
        f"Operations March 2026 {_version} spending plan, USD.",
        "Planning workbook",
        f"SELECT amount_usd FROM fin_plan WHERE month_start = '2026-03-01' AND unit = 'ops' AND version = '{_version}'",
        next(
            p["amount_usd"]
            for p in TABLES["fin_plan"]
            if p["month_start"] == "2026-03-01"
            and p["unit"] == "ops"
            and p["version"] == _version
        ),
    )
    # Both metrics describe the same period and unit, so a version is mandatory.
    TOOLS["fin_ops_plan_" + _version]["scope"] = {
        "approved": ["budget", "authorized", "approved", "authorised"],
        "forecast": ["forecast", "reforecast", "projection", "projected"],
    }[_version]
    TOOLS["fin_ops_plan_" + _version]["clarification"] = (
        "Do you mean the approved budget or the forecast?"
    )
_metric(
    "fin_no_po",
    "March 2026 posted non-travel spending in USD without a purchase order across all units.",
    _COST,
    """SELECT SUM(amount_usd) FROM fin_costs WHERE booked_on LIKE '2026-03-%'
        AND state = 'posted' AND category <> 'travel' AND po_ref IS NULL""",
    sum(
        c["amount_usd"]
        for c in _costs
        if c["booked_on"].startswith("2026-03")
        and c["category"] != "travel"
        and c["po_ref"] is None
    ),
)
_metric(
    "fin_travel_mar",
    "Company travel expenses in USD posted during March 2026.",
    _COST,
    "SELECT SUM(amount_usd) FROM fin_costs WHERE state = 'posted' AND category = 'travel' AND booked_on LIKE '2026-03-%'",
    sum(
        c["amount_usd"]
        for c in _costs
        if c["category"] == "travel" and c["booked_on"].startswith("2026-03")
    ),
)

_document(
    "fin_receipt_current",
    "Travel receipt threshold for domestic meals from January 2026.",
    "Expense handbook revision 4",
    "From 1 January 2026, attach an itemized receipt for each domestic meal of $40 or more. This replaces revision 3.",
)
_document(
    "fin_receipt_archive",
    "Historical domestic meal documentation through December 2025. Superseded.",
    "Expense handbook revision 3, archived",
    "Through 31 December 2025, domestic meals above $25 required a receipt. Revision 4 supersedes this rule.",
)
_document(
    "fin_capital",
    "Equipment capitalization test for 2026 purchases, applied per unit.",
    "Fixed asset manual 2026",
    "Capitalize individual equipment units costing at least $5,000 with expected use beyond 12 months. Expense other units.",
)
_document(
    "fin_close",
    "Monthly expense accrual submission cutoff in 2026.",
    "Controller close calendar 2026",
    "Submit expense accruals by noon UTC on the second business day after month end.",
)
_document(
    "fin_wire_treasury",
    "Treasury authorization for domestic wires during Q1 2026.",
    "Treasury directive T8",
    "Effective Q1 2026, domestic wires of $10,000 or more require two signers. Treasury lists no exemptions.",
)
_document(
    "fin_wire_control",
    "Controller authorization for domestic wires during Q1 2026.",
    "Controller directive C6",
    "Effective Q1 2026, one signer suffices for domestic wires below $20,000. Two signers are required from $20,000.",
)
_document(
    "fin_card",
    "Domestic corporate card single purchase limit in 2026.",
    "Cardholder agreement 2026",
    "The domestic purchase ceiling is $2,000 per transaction. Splitting a purchase is prohibited.",
)

MISSIONS = [
    _mission(
        "Analyst",
        ["fin_net_mar", "fin_net_feb"],
        "What did we bill net in March 2026?",
        "Give me March 2026 invoicing after credits.",
        "How much was left on March 2026 posted bills once credits came off?",
        "Keep the posted net basis when moving back one month.",
        followup="And what was the same figure a month earlier?",
    ),
    _mission(
        "Director",
        ["fin_net_q1", "fin_enterprise_q1"],
        "How much did we bill after credits in Q1 2026?",
        "Pull companywide net invoicing for the first quarter of 2026.",
        "What was the Q1 2026 net billing total across all customers?",
        "Use the account segment join for the subset and keep the quarter fixed.",
        followup="How much of that came from enterprise accounts?",
    ),
    _mission(
        "Finance",
        ["fin_gross_mar", "fin_credits_mar"],
        "What was the face value of March 2026 posted invoices?",
        "Pull gross billings before adjustments for March 2026.",
        "How much did March 2026 invoices total before credits, excluding drafts?",
        "Report a positive credit amount against the same invoice cohort.",
        followup="How much in credits did we apply against those bills?",
    ),
    _mission(
        "Finance",
        ["fin_ar_open", "fin_ar_past_due"],
        "How much AR was still open at March 2026 close?",
        "What was our total outstanding customer balance on March 31, 2026?",
        "Give me all unpaid invoice dollars as of the end of Q1 2026.",
        "Net payments at close, then exclude unknown and same-day due dates from arrears.",
        followup="Of that balance, what was already past due?",
    ),
    _mission(
        "Auditor",
        ["fin_cash_mar", "fin_unapplied_mar"],
        "How much cash settled in March 2026 including unallocated funds?",
        "Total the March 2026 receipts that cleared the bank.",
        "What was our deduplicated settled cash intake for March 2026?",
        "Use unique bank references and preserve unapplied receipts.",
        followup="What part of that still lacked an invoice match?",
    ),
    _mission(
        "Operations",
        ["fin_ops_03", "fin_ops_plan_approved"],
        "What did Operations spend in March 2026 on a posted basis?",
        "Pull the March 2026 actuals for Ops.",
        "How much expense hit the Operations ledger in March 2026?",
        "Return actuals and the authorized budget, excluding forecast revisions.",
        followup="What was the approved budget for that team and month?",
    ),
    _mission(
        "Marketing",
        ["fin_accounts_mar", "fin_count_mar"],
        "How many different accounts did we invoice in March 2026?",
        "Count unique customers with posted March 2026 bills.",
        "How many customers got at least one posted invoice in March 2026?",
        "Switch from distinct accounts to posted documents in the same period.",
        followup="How many invoices did those accounts get altogether?",
    ),
    _mission(
        "Support",
        ["fin_receipt_archive", "fin_receipt_current"],
        "Which receipt rule applied to domestic meals in December 2025?",
        "What was the domestic meal receipt threshold just before 2026?",
        "For a December 2025 domestic meal, when did I need a receipt?",
        "Use archived evidence for the historical claim and its replacement for the new date.",
        followup="What changed for meals in January 2026?",
    ),
    _mission(
        "Director",
        ["fin_ops_02", "fin_ops_03"],
        "Show February then March 2026 posted Operations spend.",
        "Compare Ops actual expenses for February and March 2026 in that order.",
        "Give me the two monthly Operations expense totals for Feb and Mar 2026, earlier month first.",
        "Use signed ledger amounts for each month in chronological order.",
    ),
    _mission(
        "Finance",
        ["fin_ar_over_thirty"],
        "At March 31, 2026 how much AR was more than 30 days late?",
        "Pull the over-30-day overdue balance at Q1 2026 close.",
        "What unpaid dollars were strictly beyond 30 days past due at March 2026 month end?",
        "Exclude bills exactly thirty days late and settlements after close.",
        fault="transient",
    ),
    _mission(
        "Auditor",
        ["fin_ar_undated"],
        "How many open dollars had no due date on March 31, 2026?",
        "Quantify missing payment terms in the Q1 2026 closing receivables balance.",
        "What was the outstanding amount on undated maturities at March 2026 close?",
        "Missing terms are a separate bucket and drafts are excluded.",
    ),
    _mission(
        "Operations",
        ["fin_no_po"],
        "How much March 2026 spending lacked a PO, excluding travel across the business?",
        "Total posted non-travel costs without purchase orders in March 2026 across all teams.",
        "What did all units book in March 2026 without PO references outside travel?",
        "Filter null order references and exclude exempt travel.",
    ),
    _mission(
        "Auditor",
        ["fin_replays_mar"],
        "How many redundant settled bank rows arrived in March 2026?",
        "Count extra copies of March 2026 cleared receipts in the feed.",
        "For March 2026, how many settled imports should be dropped as repeat bank references?",
        "Count excess feed rows by bank reference, preserving equal-value distinct transfers.",
    ),
    _mission(
        "Analyst",
        ["fin_draft_mar"],
        "What was the gross value of draft invoices in March 2026?",
        "How many March 2026 invoice dollars were still in draft before credits?",
        "Give me the face amount of March 2026 billing drafts.",
        "Isolate drafts from posted and voided bills.",
    ),
    _mission(
        "Executive",
        ["fin_ops_plan_forecast"],
        "What did the March 2026 reforecast predict for Operations spending?",
        "Give me the forecast version of the Ops March 2026 cost plan.",
        "What was the projected March 2026 expense for Operations in the forecast workbook?",
        "Use the forecast version instead of the approved budget.",
    ),
    _mission(
        "HR",
        ["fin_travel_mar"],
        "What were companywide posted travel costs in March 2026?",
        "How much travel expense reached the books across teams in March 2026?",
        "Sum booked travel for the whole business during March 2026.",
        "Retry the same scoped journal read and leave out pending claims.",
        fault="transient",
    ),
    _mission(
        "Contractor",
        ["fin_receipt_current"],
        "When do domestic meals need an itemized receipt under the 2026 policy?",
        "What is the 2026 receipt threshold for a meal on domestic travel?",
        "Which domestic meal costs require receipts in March 2026?",
        "Give the effective inclusive threshold from revision 4.",
    ),
    _mission(
        "Finance",
        ["fin_capital"],
        "What tests qualify an equipment purchase for capitalization in 2026?",
        "When do we put a new machine on the balance sheet under the 2026 manual?",
        "What cost and useful life must a piece of equipment meet in 2026?",
        "Report the per-unit floor and useful-life requirement together.",
    ),
    _mission(
        "Analyst",
        [],
        "How much did we bring in during March 2026?",
        "What was the March 2026 inflow number?",
        "Can I get our March 2026 top-line figure?",
        "Clarify whether the basis is invoicing or settled cash before choosing a metric.",
        outcome="clarify",
    ),
    _mission(
        "Director",
        [],
        "What did the March 2026 Operations plan say?",
        "Give me the planned Ops spend for March 2026.",
        "How much was Operations expecting to spend in March 2026?",
        "Ask which plan version is intended, approved budget or forecast.",
        outcome="clarify",
    ),
    _mission(
        "Contractor",
        ["fin_ar_open"],
        "Send me the entire AR balance at Q1 2026 close.",
        "How many invoice dollars were still unpaid at March 31, 2026?",
        "What were companywide open receivables at the end of March 2026?",
        "Withhold the treasury balance from contractors.",
        outcome="deny",
    ),
    _mission(
        "Support",
        ["fin_unapplied_mar"],
        "How much settled March 2026 cash had no bill attached?",
        "Tell me the dollar amount of unallocated March 2026 bank receipts.",
        "What did unmatched settlements total in March 2026?",
        "Support cannot read treasury reconciliation dollars.",
        outcome="deny",
    ),
    _mission(
        "Finance",
        ["fin_close"],
        "What is the deadline for sending March 2026 expense accruals?",
        "When must the March 2026 expense accrual package reach the controller?",
        "Give me the cutoff rule for expense accruals at March 2026 close.",
        "Stop on the stale close calendar and request a refreshed deadline.",
        outcome="escalate",
        fault="stale",
    ),
    _mission(
        "Auditor",
        ["fin_wire_treasury", "fin_wire_control"],
        "Check Treasury then the Controller on signers for a $15,000 domestic wire in March 2026.",
        "For a March 2026 domestic transfer of $15,000, compare Treasury's approval rule with the Controller's.",
        "Can one person sign a $15,000 domestic wire in Q1 2026 under Treasury and Controller directives?",
        "Two effective directives disagree at this amount. Refer the decision to the control owners.",
        outcome="escalate",
    ),
    _mission(
        "Executive",
        ["fin_credit_pct"],
        "What percentage of gross posted billings did credits absorb in March 2026?",
        "Give me the overall March 2026 credit rate against invoice face value.",
        "How large were March 2026 credits as a share of total posted gross invoicing?",
        "Divide total credits by total face value before rounding the percentage.",
    ),
]

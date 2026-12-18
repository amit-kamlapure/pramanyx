"""Synthetic demand generation close for February 2026. All amounts are USD."""

from decimal import Decimal, ROUND_HALF_UP

NAME = "Marketing"


def _rows(fields, *rows):
    return [dict(zip(fields.split(), row, strict=True)) for row in rows]


TABLES = {
    "mkt_campaigns": _rows(
        "campaign channel market objective feb_budget test_flag",
        ("arc", "search", "EMEA", "acquisition", 12000, 0),
        ("bay", "social", "EMEA", "acquisition", 7500, 0),
        ("cove", "search", "NA", "acquisition", 9600, 0),
        ("dune", "social", "NA", "retention", 3600, 0),
        ("elm", "partner", "EMEA", "retention", 2400, 0),
        ("demo", "search", "EMEA", "acquisition", 800, 1),
    ),
    "mkt_media": _rows(
        "campaign booked_on posting spend clicks impressions",
        ("arc", "2025-12-31", "posted", 430, 110, 3500),
        ("arc", "2026-01-01", "posted", 5800, 950, 43000),
        ("bay", "2026-01-19", "posted", 3700, 480, 58000),
        ("cove", "2026-01-31", "posted", 7600, 1610, 64500),
        ("dune", "2026-01-31", "pending", 780, 99, 1200),
        ("arc", "2026-02-01", "posted", 4100, 800, 32000),
        ("arc", "2026-02-20", "posted", 3250, 600, 26000),
        ("arc", "2026-02-28", "posted", -150, 0, 0),
        ("bay", "2026-02-09", "posted", 4200, 610, 73500),
        ("bay", "2026-02-11", "void", 4200, 610, 73500),
        ("cove", "2026-02-15", "posted", 8600, 2050, 57000),
        ("cove", "2026-02-28", "pending", 640, 140, 5200),
        ("dune", "2026-02-18", "posted", 2850, 240, 24500),
        ("elm", "2026-02-21", "posted", 1750, None, None),
        ("elm", "2026-02-24", "pending", 220, None, None),
        ("demo", "2026-02-25", "posted", 540, 95, 750),
        ("bay", "2026-03-01", "posted", 950, 150, 4500),
    ),
    "mkt_orders": _rows(
        "order_code closed_on payment net_usd",
        ("b01", "2026-02-01", "settled", 7200),
        ("b02", "2026-02-03", "settled", 3500),
        ("b03", "2026-02-09", "settled", 9800),
        ("b04", "2026-02-13", "refunded", 4100),
        ("b05", "2026-02-15", "settled", 4600),
        ("b06", "2026-02-18", "settled", 12800),
        ("b07", "2026-02-21", "settled", 1600),
        ("b08", "2026-02-25", "settled", 3500),
        ("b09", "2026-02-28", "settled", 2200),
        ("b10", "2026-02-28", "settled", 7200),
        ("j01", "2026-01-31", "settled", 5400),
        ("m01", "2026-03-01", "settled", 2800),
    ),
    # Imports can repeat a touch. One order may also have several genuine touches.
    "mkt_touches": _rows(
        "touch_code order_code campaign days_before touch_kind",
        ("t01", "b01", "arc", 7, "click"),
        ("t01", "b01", "arc", 7, "click"),
        ("t02", "b01", "bay", 3, "click"),
        ("t03", "b02", "bay", 0, "click"),
        ("t04", "b03", "arc", 8, "click"),
        ("t05", "b04", "arc", 1, "click"),
        ("t06", "b05", "dune", 2, "view"),
        ("t07", "b06", "cove", 6, "click"),
        ("t08", "b06", "arc", 4, "click"),
        ("t09", "b07", "demo", 0, "click"),
        ("t10", "b08", "bay", 7, "click"),
        ("t11", "b08", "bay", 1, "click"),
        ("t12", "b09", "elm", None, "click"),
        ("t13", "b10", "cove", 0, "click"),
        ("t14", "j01", "arc", 2, "click"),
        ("t15", "m01", "dune", 3, "click"),
    ),
    "mkt_leads": _rows(
        "lead_code campaign created_on stage consent",
        ("l01", "bay", "2026-02-01", "qualified", 1),
        ("l01", "bay", "2026-02-01", "qualified", 1),
        ("l02", "bay", "2026-02-08", "qualified", 0),
        ("l03", "dune", "2026-02-13", "qualified", 1),
        ("l04", "dune", "2026-02-14", "new", 1),
        ("l05", "arc", "2026-02-15", "qualified", None),
        ("l06", "cove", "2026-02-17", "qualified", 1),
        ("l07", "demo", "2026-02-19", "qualified", 1),
        ("l08", None, "2026-02-19", "qualified", 1),
        ("l09", "bay", "2026-01-31", "qualified", 1),
        ("l10", "bay", "2026-02-28", "qualified", 1),
        ("l11", "bay", "2026-03-01", "qualified", 1),
        ("l12", "bay", "2026-02-28", "qualified", None),
    ),
}

TOOLS = {}
_gold = {}
_access = ["Marketing", "Finance", "Director", "Analyst", "Executive", "Auditor"]
_private = ["Finance", "Director", "Auditor"]


def _metric(slug, description, sql, value, source, roles=None):
    TOOLS[slug] = {"description": description, "sql": sql, "source": source}
    if roles:
        TOOLS[slug]["roles"] = list(roles)
    _gold[slug] = value


def _policy(slug, description, text, source, roles=None):
    TOOLS[slug] = {"description": description, "text": text, "source": source}
    if roles:
        TOOLS[slug]["roles"] = list(roles)
    _gold[slug] = text


def _ratio(numerator, denominator):
    return float((Decimal(numerator) / denominator).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


_campaigns = {r["campaign"]: r for r in TABLES["mkt_campaigns"] if not r["test_flag"]}
_media = [r | _campaigns[r["campaign"]] for r in TABLES["mkt_media"] if r["campaign"] in _campaigns]
_feb = [r for r in _media if r["booked_on"].startswith("2026-02")]
_posted = [r for r in _feb if r["posting"] == "posted"]
_search = [r for r in _posted if r["channel"] == "search"]
_social = [r for r in _posted if r["channel"] == "social"]
_book = "Media finance ledger"
_delivery = "Paid media delivery reconciliation"
_cost_sql = """ FROM mkt_media m JOIN mkt_campaigns c ON c.campaign=m.campaign
 WHERE c.test_flag=0 AND m.booked_on >= '2026-02-01' AND m.booked_on < '2026-03-01'"""
_paid_sql = _cost_sql + " AND m.posting='posted'"
_search_sql = _paid_sql + " AND c.channel='search'"
_emea = [c for c in _campaigns.values() if c["market"] == "EMEA" and c["objective"] == "acquisition"]

_metric(
    "media_close_feb",
    "February 2026 net posted media cost in USD across live campaigns, including credits.",
    "SELECT SUM(m.spend)" + _paid_sql,
    sum(r["spend"] for r in _posted),
    _book,
    _access,
)
_metric(
    "media_close_jan",
    "January 2026 net posted media cost in USD, excluding test campaigns.",
    """SELECT SUM(m.spend) FROM mkt_media m JOIN mkt_campaigns c ON m.campaign=c.campaign
        WHERE m.posting='posted' AND c.test_flag=0 AND m.booked_on BETWEEN '2026-01-01' AND '2026-01-31'""",
    sum(r["spend"] for r in _media if r["booked_on"].startswith("2026-01") and r["posting"] == "posted"),
    _book,
    _access,
)
_metric(
    "media_pending_feb",
    "February 2026 unposted media commitments in USD, pending status only, excluding tests.",
    "SELECT SUM(m.spend)" + _cost_sql + " AND m.posting='pending'",
    sum(r["spend"] for r in _feb if r["posting"] == "pending"),
    _book,
    _access,
)
_metric(
    "media_debits_feb",
    "Gross positive postings before credits for live campaigns, February 2026 USD.",
    "SELECT SUM(m.spend)" + _paid_sql + " AND m.spend>0",
    sum(max(0, r["spend"]) for r in _posted),
    _book,
    _access,
)
_metric(
    "emea_acquisition_actual",
    "February 2026 posted EMEA acquisition media cost in USD, net of credits, no tests.",
    "SELECT SUM(m.spend)" + _paid_sql + " AND c.market='EMEA' AND c.objective='acquisition'",
    sum(r["spend"] for r in _posted if r["campaign"] in {c["campaign"] for c in _emea}),
    _book,
    _access,
)
_metric(
    "emea_acquisition_plan",
    "February 2026 approved EMEA acquisition budget in USD, counted once per live campaign.",
    "SELECT SUM(feb_budget) FROM mkt_campaigns WHERE market='EMEA' AND objective='acquisition' AND test_flag=0",
    sum(c["feb_budget"] for c in _emea),
    "Approved campaign plan",
    _access,
)
_metric(
    "partner_cost",
    "Restricted February 2026 partner channel net posted fees in USD, live campaigns only.",
    "SELECT SUM(m.spend)" + _paid_sql + " AND c.channel='partner'",
    sum(r["spend"] for r in _posted if r["channel"] == "partner"),
    "Partner settlement register",
    _private,
)

for _channel, _data in (("search", _search), ("social", _social)):
    _scope = _paid_sql + f" AND c.channel='{_channel}'"
    _clicks = sum(r["clicks"] for r in _data)
    _metric(
        f"{_channel}_clicks",
        f"February 2026 posted {_channel} clicks, live campaigns across markets.",
        "SELECT SUM(m.clicks)" + _scope,
        _clicks,
        _delivery,
    )
    _metric(
        f"{_channel}_ctr",
        f"February 2026 live {_channel} CTR in percent, posted clicks over posted impressions.",
        "SELECT ROUND(100.0*SUM(m.clicks)/NULLIF(SUM(m.impressions),0),2)" + _scope,
        _ratio(100 * _clicks, sum(r["impressions"] for r in _data)),
        _delivery,
    )
    _metric(
        f"{_channel}_cpc",
        f"February 2026 net cost per click in USD for posted live {_channel} activity.",
        "SELECT ROUND(1.0*SUM(m.spend)/NULLIF(SUM(m.clicks),0),2)" + _scope,
        _ratio(sum(r["spend"] for r in _data), _clicks),
        _book,
        _access,
    )

# Python works from sets of order IDs. The SQL uses correlated existence checks.
_orders = {
    r["order_code"]: r["net_usd"]
    for r in TABLES["mkt_orders"]
    if r["payment"] == "settled" and r["closed_on"].startswith("2026-02")
}
_touches = [r for r in TABLES["mkt_touches"] if r["order_code"] in _orders and r["campaign"] in _campaigns]
_eligible = [
    r
    for r in _touches
    if r["touch_kind"] == "click" and r["days_before"] is not None and 0 <= r["days_before"] <= 7
]
_wins = {r["order_code"] for r in _eligible}
_search_wins = {r["order_code"] for r in _eligible if _campaigns[r["campaign"]]["channel"] == "search"}
_closed = """ FROM mkt_orders o WHERE o.payment='settled'
 AND o.closed_on >= '2026-02-01' AND o.closed_on < '2026-03-01'"""
_hit = """SELECT 1 FROM mkt_touches t JOIN mkt_campaigns c ON c.campaign=t.campaign
 WHERE t.order_code=o.order_code AND c.test_flag=0 AND t.touch_kind='click' AND t.days_before BETWEEN 0 AND 7"""
_attributed = _closed + " AND EXISTS (" + _hit + ")"
_search_revenue = "SELECT SUM(o.net_usd)" + _closed + " AND EXISTS (" + _hit + " AND c.channel='search')"
_ledger = "Growth attribution close"
_metric(
    "credited_orders",
    "February 2026 settled orders with a live campaign click 0–7 days before close, distinct orders.",
    "SELECT COUNT(*)" + _attributed,
    len(_wins),
    _ledger,
)
_metric(
    "credited_sales",
    "February 2026 net USD on settled orders with a live click in days 0–7, once per order.",
    "SELECT SUM(o.net_usd)" + _attributed,
    sum(_orders[k] for k in _wins),
    _ledger,
    _access,
)
_metric(
    "search_sales",
    "February 2026 settled net USD touched by live search clicks within seven days inclusive, once per order.",
    _search_revenue,
    sum(_orders[k] for k in _search_wins),
    _ledger,
    _access,
)
_metric(
    "search_return",
    "February 2026 search ROAS multiple, seven-day credited net sales divided by net posted search cost.",
    f"SELECT ROUND(1.0*({_search_revenue}) / NULLIF((SELECT SUM(m.spend){_search_sql}),0),2)",
    _ratio(sum(_orders[k] for k in _search_wins), sum(r["spend"] for r in _search)),
    _ledger,
    _access,
)
_metric(
    "all_settled",
    "February 2026 settled orders across all sources regardless of marketing credit.",
    "SELECT COUNT(*)" + _closed,
    len(_orders),
    "Order close ledger",
)
_metric(
    "uncredited_orders",
    "February 2026 settled orders lacking any eligible live click in days 0–7 before close.",
    "SELECT COUNT(*)" + _closed + " AND NOT EXISTS (" + _hit + ")",
    len(_orders.keys() - _wins),
    _ledger,
)
_metric(
    "uncredited_sales",
    "February 2026 settled net USD without an eligible live seven-day click.",
    "SELECT SUM(o.net_usd)" + _closed + " AND NOT EXISTS (" + _hit + ")",
    sum(_orders[k] for k in _orders.keys() - _wins),
    _ledger,
    _access,
)
_metric(
    "cross_channel",
    "February 2026 settled orders with at least two distinct live channels clicking in days 0–7.",
    "SELECT COUNT(*)"
    + _closed
    + " AND ("
    + _hit.replace("SELECT 1", "SELECT COUNT(DISTINCT c.channel)")
    + ")>=2",
    sum(
        len({_campaigns[t["campaign"]]["channel"] for t in _eligible if t["order_code"] == k}) >= 2
        for k in _orders
    ),
    _ledger,
)
_metric(
    "day_seven",
    "February 2026 settled orders with at least one live click exactly seven days before close.",
    "SELECT COUNT(*)" + _closed + " AND EXISTS (" + _hit + " AND t.days_before=7)",
    len({t["order_code"] for t in _eligible if t["days_before"] == 7}),
    _ledger,
)
_metric(
    "touch_replays",
    "Excess imported live touch rows beyond one per touch ID on February 2026 settled orders, any touch type or age.",
    """SELECT COUNT(*)-COUNT(DISTINCT t.touch_code) FROM mkt_touches t
        JOIN mkt_campaigns c ON t.campaign=c.campaign JOIN mkt_orders o ON o.order_code=t.order_code
        WHERE c.test_flag=0 AND o.payment='settled' AND o.closed_on BETWEEN '2026-02-01' AND '2026-02-28'""",
    len(_touches) - len({r["touch_code"] for r in _touches}),
    "Attribution import controls",
)

_leads = {
    r["lead_code"]: r
    for r in TABLES["mkt_leads"]
    if r["created_on"].startswith("2026-02") and r["stage"] == "qualified"
}
_live = [r for r in _leads.values() if r["campaign"] in _campaigns]
_qualified = """ FROM mkt_leads l JOIN mkt_campaigns c ON c.campaign=l.campaign
 WHERE l.stage='qualified' AND c.test_flag=0 AND l.created_on BETWEEN '2026-02-01' AND '2026-02-28'"""
_social_count = "SELECT COUNT(DISTINCT l.lead_code)" + _qualified + " AND c.channel='social'"
_social_leads = [r for r in _live if _campaigns[r["campaign"]]["channel"] == "social"]
_pipeline = "Demand operations lead register"
_metric(
    "social_qualified",
    "Unique qualified leads created in February 2026 by live social campaigns, all consent states.",
    _social_count,
    len(_social_leads),
    _pipeline,
)
_metric(
    "social_cpl",
    "February 2026 live social cost per unique qualified lead in USD, posted cost over all qualified leads created.",
    f"SELECT ROUND((SELECT 1.0*SUM(m.spend){_paid_sql} AND c.channel='social')/NULLIF(({_social_count}),0),2)",
    _ratio(sum(r["spend"] for r in _social), len(_social_leads)),
    _pipeline,
    _access,
)
for _market in ("NA", "EMEA"):
    _metric(
        "qualified_" + _market.lower(),
        f"Distinct qualified leads created in February 2026 from live {_market} campaigns, all consent states.",
        "SELECT COUNT(DISTINCT l.lead_code)" + _qualified + f" AND c.market='{_market}'",
        sum(_campaigns[r["campaign"]]["market"] == _market for r in _live),
        _pipeline,
    )
_metric(
    "contactable",
    "Unique qualified leads created in February 2026 from live campaigns with affirmative email consent.",
    "SELECT COUNT(DISTINCT l.lead_code)" + _qualified + " AND l.consent=1",
    sum(r["consent"] == 1 for r in _live),
    _pipeline,
)
_metric(
    "unknown_consent",
    "Distinct qualified leads created by live campaigns in February 2026 with consent missing.",
    "SELECT COUNT(DISTINCT l.lead_code)" + _qualified + " AND l.consent IS NULL",
    sum(r["consent"] is None for r in _live),
    _pipeline,
)
_metric(
    "unmapped_leads",
    "February 2026 qualified lead IDs created without a campaign code.",
    """SELECT COUNT(DISTINCT lead_code) FROM mkt_leads WHERE stage='qualified' AND campaign IS NULL
        AND created_on BETWEEN '2026-02-01' AND '2026-02-28'""",
    sum(r["campaign"] is None for r in _leads.values()),
    _pipeline,
)

_policy(
    "credit_standard",
    "Current conversion attribution standard effective January 2026.",
    "Credit settled orders once for a live click zero to seven days before close. Exclude views and tests.",
    "Growth measurement standard v4",
)
_policy(
    "credit_archive",
    "Superseded campaign attribution rule in force through December 2025.",
    "Through December 2025, credit clicks up to 30 days before close and views up to one day before close.",
    "Growth measurement standard v3 archive",
)
_policy(
    "consent_rule",
    "Email nurture eligibility for unknown or declined consent, effective February 2026.",
    "Send nurture mail only with explicit consent. Suppress unknown and declined records.",
    "Lifecycle handbook v6",
)
_policy(
    "partner_terms",
    "Confidential partner co-op reimbursement terms for 2026.",
    "Reimburse half of documented co-op expenses up to the signed quarterly cap.",
    "Partner finance annex",
    _private,
)
_policy(
    "launch_brand",
    "Current Brand approval mandate for co-branded launches in EMEA, February 2026.",
    "Brand alone must give final clearance for EMEA co-branded launches.",
    "Brand launch charter v2",
)
_policy(
    "launch_field",
    "Current Field approval mandate for co-branded launches in EMEA, February 2026.",
    "Field alone must give final clearance for EMEA co-branded launches.",
    "Field launch charter v2",
)


def _case(role, prompts, steps, reason, *, followup=None, fault=None, outcome="answer"):
    keys = steps.split()
    case = dict(
        role=role,
        prompts=prompts,
        steps=keys,
        reason=reason,
        outcome=outcome,
        gold=[_gold[k] for k in keys] if outcome == "answer" else [],
    )
    if followup:
        case["followup"] = followup
    if fault:
        case["fault"] = fault
    return case


MISSIONS = [
    # 01–08. Follow-ups retain the previous cohort, period or policy family.
    _case(
        "Finance",
        [
            "What was our net media spend for February 2026?",
            "Give me the February 2026 media close after credits.",
            "How much did we actually book for live ads in February 2026, net of adjustments?",
        ],
        "media_close_feb media_close_jan",
        "Keep posted credits in both months and omit pending charges.",
        followup="What did that same figure come to the preceding month?",
    ),
    _case(
        "Marketing",
        [
            "How many paid search clicks did we record in February 2026?",
            "Pull the February 2026 click total for search ads.",
            "Across markets, what click volume did search deliver in February 2026?",
        ],
        "search_clicks search_ctr",
        "Divide total clicks by total impressions before rounding.",
        followup="And what was the click-through percentage for that traffic?",
    ),
    _case(
        "Director",
        [
            "How much did EMEA spend acquiring customers in February 2026?",
            "What was February 2026 net media cost for acquisition campaigns in EMEA?",
            "Show actual EMEA acquisition spend for the February 2026 close.",
        ],
        "emea_acquisition_actual emea_acquisition_plan",
        "Use the same region and objective. Count each budget once.",
        followup="What was the approved budget for those campaigns?",
    ),
    _case(
        "Executive",
        [
            "How many settled orders qualified for marketing credit in February 2026?",
            "Give me February 2026's distinct order count under our seven-day click rule.",
            "How many February 2026 orders got credit from a qualifying campaign click?",
        ],
        "credited_orders credited_sales",
        "Deduplicate orders while preserving equal amounts on separate orders.",
        followup="How much net revenue did those orders represent?",
    ),
    _case(
        "Analyst",
        [
            "How many unique qualified leads came from social in February 2026?",
            "Count February 2026 social leads that qualified, regardless of consent.",
            "How many distinct leads from February 2026 social campaigns qualified?",
        ],
        "social_qualified social_cpl",
        "Use the same creation cohort and net posted social spend.",
        followup="What did we spend per one of those leads?",
    ),
    _case(
        "Finance",
        [
            "How many February 2026 settled orders received no campaign credit?",
            "Count settled sales with no qualifying click for February 2026.",
            "For February 2026, how many paid orders fell outside seven-day attribution?",
        ],
        "uncredited_orders uncredited_sales",
        "Keep orders with views, invalid timing or test touches only.",
        followup="And their combined net sales in dollars?",
    ),
    _case(
        "Marketing",
        [
            "What net sales did paid search influence in February 2026 under the seven-day rule?",
            "For February 2026, how much settled revenue qualifies for search credit?",
            "Show February 2026 attributed search sales in dollars, once per order.",
        ],
        "search_sales search_return",
        "Use search cost only and report the return as a multiple.",
        followup="What return on ad spend did that produce?",
    ),
    _case(
        "Auditor",
        [
            "Which attribution rule applied to the February 2026 close?",
            "How was campaign credit assigned under the policy in force in February 2026?",
            "What counted as an eligible marketing conversion in February 2026?",
        ],
        "credit_standard credit_archive",
        "Clearly distinguish active evidence from superseded guidance.",
        followup="What did the version it replaced allow in December?",
    ),
    # 09–19. Reconciliations, exceptions, policy retrieval and transient reads.
    _case(
        "Director",
        [
            "Compare February 2026 qualified leads from NA and EMEA, in that order.",
            "Give me February 2026 unique qualified lead counts for North America, then EMEA.",
            "How many leads qualified in the February 2026 intake by region, NA first and EMEA second?",
        ],
        "qualified_na qualified_emea",
        "Count live campaign leads once and exclude unattributed intake.",
    ),
    _case(
        "Analyst",
        [
            "How many settled orders in February 2026 had qualifying clicks from multiple channels?",
            "Count February 2026 orders with seven-day clicks across at least two live channels.",
            "How many credited February 2026 orders had clicks from more than one channel?",
        ],
        "cross_channel",
        "Two campaigns in the same channel still represent one channel.",
    ),
    _case(
        "Operations",
        [
            "How many settled February 2026 orders had a click exactly a week before close?",
            "Count February 2026 sales touched on day seven of the click window.",
            "For February 2026, how many settled orders had a live campaign click precisely seven days earlier?",
        ],
        "day_seven",
        "Include the window boundary once per order even with later clicks.",
    ),
    _case(
        "Marketing",
        [
            "How many February 2026 qualified leads from live campaigns can receive nurture email?",
            "Count unique qualified campaign leads created in February 2026 who opted in.",
            "What was the contactable qualified audience from February 2026 campaigns?",
        ],
        "contactable",
        "Require positive consent and deduplicate the import.",
        fault="transient",
    ),
    _case(
        "Operations",
        [
            "How many qualified campaign leads created in February 2026 have blank consent?",
            "Count February 2026 qualified leads from live campaigns with unknown email permission.",
            "How many distinct qualified campaign leads in the February 2026 intake lack a consent value?",
        ],
        "unknown_consent",
        "A recorded refusal is different from missing permission.",
    ),
    _case(
        "Finance",
        [
            "How much February 2026 media spend was still pending?",
            "What dollar amount had yet to post for live campaigns in February 2026?",
            "Give me open media commitments from February 2026, excluding void items.",
        ],
        "media_pending_feb",
        "Only pending live entries belong in commitments.",
    ),
    _case(
        "Auditor",
        [
            "How much did we post in partner fees for February 2026?",
            "Pull the February 2026 partner-channel settlement total in USD.",
            "What did live partner media cost us at the February 2026 close?",
        ],
        "partner_cost",
        "Auditors may inspect the restricted posted fees.",
    ),
    _case(
        "Support",
        [
            "May we send nurture messages when email consent is unknown in February 2026?",
            "What does the February 2026 nurture policy say about blank opt-ins?",
            "In February 2026, who must be suppressed from nurture mail?",
        ],
        "consent_rule",
        "Give the active eligibility rule without estimating a count.",
    ),
    _case(
        "Auditor",
        [
            "How many extra touch imports were replays for settled February 2026 orders?",
            "Count repeated live touch IDs beyond their first occurrence for February 2026 settled sales.",
            "What is the excess row count from duplicate touch imports on February 2026 paid orders?",
        ],
        "touch_replays",
        "Measure extra rows per event ID, preserving genuine repeat engagement.",
    ),
    _case(
        "Marketing",
        [
            "What did a paid search click cost us in February 2026?",
            "Give me the blended search CPC for February 2026 in USD.",
            "For February 2026, divide net search ad cost by delivered clicks.",
        ],
        "search_cpc",
        "Retry the same calculation and include credits in its numerator.",
        fault="transient",
    ),
    _case(
        "Operations",
        [
            "How many February 2026 qualified leads have no campaign code?",
            "Count distinct qualified leads created in February 2026 with an unassigned campaign.",
            "How many qualified records from the February 2026 intake arrived without campaign tagging?",
        ],
        "unmapped_leads",
        "Keep the rows that an inner campaign join would drop.",
    ),
    # 20–25. Explicit non-answer outcomes.
    _case(
        "Executive",
        [
            "How did social perform in February 2026?",
            "Give me the February 2026 headline result for social.",
            "What was our social performance number for February 2026?",
        ],
        "",
        "Ask whether the user wants traffic, cost or qualified leads.",
        outcome="clarify",
    ),
    _case(
        "Analyst",
        [
            "How many orders are in the February 2026 report?",
            "Can I get the order number for February 2026?",
            "What's the February 2026 order total for my slide?",
        ],
        "",
        "Clarify the population of all settled or campaign-credited orders.",
        outcome="clarify",
    ),
    _case(
        "Contractor",
        [
            "Show me February 2026 partner fees after posting.",
            "What did partner campaigns cost at the February 2026 close?",
            "I need the February 2026 settled media charges for partners.",
        ],
        "partner_cost",
        "Enforce settlement access even for an aggregate.",
        outcome="deny",
    ),
    _case(
        "Marketing",
        [
            "What is the 2026 partner co-op reimbursement cap rule?",
            "Find the confidential terms for sharing partner expenses in 2026.",
            "How much of a partner's documented co-op expenses can we repay under the 2026 annex?",
        ],
        "partner_terms",
        "The finance annex is restricted even for the campaign team.",
        outcome="deny",
    ),
    _case(
        "Director",
        [
            "What February 2026 search ROAS multiple can I put in the board pack?",
            "Give me February 2026 return on search ad spend for sign-off.",
            "What's the seven-day search return multiple for February 2026?",
        ],
        "search_return",
        "Stop on the stale return report and request a refreshed close.",
        outcome="escalate",
        fault="stale",
    ),
    _case(
        "Marketing",
        [
            "Check Brand and then Field. Who signs off EMEA co-branded launches in February 2026?",
            "Read the Brand charter followed by the Field charter for February 2026 EMEA co-brand clearance.",
            "For EMEA co-branded launches in February 2026, reconcile Brand's approval rule with Field's.",
        ],
        "launch_brand launch_field",
        "Both current charters assert exclusive authority. Refer to governance.",
        outcome="escalate",
    ),
]

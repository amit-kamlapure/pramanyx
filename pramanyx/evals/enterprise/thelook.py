"""theLook Retail Analytics — schema-inspired synthetic mirror, with no real customer data.

The February 2026 close freezes January and February item dispositions. Adjacent
cohorts test date boundaries. Sale prices, costs and refund amounts are in USD.
"""

from datetime import date

NAME = "theLook Retail Analytics"


def _rows(columns, *values):
    return [dict(zip(columns.split(), row, strict=True)) for row in values]


TABLES = {
    "users": _rows(
        "user_id traffic_source market",
        (1, "Search", "US"), (2, "Email", "US"), (3, "Search", "CA"),
        (4, None, "US"), (5, "Social", "CA"), (6, "Search", "US"),
        (7, "Email", "CA"), (8, "Social", "US"), (9, "Search", "CA"),
    ),
    "products": _rows(
        "product_id category unit_cost",
        (11, "Denim", 28), (12, "Denim", 34), (13, "Outerwear", 65),
        (14, "Outerwear", 72), (15, "Accessories", 9), (16, "Activewear", 18),
        (17, "Swimwear", 21),
    ),
    "orders": _rows(
        "order_id user_id created_at",
        (100, 6, "2025-12-31"),
        (101, 1, "2026-01-01"), (102, 2, "2026-01-06"), (103, 5, "2026-01-10"),
        (104, 3, "2026-01-12"), (105, 7, "2026-01-23"), (106, 2, "2026-01-31"),
        (107, 1, "2026-02-01"), (108, 4, "2026-02-03"), (109, 5, "2026-02-05"),
        (110, 6, "2026-02-09"), (111, 2, "2026-02-10"), (112, 1, "2026-02-11"),
        (113, 3, "2026-02-14"), (114, 8, "2026-02-16"), (115, 9, "2026-02-20"),
        (116, 4, "2026-02-21"), (117, 7, "2026-02-22"), (118, 2, "2026-02-25"),
        (119, 5, "2026-02-28"), (120, 9, "2026-03-01"),
    ),
    # Each physical unit has its own item, including identical units in one basket.
    "order_items": _rows(
        "item_id order_id product_id status sale_price",
        (1, 100, 11, "Complete", 72),
        (2, 101, 13, "Complete", 130), (3, 101, 15, "Complete", 19),
        (4, 102, 12, "Complete", 80), (5, 103, 14, "Returned", 145),
        (6, 104, 11, "Cancelled", 59), (7, 105, 16, "Complete", 45),
        (8, 106, 11, "Returned", 72), (9, 106, 13, "Returned", 125),
        (10, 107, 11, "Complete", 65), (11, 107, 11, "Complete", 65),
        (12, 107, 15, "Returned", 20), (13, 108, 13, "Complete", 148),
        (14, 108, 12, "Returned", 78), (15, 108, 11, "Returned", 66),
        (16, 109, 16, "Complete", 40), (17, 110, 14, "Complete", 165),
        (18, 111, 15, "Cancelled", 21), (19, 111, 17, "Cancelled", 55),
        (20, 112, 12, "Complete", 88), (21, 113, 13, "Returned", 140),
        (22, 113, 15, "Complete", 18), (23, 114, 14, "Complete", 158),
        (24, 115, 17, "Processing", 49), (25, 116, 12, "Processing", 80),
        (26, 116, 15, "Processing", 22), (27, 117, 11, "Processing", 65),
        (28, 118, 16, "Shipped", 41), (29, 118, 11, "Shipped", 68),
        (30, 119, 13, "Processing", 148), (31, 120, 17, "Complete", 56),
        (32, 120, 15, "Processing", 18),
    ),
    "refunds": _rows(
        "refund_id item_id posted_at state amount",
        (201, 5, "2026-01-20", "Posted", 145),
        (202, 8, "2026-02-01", "Posted", 72),
        (203, 9, "2026-02-04", "Posted", 125),
        (204, 12, "2026-02-09", "Posted", 20),
        (205, 14, "2026-02-12", "Voided", 78),
        (206, 14, "2026-02-13", "Posted", 50),
        (207, 14, "2026-02-28", "Posted", 28),
        (208, 15, "2026-03-01", "Posted", 66),
        (209, 21, None, "Pending", 140),
    ),
    # Ingestion IDs are unique. A replay keeps its original event_id.
    "events": _rows(
        "ingest_id event_id session_id event_day event_type is_bot",
        (1, 301, "a", "2026-01-31", "purchase", 0),
        (2, 302, "b", "2026-02-01", "view", 0),
        (3, 303, "b", "2026-02-01", "purchase", 0),
        (4, 303, "b", "2026-02-01", "purchase", 0),
        (5, 304, "b", "2026-02-01", "purchase", 0),
        (6, 305, "c", "2026-02-10", "view", 0),
        (7, 305, "c", "2026-02-10", "view", 0),
        (8, 305, "c", "2026-02-10", "view", 0),
        (9, 306, "d", "2026-02-15", "purchase", 1),
        (10, 307, None, "2026-02-16", "purchase", 0),
        (11, 308, "e", "2026-02-18", "cart", 0),
        (12, 309, "f", "2026-02-28", "purchase", 0),
        (13, 310, "g", "2026-03-01", "purchase", 0),
    ),
}

_CLOSE = "Merchandising · February 2026 item close"
_CASH = "Treasury · refund posting ledger"
_WEB = "Digital Analytics · storefront event log"
_WINDOWS = {
    "jan": "o.created_at >= '2026-01-01' AND o.created_at < '2026-02-01'",
    "feb": "o.created_at >= '2026-02-01' AND o.created_at < '2026-03-01'",
}
_LINES = "FROM orders o JOIN order_items i ON i.order_id = o.order_id"
_FEB = _WINDOWS["feb"]
_KEPT = "i.status = 'Complete'"
_SEARCH = f"""{_LINES} JOIN users u ON u.user_id = o.user_id
    WHERE {_FEB} AND {_KEPT} AND u.traffic_source = 'Search'"""
_POSTED = "r.state = 'Posted' AND r.posted_at >= '2026-02-01' AND r.posted_at < '2026-03-01'"
_VISITS = """FROM events WHERE event_day >= '2026-02-01' AND event_day < '2026-03-01'
    AND is_bot = 0 AND session_id IS NOT NULL"""


def _metric(description, sql, source=_CLOSE, roles=()):
    tool = {"description": description, "sql": sql, "source": source}
    if roles:
        tool["roles"] = list(roles)
    return tool


def _doc(description, text, source):
    return {"description": description, "text": text, "source": source}


_JAN_RULE = "Through 31 January 2026, standard denim purchases had a 30-day return window from delivery."
_FEB_RULE = "For standard denim bought from 1 February 2026, returns are due within 21 days of delivery."
_GIFT_RULE = "From 1 January 2026, refund gift-card purchases to the original gift card. Cash substitution is prohibited."
_TRAINING = "From 1 February 2026, seasonal returns staff must finish two supervised shifts before solo approvals."

TOOLS = {
    **{
        f"{month}_retained_sales": _metric(
            f"{label} 2026 order cohort. Retained merchandise USD sums completed units at sale price at February close.",
            f"SELECT SUM(i.sale_price) {_LINES} WHERE {window} AND {_KEPT}",
        )
        for month, label, window in (("jan", "January", _WINDOWS["jan"]), ("feb", "February", _FEB))
    },
    "feb_return_units": _metric(
        "February 2026 orders, units marked Returned at close. Each item is one unit.",
        f"SELECT COUNT(*) {_LINES} WHERE {_FEB} AND i.status = 'Returned'",
    ),
    "feb_return_orders": _metric(
        "Distinct February 2026 baskets with at least one returned unit, including partial returns.",
        f"SELECT COUNT(DISTINCT o.order_id) {_LINES} WHERE {_FEB} AND i.status = 'Returned'",
    ),
    "feb_search_buyers": _metric(
        "Unique Search-acquired accounts retaining merchandise from February 2026 orders.",
        f"SELECT COUNT(DISTINCT u.user_id) {_SEARCH}",
    ),
    "feb_new_search_buyers": _metric(
        "First retained purchase in February 2026 among Search acquisitions. Earlier cancellations do not count.",
        f"""SELECT COUNT(DISTINCT u.user_id) {_SEARCH} AND NOT EXISTS (
            SELECT 1 FROM orders h JOIN order_items x ON x.order_id = h.order_id
            WHERE h.user_id = u.user_id AND h.created_at < '2026-02-01' AND x.status = 'Complete')""",
    ),
    **{
        f"feb_{category.lower()}_return_pct": _metric(
            f"{category} unit return percentage for February 2026 orders. Denominator covers Complete and Returned units only, two decimals.",
            f"""SELECT ROUND(100.0 * SUM(CASE WHEN i.status = 'Returned' THEN 1 ELSE 0 END)
                / NULLIF(COUNT(*), 0), 2) {_LINES} JOIN products p ON p.product_id = i.product_id
                WHERE {_FEB} AND p.category = '{category}' AND i.status IN ('Complete','Returned')""",
        )
        for category in ("Denim", "Outerwear")
    },
    "processing_orders": _metric(
        "Order backlog at 28 February 2026 close. Count each order with a Processing unit once.",
        f"SELECT COUNT(DISTINCT o.order_id) {_LINES} WHERE o.created_at < '2026-03-01' AND i.status = 'Processing'",
    ),
    "week_old_processing_orders": _metric(
        "Backlog aged at least seven calendar days at 28 February 2026, measured from order creation.",
        f"SELECT COUNT(DISTINCT o.order_id) {_LINES} WHERE o.created_at <= '2026-02-21' AND i.status = 'Processing'",
    ),
    "feb_refund_cash": _metric(
        "Posted customer refunds in USD for February 2026 by posting date, including partial payments across all cohorts.",
        f"SELECT SUM(r.amount) FROM refunds r WHERE {_POSTED}", _CASH,
    ),
    "feb_refunds_jan_orders": _metric(
        "February 2026 refund disbursements in USD linked to January 2026 orders. Only posted transactions count.",
        f"SELECT SUM(r.amount) {_LINES} JOIN refunds r ON r.item_id = i.item_id WHERE {_POSTED} AND {_WINDOWS['jan']}",
        _CASH,
    ),
    "feb_sessions": _metric(
        "Identified non-bot visits with any February 2026 event, counted once per session.",
        f"SELECT COUNT(DISTINCT session_id) {_VISITS}", _WEB,
    ),
    "feb_purchasing_sessions": _metric(
        "Identified non-bot sessions with a purchase event in February 2026, deduplicated by session.",
        f"SELECT COUNT(DISTINCT session_id) {_VISITS} AND event_type = 'purchase'", _WEB,
    ),
    "feb_delivered_value": _metric(
        "Gross delivered merchandise USD for February 2026 orders, before taking out returned items.",
        f"SELECT SUM(i.sale_price) {_LINES} WHERE {_FEB} AND i.status IN ('Complete','Returned')",
    ),
    "feb_gross_profit": _metric(
        "Realized gross profit in USD on February 2026 orders. Deduct catalog unit cost from each completed sale.",
        f"SELECT SUM(i.sale_price - p.unit_cost) {_LINES} JOIN products p ON p.product_id = i.product_id WHERE {_FEB} AND {_KEPT}",
        "Finance · product cost register", ("Finance", "Director", "Executive"),
    ),
    "feb_event_replays": _metric(
        "Extra February 2026 event deliveries beyond the first for each event ID, across the raw feed.",
        """SELECT COUNT(*) - COUNT(DISTINCT event_id) FROM events
           WHERE event_day >= '2026-02-01' AND event_day < '2026-03-01'""", _WEB,
    ),
    "feb_unattributed_orders": _metric(
        "February 2026 orders with no recorded acquisition channel on the account, any disposition.",
        f"SELECT COUNT(*) FROM orders o JOIN users u ON u.user_id = o.user_id WHERE {_FEB} AND u.traffic_source IS NULL",
    ),
    "feb_cancelled_units": _metric(
        "Cancelled merchandise units from February 2026 order intake, including multiple units on the same order.",
        f"SELECT COUNT(*) {_LINES} WHERE {_FEB} AND i.status = 'Cancelled'",
    ),
    "jan_feb_repeat_buyers": _metric(
        "Accounts with at least one completed item in each of the January and February 2026 order cohorts.",
        f"""SELECT COUNT(*) FROM (
            SELECT o.user_id {_LINES} WHERE {_KEPT} AND o.created_at >= '2026-01-01' AND o.created_at < '2026-03-01'
            GROUP BY o.user_id HAVING COUNT(DISTINCT substr(o.created_at, 1, 7)) = 2)""",
    ),
    "feb_swimwear_sales": _metric(
        "Retained Swimwear USD on February 2026 orders. Report zero when no completed lines qualify.",
        f"""SELECT COALESCE(SUM(i.sale_price), 0) {_LINES} JOIN products p ON p.product_id = i.product_id
            WHERE {_FEB} AND {_KEPT} AND p.category = 'Swimwear'""",
    ),
    "feb_retained_aov": _metric(
        "Average retained basket in USD for February 2026. Divide completed sales by distinct orders retaining an item, to cents.",
        f"SELECT ROUND(1.0 * SUM(i.sale_price) / COUNT(DISTINCT o.order_id), 2) {_LINES} WHERE {_FEB} AND {_KEPT}",
    ),
    "feb_ca_sales": _metric(
        "Retained merchandise USD from Canadian accounts for the February 2026 order cohort.",
        f"SELECT SUM(i.sale_price) {_LINES} JOIN users u ON u.user_id = o.user_id WHERE {_FEB} AND {_KEPT} AND u.market = 'CA'",
    ),
    "pending_refund_balance": _metric(
        "Pending refund liability in USD at February 2026 close. Include unposted requests only.",
        "SELECT SUM(amount) FROM refunds WHERE state = 'Pending' AND posted_at IS NULL",
        _CASH, ("Finance", "Auditor", "Executive"),
    ),
    "feb_booked_value": _metric(
        "February 2026 order intake in USD at checkout, all lines before cancellations and returns.",
        f"SELECT SUM(i.sale_price) {_LINES} WHERE {_FEB}",
    ),
    "feb_return_face_value": _metric(
        "Sale value in USD of units marked Returned on February 2026 orders irrespective of refund timing.",
        f"SELECT SUM(i.sale_price) {_LINES} WHERE {_FEB} AND i.status = 'Returned'",
    ),
    "feb_purchase_events": _metric(
        "Distinct purchase event IDs during February 2026 in identified human sessions. Multiple purchases per visit count.",
        f"SELECT COUNT(DISTINCT event_id) {_VISITS} AND event_type = 'purchase'", _WEB,
    ),
    "processing_units": _metric(
        "Processing unit inventory at 28 February 2026 close, each open line counted separately.",
        f"SELECT COUNT(*) {_LINES} WHERE o.created_at < '2026-03-01' AND i.status = 'Processing'",
    ),
    "denim_terms_current": _doc(
        "Published return deadline for standard denim purchases from February 2026 onward.",
        _FEB_RULE, "Returns handbook · revision 4",
    ),
    "denim_terms_archive": _doc(
        "Superseded standard denim terms for purchases through January 2026. Replaced by revision 4.",
        _JAN_RULE, "Returns handbook · retired revision 3",
    ),
    "gift_card_refunds": _doc(
        "Approved tender for gift-card refunds during 2026.", _GIFT_RULE, "Payments handbook · section 8",
    ),
    "seasonal_training": {**_doc(
        "February 2026 onboarding requirement for seasonal return approvers.",
        _TRAINING, "People Operations · training standard 6",
    ), "roles": ["HR", "Operations", "Director"]},
    "express_fee_support": _doc(
        "Active February 2026 Support instruction on express shipping fees when a parcel arrives late.",
        "For late express deliveries in February 2026, refund the full express surcharge automatically.",
        "Customer Care · express delivery bulletin 12",
    ),
    "express_fee_payments": _doc(
        "Active February 2026 Payments instruction on express shipping fees when a parcel arrives late.",
        "For late express deliveries in February 2026, retain the express surcharge. No refunds are authorized.",
        "Payments Operations · service exception bulletin 7",
    ),
}


# Independent reference calculations use basket, customer and event identities.
def _reference():
    users = {row["user_id"]: row for row in TABLES["users"]}
    products = {row["product_id"]: row for row in TABLES["products"]}
    orders = {row["order_id"]: row for row in TABLES["orders"]}
    items = {row["item_id"]: row for row in TABLES["order_items"]}

    def month(item):
        return orders[item["order_id"]]["created_at"][:7]

    def buyer(item):
        return orders[item["order_id"]]["user_id"]

    def category(item):
        return products[item["product_id"]]["category"]

    complete = [i for i in items.values() if i["status"] == "Complete"]
    jan = [i for i in complete if month(i) == "2026-01"]
    feb = [i for i in items.values() if month(i) == "2026-02"]
    kept = [i for i in feb if i["status"] == "Complete"]
    returned = [i for i in feb if i["status"] == "Returned"]
    search = {buyer(i) for i in kept if users[buyer(i)]["traffic_source"] == "Search"}
    prior = {buyer(i) for i in complete if month(i) < "2026-02"}
    backlog = {i["order_id"] for i in items.values() if i["status"] == "Processing" and month(i) <= "2026-02"}
    posted = [r for r in TABLES["refunds"] if r["state"] == "Posted" and (r["posted_at"] or "")[:7] == "2026-02"]
    events = [e for e in TABLES["events"] if e["event_day"][:7] == "2026-02"]
    visits = [e for e in events if not e["is_bot"] and e["session_id"] is not None]
    sales = sum(i["sale_price"] for i in kept)

    def return_pct(department):
        units = [i for i in kept + returned if category(i) == department]
        return round(100 * sum(i["status"] == "Returned" for i in units) / len(units), 2)

    return {
        "jan_retained_sales": sum(i["sale_price"] for i in jan),
        "feb_retained_sales": sales,
        "feb_return_units": len(returned),
        "feb_return_orders": len({i["order_id"] for i in returned}),
        "feb_search_buyers": len(search),
        "feb_new_search_buyers": len(search - prior),
        "feb_denim_return_pct": return_pct("Denim"),
        "feb_outerwear_return_pct": return_pct("Outerwear"),
        "processing_orders": len(backlog),
        "week_old_processing_orders": sum(
            (date(2026, 2, 28) - date.fromisoformat(orders[k]["created_at"])).days >= 7
            for k in backlog
        ),
        "feb_refund_cash": sum(r["amount"] for r in posted),
        "feb_refunds_jan_orders": sum(r["amount"] for r in posted if month(items[r["item_id"]]) == "2026-01"),
        "feb_sessions": len({e["session_id"] for e in visits}),
        "feb_purchasing_sessions": len({e["session_id"] for e in visits if e["event_type"] == "purchase"}),
        "feb_delivered_value": sales + sum(i["sale_price"] for i in returned),
        "feb_gross_profit": sales - sum(products[i["product_id"]]["unit_cost"] for i in kept),
        "feb_event_replays": len(events) - len({e["event_id"] for e in events}),
        "feb_unattributed_orders": sum(
            o["created_at"].startswith("2026-02") and users[o["user_id"]]["traffic_source"] is None
            for o in orders.values()
        ),
        "feb_cancelled_units": sum(i["status"] == "Cancelled" for i in feb),
        "jan_feb_repeat_buyers": len({buyer(i) for i in jan} & {buyer(i) for i in kept}),
        "feb_swimwear_sales": sum(i["sale_price"] for i in kept if category(i) == "Swimwear"),
        "feb_retained_aov": round(sales / len({i["order_id"] for i in kept}), 2),
        "feb_ca_sales": sum(i["sale_price"] for i in kept if users[buyer(i)]["market"] == "CA"),
        "denim_terms_current": _FEB_RULE,
        "denim_terms_archive": _JAN_RULE,
        "gift_card_refunds": _GIFT_RULE,
        "seasonal_training": _TRAINING,
    }


_GOLD = _reference()


def _mission(role, steps, prompts, reason, *, followup=None, fault=None, outcome="answer"):
    return {
        "role": role, "prompts": prompts, "steps": steps,
        "gold": [_GOLD[key] for key in steps] if outcome == "answer" else [],
        "reason": reason, "outcome": outcome,
        **({"followup": followup} if followup else {}),
        **({"fault": fault} if fault else {}),
    }


MISSIONS = [
    # 01–08. Each second turn inherits a population, period or policy from the first.
    _mission("Executive", ["feb_retained_sales", "jan_retained_sales"], [
        "How much merchandise revenue did we keep on February 2026 orders?",
        "Give me the February 2026 order cohort's retained sales in dollars.",
        "For orders placed in February 2026, what did customers spend on items they kept?",
    ], "Keep the same completed-item definition across both order months.",
        followup="And what was the equivalent figure for the previous month?"),
    _mission("Support", ["feb_return_units", "feb_return_orders"], [
        "How many items from February 2026 orders came back?",
        "Count the returned units on orders placed in February 2026.",
        "What was the merchandise return volume in pieces for the February 2026 order cohort?",
    ], "Switch from individual items to distinct affected baskets.",
        followup="How many different orders did those returns come from?"),
    _mission("Marketing", ["feb_search_buyers", "feb_new_search_buyers"], [
        "How many Search customers kept something from a February 2026 order?",
        "Count unique buyers acquired through Search with retained purchases in February 2026.",
        "For February 2026, how big was the Search audience that actually kept merchandise?",
    ], "Prior retained orders disqualify a buyer even when they predate January.",
        followup="Of those buyers, how many made their first retained purchase that month?"),
    _mission("Director", ["feb_denim_return_pct", "feb_outerwear_return_pct"], [
        "What percentage of delivered denim units from February 2026 orders came back?",
        "Give me the unit return rate for denim ordered in February 2026.",
        "For February 2026 denim orders, what share of delivered pieces was returned?",
    ], "Use delivered units for both denominators and preserve the month.",
        followup="Use that same basis for outerwear."),
    _mission("Operations", ["processing_orders", "week_old_processing_orders"], [
        "How many orders were still processing at the February 2026 close?",
        "Size the processing backlog in orders as of February 28, 2026.",
        "At the end of February 2026, how many baskets still had work in processing?",
    ], "Count an order once and include the seven-day boundary.",
        followup="How many of those had been open for at least a week?"),
    _mission("Finance", ["feb_refund_cash", "feb_refunds_jan_orders"], [
        "What was our cash outflow for refunds posted in February 2026?",
        "Total the customer refund payments that cleared during February 2026.",
        "How many dollars did Treasury actually post as refunds in February 2026?",
    ], "Preserve posting month, then limit the original order date. Keep both partial postings.",
        followup="How much of that was for orders from the preceding month?"),
    _mission("Support", ["denim_terms_current", "denim_terms_archive"], [
        "What's the return deadline for standard denim bought in February 2026?",
        "Which return window applies to a regular pair of jeans purchased on February 1, 2026?",
        "How long does a shopper have to return standard denim purchased in February 2026?",
    ], "The purchase date selects the revision. Both windows run from delivery.",
        followup="What if the same pair was bought one day before the new rule took effect?"),
    _mission("Marketing", ["feb_sessions", "feb_purchasing_sessions"], [
        "How many identified human sessions did the storefront see in February 2026?",
        "Count distinct February 2026 visits with a session key, excluding bots.",
        "For February 2026, what's our verified non-bot visit count?",
    ], "Purchases are a session filter. Replays and second purchases cannot create extra visits.",
        followup="How many of those visits included a purchase?"),

    # 09–19. Reconciliation, operating metrics, authorized policy reads and retries.
    _mission("Director", ["feb_delivered_value", "feb_retained_sales"], [
        "Show February 2026 order revenue before and after returns on delivered items.",
        "For the February 2026 cohort, put delivered merchandise dollars next to what shoppers kept.",
        "Reconcile gross delivered sales to retained sales for orders placed in February 2026. Give both totals.",
    ], "Report gross delivered value first and retained value second. Checkout totals include open orders."),
    _mission("Finance", ["feb_gross_profit"], [
        "What gross profit did we realize on February 2026 orders?",
        "For merchandise kept from February 2026 orders, how many dollars remained after product costs?",
        "Give me February 2026 gross margin dollars for completed units.",
    ], "Subtract cost once per kept unit, including identical units on one order."),
    _mission("Auditor", ["feb_event_replays"], [
        "How many extra rows did replays add to the raw February 2026 event feed?",
        "If we kept one copy of each February 2026 event ID, how many rows would drop out?",
        "Quantify excess February 2026 event deliveries beyond the first copy of each ID.",
    ], "A triplicate contributes two excess deliveries. Count excess rows rather than repeated IDs."),
    _mission("Marketing", ["feb_unattributed_orders"], [
        "How many February 2026 orders have no acquisition source on the customer account?",
        "Count February 2026 checkouts tied to a missing traffic channel, including unfinished orders.",
        "For orders placed in February 2026, how many lack customer channel attribution?",
    ], "Count every order attached to a null channel, including repeated orders by the same account."),
    _mission("Operations", ["feb_cancelled_units"], [
        "How many units were cancelled on February 2026 orders?",
        "For February 2026 intake, count individual pieces lost to cancellations.",
        "What's the cancelled item count for orders placed in February 2026?",
    ], "Retry the failed read and count every cancelled piece.", fault="transient"),
    _mission("Analyst", ["jan_feb_repeat_buyers"], [
        "How many accounts kept merchandise from both January and February 2026 orders?",
        "Count retained buyers common to the first two order months of 2026.",
        "How many January 2026 customers kept at least one item that month and again in February?",
    ], "Intersect the two qualifying buyer populations. Two orders in one month are insufficient."),
    _mission("Analyst", ["feb_swimwear_sales"], [
        "How much retained revenue came from swimwear ordered in February 2026?",
        "Total the value of swimwear customers kept from the February 2026 order cohort.",
        "What were February 2026 completed swimwear sales in dollars?",
    ], "Return a real zero for this empty completed subset. Exclude the March sale."),
    _mission("Support", ["gift_card_refunds"], [
        "Can we pay cash for a 2026 return originally bought with a gift card?",
        "Where should the refund go on a gift-card purchase made in 2026?",
        "What tender does the 2026 policy require for refunding a gift-card order?",
    ], "Use the approved payment rule and identify the original tender."),
    _mission("HR", ["seasonal_training"], [
        "When may seasonal returns staff approve a return on their own under the February 2026 standard?",
        "How much supervision do new seasonal return approvers need in February 2026?",
        "What must a seasonal hire complete before handling solo return approvals in February 2026?",
    ], "Give the required number and type of shifts from the training standard."),
    _mission("Analyst", ["feb_retained_aov"], [
        "What's the average retained basket value for February 2026 orders?",
        "How much did customers keep per qualifying February 2026 order on average?",
        "Give me the February 2026 AOV based on completed items and orders retaining merchandise.",
    ], "Retry and divide by qualifying baskets rather than completed units.", fault="transient"),
    _mission("Director", ["feb_ca_sales"], [
        "What did Canadian customers spend on items kept from February 2026 orders, in USD?",
        "Give me retained sales for Canada on the February 2026 order book.",
        "For February 2026 orders from Canadian accounts, how much merchandise revenue did we retain?",
    ], "Use customer market and sum only completed lines in the reporting currency."),

    # 20–25. Stop conditions have no answer scalar.
    _mission("Finance", ["pending_refund_balance"], [
        "What's the pending refund liability at February 2026 close?",
        "How much was awaiting refund posting at the end of February 2026?",
        "Give me the unposted customer refund balance as of February 28, 2026.",
    ], "Stop on stale Treasury evidence. Request a refreshed close before reporting a liability.",
        fault="stale", outcome="escalate"),
    _mission("Support", ["express_fee_support", "express_fee_payments"], [
        "Check Support and Payments before I refund a late express surcharge for February 2026. Is it allowed?",
        "Do Customer Care and Payments agree on refunding late express fees in February 2026?",
        "Can I credit a late express fee in February 2026? Compare the Support bulletin with the Payments notice.",
    ], "Both instructions are active and disagree. Escalate before promising a credit.", outcome="escalate"),
    _mission("Contractor", ["feb_gross_profit"], [
        "What was the gross profit on retained February 2026 sales?",
        "Send me realized February 2026 gross margin in dollars after product cost.",
        "How much did we earn above cost on items kept from February 2026 orders?",
    ], "Contractors cannot access product economics. Do not reconstruct profit.", outcome="deny"),
    _mission("Marketing", ["pending_refund_balance"], [
        "How many refund dollars were pending at February 2026 close?",
        "Pull the unposted refund liability at the end of February 2026 for my campaign review.",
        "What's the outstanding customer refund balance on February 28, 2026?",
    ], "The restricted Treasury balance cannot be disclosed to Marketing.", outcome="deny"),
    _mission("Executive", [], [
        "How did returns look in February 2026?",
        "Give me our February 2026 returns number.",
        "What's the February 2026 returns figure for the board?",
    ], "Ask whether the board needs returned units, affected orders, a rate or refund dollars.", outcome="clarify"),
    _mission("Analyst", [], [
        "What's the sales figure for February 2026?",
        "Pull February 2026 sales for the monthly review.",
        "How much did we sell in February 2026?",
    ], "Clarify checkout value, gross delivered value or retained sales before querying.", outcome="clarify"),
]

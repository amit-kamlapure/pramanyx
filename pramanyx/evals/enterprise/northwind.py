"""Northwind Distribution — schema-inspired synthetic mirror, with fictional trade accounts.

Operational dates are calendar dates. The stock snapshot is for 30 June 2026.
Order details store historical whole-dollar unit prices and whole percentage
discounts. Freight is recorded in cents and can be zero, missing or positive.
"""

NAME = "Northwind Distribution Operations"


def _rows(columns, *values):
    return [dict(zip(columns.split(), row, strict=True)) for row in values]


TABLES = {
    "customers": _rows(
        "customer_id segment region",
        (1, "Wholesale", "West"), (2, "Retail", "North"), (3, "Wholesale", "East"),
        (4, "Foodservice", None), (5, "Retail", "West"), (6, "Wholesale", "North"),
        (7, "Foodservice", "East"), (8, "Retail", None), (9, "Wholesale", "East"),
        (10, "Wholesale", "West"),
    ),
    "shippers": _rows(
        "shipper_id service_name",
        (1, "Atlas Parcel"), (2, "Cobalt Freight"), (3, "Orchid Cold Chain"),
    ),
    "categories": _rows(
        "category_id category_name",
        (1, "Beverages"), (2, "Condiments"), (3, "Dairy"), (4, "Grains"),
    ),
    "products": _rows(
        "product_id category_id stock_units inbound_units reorder_level discontinued replacement_cost",
        (11, 1, 8, 0, 12, 0, 14), (12, 1, 30, 8, 10, 0, 9),
        (13, 2, 0, 0, 5, 1, 11), (14, 3, 6, 15, 6, 0, 19),
        (15, 4, 22, 0, 10, 0, 8), (16, 2, 4, 0, 4, 0, 7),
        (17, 1, 9, 0, 15, 1, 12), (18, 3, 0, 20, 12, 0, 21),
        (19, 4, 5, 3, 10, 0, 13),
    ),
    # One shipment per dispatched order. The July dispatch was still open in June.
    "orders": _rows(
        "order_id customer_id shipper_id order_date required_date shipped_date cancelled_date freight_cents",
        (400, 1, 1, "2026-04-26", "2026-04-30", "2026-04-30", None, 7000),
        (401, 3, 1, "2026-04-28", "2026-05-01", "2026-05-01", None, 1850),
        (402, 1, 2, "2026-05-04", "2026-05-10", "2026-05-12", None, 3050),
        (403, 2, 1, "2026-05-15", "2026-05-22", "2026-05-20", None, 1260),
        (404, 5, 3, "2026-05-27", "2026-06-01", "2026-05-31", None, 5600),
        (405, 6, 2, "2026-05-29", "2026-06-01", "2026-06-01", None, 2400),
        (406, 1, 1, "2026-05-31", "2026-06-02", "2026-06-03", None, 3050),
        (407, 4, 3, "2026-06-03", "2026-06-05", "2026-06-05", None, 4500),
        (408, 2, 1, "2026-06-04", "2026-06-12", "2026-06-10", None, 0),
        (409, 3, 2, "2026-06-07", "2026-06-14", "2026-06-18", None, 3050),
        (410, 1, 1, "2026-06-11", None, "2026-06-17", None, 1545),
        (411, 5, 1, "2026-06-14", "2026-06-19", "2026-06-21", None, None),
        (412, 4, 3, "2026-06-20", "2026-06-27", "2026-06-22", None, 5295),
        (413, 9, 2, "2026-06-23", "2026-06-30", "2026-06-30", None, 0),
        (414, 7, 2, "2026-05-28", "2026-06-09", None, None, None),
        (415, 8, 1, "2026-06-20", "2026-06-26", None, "2026-06-24", None),
        (416, 6, 2, "2026-06-23", "2026-06-29", "2026-07-01", None, 8999),
        (417, 7, 3, "2026-06-25", "2026-06-30", None, None, None),
        (418, 2, 1, "2026-06-29", None, None, None, None),
        (419, 8, 3, "2026-06-30", "2026-07-03", None, "2026-07-02", None),
        (420, 10, 2, "2026-07-01", "2026-07-08", None, None, None),
    ),
    "order_details": _rows(
        "order_id product_id quantity unit_price discount_pct",
        (400, 11, 10, 28, 5),
        (401, 12, 18, 16, 5), (401, 16, 2, 13, 0),
        (402, 15, 10, 14, 10), (402, 11, 4, 25, 0),
        (403, 13, 6, 17, 0), (404, 14, 8, 32, 10),
        (405, 11, 12, 25, 15), (405, 16, 5, 14, 0),
        (406, 12, 9, 16, 5), (406, 15, 7, 13, 10), (406, 17, 3, 22, 0),
        (407, 14, 3, 32, 0), (407, 18, 6, 38, 10),
        (408, 16, 9, 14, 0), (409, 11, 25, 24, 20), (409, 19, 8, 21, 5),
        (410, 13, 8, 20, 10), (410, 12, 3, 16, 0),
        (411, 15, 20, 13, 15), (412, 18, 9, 40, 5), (412, 14, 3, 32, 0),
        (413, 11, 14, 24, 10), (413, 15, 8, 13, 0),
        (414, 19, 30, 21, 5), (415, 11, 25, 24, 10),
        (416, 12, 40, 16, 15), (416, 17, 6, 22, 0),
        (417, 14, 8, 32, 5), (418, 16, 3, 13, 0),
        (419, 18, 7, 38, 0), (420, 15, 25, 13, 10),
    ),
    # A carrier retransmission repeats the scan ID. Several real scans can belong
    # to the same shipment, and a label scan alone is insufficient for proof.
    "tracking_scans": _rows(
        "ingest_id scan_id order_id scan_date scan_type",
        (1, 800, 401, "2026-05-03", "Delivered"),
        (2, 801, 406, "2026-06-03", "Label"),
        (3, 802, 406, "2026-06-06", "Delivered"),
        (4, 802, 406, "2026-06-06", "Delivered"),
        (5, 802, 406, "2026-06-06", "Delivered"),
        (6, 803, 408, "2026-06-10", "Label"),
        (7, 804, 410, "2026-06-18", "Delivered"),
        (8, 805, 411, "2026-07-01", "Delivered"),
        (9, 806, 412, "2026-06-24", "Delivered"),
        (10, 806, 412, "2026-06-24", "Delivered"),
        (11, 807, 409, "2026-06-20", "Delivered"),
        (12, 808, 413, "2026-06-30", "Label"),
    ),
}

_SHIP = "Distribution · dispatch register"
_BILL = "Commercial Finance · shipped line ledger"
_STOCK = "Procurement · 30 June 2026 stock sheet"
_TRACK = "Carrier Operations · tracking feed"
_MAY = "o.shipped_date >= '2026-05-01' AND o.shipped_date < '2026-06-01'"
_JUNE = "o.shipped_date >= '2026-06-01' AND o.shipped_date < '2026-07-01'"
_DETAILS = "FROM orders o JOIN order_details d ON d.order_id = o.order_id"
_NET = "SUM(d.unit_price * d.quantity * (100 - d.discount_pct)) / 100.0"
_WHOLESALE = "JOIN customers c ON c.customer_id = o.customer_id"
_OPEN = """o.order_date <= '2026-06-30'
    AND (o.shipped_date IS NULL OR o.shipped_date > '2026-06-30')
    AND (o.cancelled_date IS NULL OR o.cancelled_date > '2026-06-30')"""
_REORDER = "FROM products WHERE discontinued = 0 AND stock_units <= reorder_level"
_ATLAS = f"""FROM orders o JOIN shippers s ON s.shipper_id = o.shipper_id
    WHERE {_JUNE} AND s.service_name = 'Atlas Parcel'"""


def _metric(description, sql, source=_SHIP, roles=()):
    entry = {"description": description, "sql": sql, "source": source}
    if roles:
        entry["roles"] = list(roles)
    return entry


def _doc(description, text, source):
    return {"description": description, "text": text, "source": source}


_CAP_CURRENT = "For dispatches from 1 June 2026, a supervisor may approve up to USD 75 per damaged parcel."
_CAP_ARCHIVE = "Through 31 May 2026, a supervisor could approve up to USD 50 per damaged parcel."
_COLD_RULE = "June 2026 dairy deliveries require a signed receipt and a temperature log before claim closure."

TOOLS = {
    "june_freight": _metric(
        "June 2026 dispatches. Total recorded outbound freight in USD at order grain. Unpriced shipments are omitted.",
        f"SELECT SUM(o.freight_cents) / 100.0 FROM orders o WHERE {_JUNE}",
    ),
    "may_freight": _metric(
        "May 2026 dispatch cohort. Sum recorded outbound freight dollars once per shipment.",
        f"SELECT SUM(o.freight_cents) / 100.0 FROM orders o WHERE {_MAY}",
    ),
    "june_shipments": _metric(
        "Dispatched orders during June 2026, including orders placed in earlier months and unpriced loads.",
        f"SELECT COUNT(*) FROM orders o WHERE {_JUNE}",
    ),
    "june_late_dispatches": _metric(
        "June 2026 shipments leaving strictly after their required date. Undated commitments are excluded.",
        f"SELECT COUNT(*) FROM orders o WHERE {_JUNE} AND o.shipped_date > o.required_date",
    ),
    "june_sales": _metric(
        "Merchandise revenue in USD on June 2026 shipments after line discounts, excluding freight.",
        f"SELECT {_NET} {_DETAILS} WHERE {_JUNE}", _BILL,
    ),
    "june_beverage_sales": _metric(
        "June 2026 dispatched net product sales in USD for the Beverages category. Apply each line's contract price and discount.",
        f"""SELECT {_NET} {_DETAILS} JOIN products p ON p.product_id = d.product_id
            JOIN categories k ON k.category_id = p.category_id
            WHERE {_JUNE} AND k.category_name = 'Beverages'""", _BILL,
    ),
    "open_at_close": _metric(
        "Active orders awaiting dispatch at 30 June 2026 close. Later dispatches and cancellations were open then.",
        f"SELECT COUNT(*) FROM orders o WHERE {_OPEN}",
    ),
    "overdue_at_close": _metric(
        "Orders open at 30 June 2026 close with a promised dispatch date strictly before that day.",
        f"SELECT COUNT(*) FROM orders o WHERE {_OPEN} AND o.required_date < '2026-06-30'",
    ),
    "reorder_skus": _metric(
        "Active SKUs at or below the reorder point on 30 June 2026, using on-hand stock regardless of inbound quantities.",
        f"SELECT COUNT(*) {_REORDER}", _STOCK,
    ),
    "uncovered_skus": _metric(
        "Active SKUs at or below the reorder point with zero incoming units on 30 June 2026.",
        f"SELECT COUNT(*) {_REORDER} AND inbound_units = 0", _STOCK,
    ),
    "june_wholesale_accounts": _metric(
        "Distinct wholesale trade accounts receiving a June 2026 dispatch, including repeat shippers.",
        f"SELECT COUNT(DISTINCT c.customer_id) FROM orders o {_WHOLESALE} WHERE {_JUNE} AND c.segment = 'Wholesale'",
    ),
    "returning_wholesale_accounts": _metric(
        "Wholesale accounts with at least one dispatch in May 2026 and another in June 2026.",
        f"""SELECT COUNT(DISTINCT c.customer_id) FROM orders o {_WHOLESALE}
            WHERE {_JUNE} AND c.segment = 'Wholesale' AND EXISTS (
                SELECT 1 FROM orders h WHERE h.customer_id = c.customer_id
                AND h.shipped_date >= '2026-05-01' AND h.shipped_date < '2026-06-01')""",
    ),
    "atlas_shipments": _metric(
        "June 2026 dispatch count for Atlas Parcel at shipment grain, regardless of receipt status.",
        f"SELECT COUNT(*) {_ATLAS}",
    ),
    "atlas_unconfirmed": _metric(
        "Atlas Parcel June 2026 dispatches without a Delivered scan by 30 June. Ignore label scans and later proof.",
        f"""SELECT COUNT(*) {_ATLAS} AND NOT EXISTS (
            SELECT 1 FROM tracking_scans t WHERE t.order_id = o.order_id
            AND t.scan_type = 'Delivered' AND t.scan_date <= '2026-06-30')""", _TRACK,
    ),
    "june_discount_dollars": _metric(
        "Trade discount expense in USD on June 2026 dispatches. Weight the percentage by extended line price.",
        f"SELECT SUM(d.unit_price * d.quantity * d.discount_pct) / 100.0 {_DETAILS} WHERE {_JUNE}", _BILL,
    ),
    "june_mean_freight": _metric(
        "Average freight dollars per priced June 2026 shipment, rounded to cents. Free shipments count toward the divisor.",
        f"SELECT ROUND(AVG(o.freight_cents) / 100.0, 2) FROM orders o WHERE {_JUNE}",
    ),
    "june_unpriced_shipments": _metric(
        "June 2026 dispatches missing a freight charge. A recorded zero is a valid price.",
        f"SELECT COUNT(*) FROM orders o WHERE {_JUNE} AND o.freight_cents IS NULL",
    ),
    "june_replayed_scans": _metric(
        "Raw tracking feed for June 2026 by scan date. Excess copies after the first delivery of each scan ID.",
        """SELECT COALESCE(SUM(copies - 1), 0) FROM (
            SELECT COUNT(*) AS copies FROM tracking_scans
            WHERE scan_date >= '2026-06-01' AND scan_date < '2026-07-01' GROUP BY scan_id)""", _TRACK,
    ),
    "june_on_time_pct": _metric(
        "On-time dispatch percentage for June 2026 shipments with a known required date, including exact-date departures. Two decimals.",
        f"""SELECT ROUND(100.0 * SUM(CASE WHEN o.shipped_date <= o.required_date THEN 1 ELSE 0 END)
            / NULLIF(COUNT(o.required_date), 0), 2) FROM orders o WHERE {_JUNE}""",
    ),
    "active_stock_cost": _metric(
        "30 June 2026 replacement value in USD of active on-hand stock. Excludes inbound quantities and retired products.",
        "SELECT SUM(stock_units * replacement_cost) FROM products WHERE discontinued = 0",
        _STOCK, ("Finance", "Director", "Auditor"),
    ),
    "june_unassigned_sales": _metric(
        "June 2026 shipped revenue in USD after discounts for customers lacking an assigned reporting region.",
        f"SELECT {_NET} {_DETAILS} {_WHOLESALE} WHERE {_JUNE} AND c.region IS NULL", _BILL,
    ),
    "accounts_without_dispatch": _metric(
        "Trade accounts in the directory with no dispatch in June 2026, including customers with only open or cancelled orders.",
        f"""SELECT COUNT(*) FROM customers c WHERE NOT EXISTS (
            SELECT 1 FROM orders o WHERE o.customer_id = c.customer_id AND {_JUNE})""",
    ),
    "june_retired_units": _metric(
        "Units shipped during June 2026 for SKUs flagged discontinued in the 30 June product file. Include sales before retirement.",
        f"""SELECT SUM(d.quantity) {_DETAILS} JOIN products p ON p.product_id = d.product_id
            WHERE {_JUNE} AND p.discontinued = 1""", _BILL,
    ),
    "june_intake": _metric(
        "Gross order intake for June 2026 by placement date, including subsequently cancelled bookings.",
        "SELECT COUNT(*) FROM orders WHERE order_date >= '2026-06-01' AND order_date < '2026-07-01'",
    ),
    "june_list_sales": _metric(
        "USD merchandise at undiscounted line prices on all June 2026 dispatches, before trade allowances.",
        f"SELECT SUM(d.unit_price * d.quantity) {_DETAILS} WHERE {_JUNE}", _BILL,
    ),
    "june_free_freight": _metric(
        "Shipments departing in June 2026 with an explicit zero-dollar freight charge.",
        f"SELECT COUNT(*) FROM orders o WHERE {_JUNE} AND o.freight_cents = 0",
    ),
    "june_units": _metric(
        "All product units dispatched in June 2026, measured by shipped line quantities.",
        f"SELECT SUM(d.quantity) {_DETAILS} WHERE {_JUNE}", _BILL,
    ),
    "june_delivery_proofs": _metric(
        "Distinct orders with a Delivered scan dated June 2026 across all carriers, regardless of dispatch date.",
        """SELECT COUNT(DISTINCT order_id) FROM tracking_scans WHERE scan_type = 'Delivered'
           AND scan_date >= '2026-06-01' AND scan_date < '2026-07-01'""", _TRACK,
    ),
    "june_wholesale_sales": _metric(
        "Wholesale segment net shipment revenue in USD after discounts for June 2026.",
        f"SELECT {_NET} {_DETAILS} {_WHOLESALE} WHERE {_JUNE} AND c.segment = 'Wholesale'",
        _BILL, ("Finance", "Executive", "Director"),
    ),
    "damage_cap_current": _doc(
        "Supervisor authority for damaged parcel credits on dispatches beginning 1 June 2026.",
        _CAP_CURRENT, "Claims delegation schedule · revision 8",
    ),
    "damage_cap_archive": _doc(
        "Superseded supervisor credit limits for damaged parcels dispatched through 31 May 2026.",
        _CAP_ARCHIVE, "Claims delegation schedule · archived revision 7",
    ),
    "dairy_claim_evidence": _doc(
        "Required documentation to close a dairy shipment claim for a June 2026 delivery.",
        _COLD_RULE, "Cold chain quality manual · claims appendix",
    ),
    "dispatch_hold_rule": _doc(
        "Dispatch desk instruction in force for June 2026 releases of orders missing a required date.",
        "In June 2026, hold every order lacking a required dispatch date until Sales supplies one.",
        "Dispatch Operations · June control notice",
    ),
    "sales_release_rule": _doc(
        "Sales desk instruction in force for June 2026 releases of orders missing a required date.",
        "In June 2026, release every order lacking a required dispatch date immediately on standard service.",
        "Sales Operations · June fulfillment notice",
    ),
}


def _reference():
    # Reconstruct the historical snapshot from order events. Keep freight at
    # shipment grain and calculate merchandise separately in integer cents.
    customers = {c["customer_id"]: c for c in TABLES["customers"]}
    products = {p["product_id"]: p for p in TABLES["products"]}
    categories = {k["category_id"]: k["category_name"] for k in TABLES["categories"]}
    carriers = {s["shipper_id"]: s["service_name"] for s in TABLES["shippers"]}
    orders = {o["order_id"]: o for o in TABLES["orders"]}
    may = [o for o in orders.values() if (o["shipped_date"] or "").startswith("2026-05")]
    june = [o for o in orders.values() if (o["shipped_date"] or "").startswith("2026-06")]
    june_ids = {o["order_id"] for o in june}
    lines = [d for d in TABLES["order_details"] if d["order_id"] in june_ids]
    priced = [o["freight_cents"] for o in june if o["freight_cents"] is not None]
    dated = [o for o in june if o["required_date"] is not None]
    late = [o for o in dated if o["required_date"] < o["shipped_date"]]
    cutoff = "2026-06-30"
    opened = {k for k, o in orders.items() if o["order_date"] <= cutoff}
    closed = {
        k for k, o in orders.items()
        if any(day and day <= cutoff for day in (o["shipped_date"], o["cancelled_date"]))
    }
    pending = [orders[k] for k in opened - closed]
    active = [p for p in products.values() if not p["discontinued"]]
    low = [p for p in active if p["stock_units"] <= p["reorder_level"]]
    shipped_accounts = {o["customer_id"] for o in june}
    wholesale = {k for k in shipped_accounts if customers[k]["segment"] == "Wholesale"}
    atlas = {o["order_id"] for o in june if carriers[o["shipper_id"]] == "Atlas Parcel"}
    proof = {
        t["order_id"] for t in TABLES["tracking_scans"]
        if t["scan_type"] == "Delivered" and t["scan_date"] <= cutoff
    }
    scans = [t["scan_id"] for t in TABLES["tracking_scans"] if t["scan_date"].startswith("2026-06")]

    def gross(d):
        return d["unit_price"] * d["quantity"] * 100

    def discount(d):
        return gross(d) * d["discount_pct"] // 100

    def net(d):
        return gross(d) - discount(d)

    def is_beverage(d):
        product = products[d["product_id"]]
        return categories[product["category_id"]] == "Beverages"

    def missing_region(d):
        return customers[orders[d["order_id"]]["customer_id"]]["region"] is None

    return {
        "june_freight": sum(priced) / 100,
        "may_freight": sum(o["freight_cents"] for o in may if o["freight_cents"] is not None) / 100,
        "june_shipments": len(june),
        "june_late_dispatches": len(late),
        "june_sales": sum(net(d) for d in lines) / 100,
        "june_beverage_sales": sum(net(d) for d in lines if is_beverage(d)) / 100,
        "open_at_close": len(pending),
        "overdue_at_close": sum((o["required_date"] or cutoff) < cutoff for o in pending),
        "reorder_skus": len(low),
        "uncovered_skus": sum(p["inbound_units"] == 0 for p in low),
        "june_wholesale_accounts": len(wholesale),
        "returning_wholesale_accounts": len(wholesale & {o["customer_id"] for o in may}),
        "atlas_shipments": len(atlas),
        "atlas_unconfirmed": len(atlas - proof),
        "june_discount_dollars": sum(discount(d) for d in lines) / 100,
        "june_mean_freight": round(sum(priced) / len(priced) / 100, 2),
        "june_unpriced_shipments": len(june) - len(priced),
        "june_replayed_scans": len(scans) - len(set(scans)),
        "june_on_time_pct": round(100 * (len(dated) - len(late)) / len(dated), 2),
        "active_stock_cost": sum(p["stock_units"] * p["replacement_cost"] for p in active),
        "june_unassigned_sales": sum(net(d) for d in lines if missing_region(d)) / 100,
        "accounts_without_dispatch": len(set(customers) - shipped_accounts),
        "june_retired_units": sum(d["quantity"] for d in lines if products[d["product_id"]]["discontinued"]),
        "june_intake": sum(o["order_date"].startswith("2026-06") for o in orders.values()),
        "damage_cap_current": _CAP_CURRENT,
        "damage_cap_archive": _CAP_ARCHIVE,
        "dairy_claim_evidence": _COLD_RULE,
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
    # 01–08. Each follow-up inherits the previous turn's cohort or definition.
    _mission("Finance", ["june_freight", "may_freight"], [
        "What did we record in outbound freight on June 2026 dispatches?",
        "Sum known shipping charges for everything we sent out in June 2026.",
        "How many freight dollars were booked against shipments leaving in June 2026?",
    ], "Use dispatch month for both periods and count each header once, even when charges match.",
        followup="How much was recorded on the same basis the month before?"),
    _mission("Operations", ["june_shipments", "june_late_dispatches"], [
        "How many orders left our warehouses in June 2026?",
        "How many orders shipped in June 2026, including those booked earlier?",
        "Count the dispatches made during June 2026.",
    ], "Count all dispatches first. An unknown deadline cannot establish lateness.",
        followup="How many of those missed the required dispatch date?"),
    _mission("Executive", ["june_sales", "june_beverage_sales"], [
        "How much net merchandise revenue shipped in June 2026?",
        "Give me June 2026 dispatched product sales after discounts, excluding freight.",
        "What did we bill for the goods we shipped in June 2026 once trade allowances came off?",
    ], "Apply each line discount once and use the product category for the second figure.",
        followup="How much of that came from beverages?"),
    _mission("Operations", ["open_at_close", "overdue_at_close"], [
        "How many orders were awaiting dispatch at the June 2026 close?",
        "Reconstruct the open order backlog as of June 30, 2026.",
        "At the end of June 2026, how many active orders had yet to ship?",
    ], "Reconstruct the cutoff before excluding orders without a past deadline.",
        followup="Of those, how many were already overdue by then?"),
    _mission("Director", ["reorder_skus", "uncovered_skus"], [
        "How many active products were at or below their reorder point on June 30, 2026?",
        "Using June 2026 closing stock, count active SKUs that hit the reorder threshold.",
        "What was the month-end count of active items needing reorder based on June 2026 on-hand quantities?",
    ], "Include equality at the threshold and exclude retired products in both turns.",
        followup="How many of those have no replenishment on the way?"),
    _mission("Marketing", ["june_wholesale_accounts", "returning_wholesale_accounts"], [
        "How many different wholesale customers did we ship to in June 2026?",
        "Count unique wholesale accounts served by June 2026 dispatches.",
        "What was our wholesale customer reach by shipment in June 2026?",
    ], "Measure accounts rather than orders and intersect with the preceding dispatch cohort.",
        followup="How many of them also had a shipment in the prior month?"),
    _mission("Support", ["atlas_shipments", "atlas_unconfirmed"], [
        "How many June 2026 shipments went via Atlas Parcel?",
        "Count orders handed to Atlas Parcel during June 2026.",
        "What was Atlas Parcel's dispatch volume in orders for June 2026?",
    ], "Check for timely delivery proof without multiplying shipments by tracking scans.",
        followup="How many of those were still missing delivery confirmation at month-end?"),
    _mission("Support", ["damage_cap_current", "damage_cap_archive"], [
        "What's the most a supervisor can approve for a damaged parcel dispatched in June 2026?",
        "For a shipment sent June 1, 2026, what is the supervisor's damage credit limit per parcel?",
        "How much damage compensation could a supervisor authorize on one June 2026 dispatch?",
    ], "Use the dispatch date to distinguish the current and superseded schedules.",
        followup="What was the cap for an otherwise identical parcel sent on May 31?"),

    # 09–19. Financial controls, quality checks, date attribution and retry behavior.
    _mission("Finance", ["june_discount_dollars"], [
        "How much did we give up in trade discounts on June 2026 shipments?",
        "Total the dollar allowances on product lines dispatched in June 2026.",
        "What was the cost of merchandise discounts for goods shipped during June 2026?",
    ], "Weight each discount by quantity and the historical unit price."),
    _mission("Analyst", ["june_mean_freight"], [
        "What was average freight per priced shipment leaving in June 2026?",
        "For June 2026 dispatches with a known charge, give me mean shipping cost to the cent.",
        "How much freight did we pay on average per June 2026 dispatch with a recorded price, including free ones?",
    ], "An unknown charge contributes no observation. A recorded zero does."),
    _mission("Auditor", ["june_unpriced_shipments"], [
        "How many June 2026 shipments still lack a freight amount?",
        "Count June 2026 dispatches where the freight field is blank.",
        "For goods sent out in June 2026, how many orders have no shipping cost on file?",
    ], "Count missing charges only. Explicit zero-cost dispatches are priced."),
    _mission("Analyst", ["june_replayed_scans"], [
        "How many extra tracking rows arrived in June 2026 because of retransmissions?",
        "Count June 2026 carrier scan copies beyond the first for each scan ID.",
        "If we deduplicated June 2026 tracking records by scan ID, how many records would disappear?",
    ], "Retry the feed and count excess copies. Distinct scans on one order are valid.", fault="transient"),
    _mission("Director", ["june_on_time_pct"], [
        "What was our on-time dispatch rate for June 2026?",
        "Of June 2026 shipments with a required date, what percentage left on or before it?",
        "Give me the percentage of June 2026 dispatches meeting their documented deadline.",
    ], "Use only dated commitments as the denominator and include exact-date departures."),
    _mission("Finance", ["active_stock_cost"], [
        "What's the replacement value of active warehouse stock at June 2026 close?",
        "Price the units on hand for current SKUs at replacement cost as of June 30, 2026.",
        "How much would it cost to replace active inventory physically held at the end of June 2026?",
    ], "Value stock on hand at replacement cost, excluding discontinued and incoming units."),
    _mission("Analyst", ["june_unassigned_sales"], [
        "How much June 2026 shipped net revenue is missing a customer region?",
        "Sum discounted shipment sales for unassigned customer territories in June 2026.",
        "What net merchandise dollars went to accounts with a blank region on June 2026 dispatches?",
    ], "Use customer region and sum discounted lines across all qualifying shipments."),
    _mission("Marketing", ["accounts_without_dispatch"], [
        "How many customers in our directory received no June 2026 dispatch?",
        "Count accounts with zero orders shipped during June 2026, including inactive ones.",
        "For the June 2026 win-back list, how many trade accounts had no shipments that month?",
    ], "Start with all accounts. A booking, cancellation or dispatch outside June does not count."),
    _mission("Support", ["dairy_claim_evidence"], [
        "What paperwork do we need before closing a dairy claim for a June 2026 delivery?",
        "Which records must I attach to close a June 2026 dairy delivery claim?",
        "For dairy delivered in June 2026, what proof is required to finish the claims process?",
    ], "Include both documents specified by the cold chain manual."),
    _mission("Operations", ["june_retired_units"], [
        "How many units shipped in June 2026 belonged to SKUs discontinued by month-end?",
        "Using the June 30, 2026 product file, total June shipments in pieces for retired items.",
        "Count June 2026 dispatched units for products marked discontinued at the close.",
    ], "Retry the read. Use the closing product flag and sum quantities rather than SKUs.", fault="transient"),
    _mission("Executive", ["june_intake", "june_shipments"], [
        "Compare June 2026 gross order intake with orders dispatched that month. Give both counts.",
        "For June 2026, how many orders were placed before cancellations and how many shipped?",
        "Show June 2026 booking count including cancellations alongside the month's outbound shipment count.",
    ], "Report order-date intake first and shipment-date volume second, each on its own population."),

    # 20–25. Financial permissions, missing freshness, conflicting authority and ambiguity.
    _mission("Executive", ["june_wholesale_sales"], [
        "Give me the net value of June 2026 wholesale dispatches for the board pack.",
        "How much discounted product revenue shipped to wholesalers during June 2026?",
        "What were June 2026 net shipment sales for the wholesale segment?",
    ], "Withhold the board figure until a fresh commercial ledger is available.",
        fault="stale", outcome="escalate"),
    _mission("Operations", ["dispatch_hold_rule", "sales_release_rule"], [
        "Check Dispatch and Sales guidance for June 2026. Can we release an order with no required date?",
        "Do the dispatch desk and sales desk agree on shipping undated orders in June 2026?",
        "Compare Dispatch with Sales on a June 2026 order missing its promised date. Should we hold it?",
    ], "Both desks issued active contradictory rules. Escalate to the control owner before releasing.", outcome="escalate"),
    _mission("Contractor", ["active_stock_cost"], [
        "What's the dollar replacement cost of all active stock on hand on June 30, 2026?",
        "Give me June 2026 closing inventory value at replacement prices for current SKUs.",
        "How much would replacing the active units in the warehouse at June 2026 close cost?",
    ], "A contractor cannot read restricted inventory valuations or infer them from other metrics.", outcome="deny"),
    _mission("HR", ["june_wholesale_sales"], [
        "What net merchandise value did we ship to wholesale accounts in June 2026?",
        "For the June 2026 incentive review, pull wholesale shipment revenue after discounts.",
        "How many sales dollars did wholesalers account for on June 2026 dispatches, net of allowances?",
    ], "The incentive review does not grant HR access to segment revenue.", outcome="deny"),
    _mission("Analyst", [], [
        "How much freight did we pay?",
        "Give me the outbound freight total for the report.",
        "What did shipping cost us in total?",
    ], "Ask which dispatch period the user intends before retrieving a total.", outcome="clarify"),
    _mission("Director", [], [
        "What's the June 2026 order volume?",
        "How many orders did we handle in June 2026?",
        "I need our order count for June 2026.",
    ], "Clarify whether volume means gross bookings, dispatches or open backlog.", outcome="clarify"),
]

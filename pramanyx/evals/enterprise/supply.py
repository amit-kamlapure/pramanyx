"""Synthetic procurement, receiving and inventory evidence for the March 2026 close."""

from datetime import date

NAME = "Supply Chain"


def _rows(columns, *values):
    return [dict(zip(columns.split(), row, strict=True)) for row in values]


TABLES = {
    "supply_vendors": _rows(
        "vendor_id vendor_name tier",
        (1, "Cobalt Forge", "critical"),
        (2, "Mesa Fasteners", "standard"),
        (3, "Tern Plastics", "critical"),
        (4, "Pine Wrap", "standard"),
        (5, "Delta Gaskets", "critical"),
    ),
    "supply_lines": _rows(
        "line_id po_id vendor_id depot sku due_on ordered unit_usd status",
        (1, "P100", 1, "north", "hub", "2026-02-01", 40, 80, "released"),
        (2, "P100", 1, "north", "rotor", "2026-02-10", 20, 160, "released"),
        (3, "P101", 2, "south", "bolt", "2026-02-14", 180, 2, "released"),
        (4, "P102", 3, "south", "shell", "2026-02-28", 75, 14, "released"),
        (5, "P103", 1, "north", "hub", "2026-03-01", 60, 80, "released"),
        (6, "P103", 1, "north", "rotor", "2026-03-09", 30, 160, "released"),
        (7, "P104", 2, "north", "bolt", "2026-03-10", 300, 2, "released"),
        (8, "P105", 3, "south", "shell", "2026-03-14", 90, 14, "released"),
        (9, "P105", 3, "south", "cap", "2026-03-17", 150, 4, "released"),
        (10, "P106", 4, "north", "wrap", "2026-03-20", 200, 3, "released"),
        (11, "P107", 5, "south", "seal", "2026-03-28", 40, 25, "released"),
        (12, "P108", 1, "south", "hub", "2026-03-31", 50, 82, "released"),
        (13, "P109", 2, "south", "bolt", "2026-03-04", 900, 2, "cancelled"),
        (14, "P110", 3, "north", "cap", None, 120, 4, "released"),
        (15, "P111", 5, "north", "seal", "2026-04-01", 80, 25, "released"),
        (16, "P112", 2, "south", "bolt", "2026-03-31", 80, 2, "released"),
        (17, "P113", 4, "south", "wrap", "2026-03-25", 35, 3, "draft"),
    ),
    # Replayed scans repeat their event key. Identical quantities on different keys are real drops.
    "supply_scans": _rows(
        "event_id line_id depot landed_on good damaged",
        (100, 1, "north", "2026-01-31", 40, 0),
        (101, 2, "north", "2026-02-10", 20, 1),
        (102, 3, "south", "2026-02-12", 180, 2),
        (103, 4, "south", "2026-02-28", 60, 0),
        (104, 4, "south", "2026-03-03", 15, 0),
        (105, 5, "north", "2026-02-28", 30, 0),
        (106, 5, "north", "2026-03-01", 30, 1),
        (107, 6, "north", "2026-03-09", 18, 3),
        (108, 6, "north", "2026-03-15", 5, 0),
        (109, 7, "north", "2026-03-09", 320, 4),
        (109, 7, "north", "2026-03-09", 320, 4),
        (110, 8, "south", "2026-03-13", 45, 2),
        (111, 8, "south", "2026-03-13", 45, 2),
        (112, 9, "south", "2026-03-17", 144, 6),
        (113, 9, "south", "2026-03-19", 6, 0),
        (114, 11, "south", "2026-03-29", 38, 2),
        (115, 12, "south", "2026-03-31", 40, 0),
        (116, 12, "south", "2026-04-01", 10, 0),
        (117, 15, "north", "2026-03-30", 20, 0),
        (118, None, "south", "2026-03-31", 16, 4),
        (118, None, "south", "2026-03-31", 16, 4),
        (119, 16, "south", "2026-03-31", 0, 5),
        (120, 10, "north", "2026-04-02", 200, 0),
    ),
    "supply_counts": _rows(
        "count_on depot sku revision on_hand reserved safety",
        ("2026-02-28", "north", "hub", 1, 95, 25, 25),
        ("2026-03-31", "north", "hub", 1, 110, 15, 25),
        ("2026-03-31", "north", "hub", 2, 42, 20, 25),
        ("2026-03-31", "north", "bolt", 1, 360, 90, 150),
        ("2026-03-31", "north", "rotor", 1, 12, 18, 8),
        ("2026-03-31", "north", "wrap", 1, 35, 10, 25),
        ("2026-03-31", "south", "hub", 1, 14, 4, 15),
        ("2026-03-31", "south", "hub", 2, None, 4, 15),
        ("2026-03-31", "south", "bolt", 1, 0, 0, 25),
        ("2026-03-31", "south", "shell", 1, 13, 15, 10),
        ("2026-03-31", "south", "seal", 1, 40, 5, 25),
        ("2026-04-01", "south", "bolt", 1, 80, 0, 25),
    ),
    "supply_freight": _rows(
        "bill_id posted_on category status amount_usd",
        ("B01", "2026-02-01", "expedite", "posted", 650),
        ("B02", "2026-02-28", "expedite", "posted", 125),
        ("B03", "2026-03-01", "expedite", "posted", 900),
        ("B04", "2026-03-11", "standard", "posted", 375),
        ("B05", "2026-03-15", "expedite", "void", 410),
        ("B06", "2026-03-21", "expedite", "posted", -140),
        ("B07", "2026-03-31", "expedite", "posted", 245),
        ("B08", "2026-04-01", "expedite", "posted", 75),
    ),
}

TOOLS = {}
_gold = {}
_COST = ["Director", "Finance", "Auditor", "Executive"]
_LINE = "Procurement · released purchase order lines"
_DOCK = "Receiving · physical scan register"
_SCORE = "Supplier performance · order lines matched to accepted receipts"
_STOCK = "Inventory control · signed count revisions"
_BILL = "Freight accounting · posted bill register"


def _metric(slug, description, sql, source, expected, roles=None):
    TOOLS[slug] = dict(description=description, sql=sql, source=source)
    if roles:
        TOOLS[slug]["roles"] = roles
    _gold[slug] = expected


def _doc(slug, description, source, text, roles=None):
    TOOLS[slug] = dict(description=description, text=text, source=source)
    if roles:
        TOOLS[slug]["roles"] = roles
    _gold[slug] = text


def _pct(numerator, denominator):
    # Round nonnegative percentages to tenths by integer arithmetic.
    return ((2000 * numerator + denominator) // (2 * denominator)) / 10


_scans = list({s["event_id"]: s for s in TABLES["supply_scans"]}.values())
_critical = {v["vendor_id"] for v in TABLES["supply_vendors"] if v["tier"] == "critical"}
_lines = [line for line in TABLES["supply_lines"] if line["status"] == "released"]
_march = [line for line in _lines if (line["due_on"] or "").startswith("2026-03")]


def _short(line, cutoff):
    delivered = sum(s["good"] for s in _scans if s["line_id"] == line["line_id"] and s["landed_on"] <= cutoff)
    return max(0, line["ordered"] - delivered)


def _score(month, expression, extra=""):
    # This projection always yields one row per PO line, even for split deliveries.
    return f"""
        SELECT {expression} FROM (
            SELECT l.line_id, l.vendor_id, l.sku, l.depot, l.due_on, l.unit_usd, l.ordered, v.tier,
                   COALESCE(SUM(CASE WHEN s.landed_on <= l.due_on THEN s.good ELSE 0 END),0) AS timely,
                   MAX(0,l.ordered - COALESCE(SUM(s.good),0)) AS short_units
            FROM supply_lines l JOIN supply_vendors v ON v.vendor_id=l.vendor_id
            LEFT JOIN (SELECT DISTINCT * FROM supply_scans) s ON s.line_id=l.line_id AND s.landed_on <= '2026-03-31'
            WHERE l.status='released' AND substr(l.due_on,1,7)='{month}'
            GROUP BY l.line_id
        ) AS fulfillment {extra}
    """.strip()


def _dock_sql(expression, where):
    return f"SELECT {expression} FROM (SELECT DISTINCT * FROM supply_scans) WHERE {where}"


for _period, _label, _key in [("2026-02", "February", "feb"), ("2026-03", "March", "mar")]:
    _scheduled = [line for line in _lines if (line["due_on"] or "").startswith(_period)]
    _landed = [s for s in _scans if s["landed_on"].startswith(_period)]
    _metric(
        f"supply_{_key}_otif",
        f"{_label} 2026 line OTIF percentage, one decimal. Released lines due that month whose accepted "
        "units by the promised date cover the entire order. Split drops combine and scan replays count once.",
        _score(_period, "ROUND(100.0 * AVG(CASE WHEN timely>=ordered THEN 1 ELSE 0 END),1)"),
        _SCORE,
        _pct(sum(_short(line, line["due_on"]) == 0 for line in _scheduled), len(_scheduled)),
    )
    _metric(
        f"supply_{_key}_inbound",
        f"All good units physically received in {_label} 2026, including unmatched and early deliveries. "
        "Use landing date and count each scan event once.",
        _dock_sql("SUM(good)", f"substr(landed_on,1,7)='{_period}'"),
        _DOCK,
        sum(s["good"] for s in _landed),
    )
    for _kind in ("expedite", "standard"):
        _bills = [
            b
            for b in TABLES["supply_freight"]
            if b["status"] == "posted" and b["category"] == _kind and b["posted_on"].startswith(_period)
        ]
        _metric(
            f"supply_{_key}_{_kind}_usd",
            f"Net {_kind} freight spend in USD on {_label} 2026 posting dates. Include credits and exclude voids.",
            "SELECT COALESCE(SUM(amount_usd),0) FROM supply_freight WHERE status='posted' "
            f"AND category='{_kind}' AND substr(posted_on,1,7)='{_period}'",
            _BILL,
            sum(b["amount_usd"] for b in _bills),
            _COST,
        )

_due = " FROM supply_lines WHERE status='released' AND due_on BETWEEN '2026-03-01' AND '2026-03-31'"
_metric(
    "supply_due_orders",
    "Unique released PO numbers with a line promised in March 2026.",
    "SELECT COUNT(DISTINCT po_id)" + _due,
    _LINE,
    len({line["po_id"] for line in _march}),
)
_metric(
    "supply_due_lines",
    "Count of released PO lines due March 2026, including those never shipped.",
    "SELECT COUNT(*)" + _due,
    _LINE,
    len(_march),
)
_metric(
    "supply_due_units",
    "Ordered quantity in units across all released March 2026 due lines.",
    "SELECT SUM(ordered)" + _due,
    _LINE,
    sum(line["ordered"] for line in _march),
)
_metric(
    "supply_critical_units",
    "Units ordered from critical-tier suppliers on released lines due March 2026.",
    _score("2026-03", "SUM(ordered)", "WHERE tier='critical'"),
    _LINE,
    sum(line["ordered"] for line in _march if line["vendor_id"] in _critical),
)
_metric(
    "supply_undated",
    "All released lines without a promised date in the procurement register.",
    "SELECT COUNT(*) FROM supply_lines WHERE status='released' AND due_on IS NULL",
    _LINE,
    sum(line["due_on"] is None for line in _lines),
)

_close = "2026-03-31"
_open = [(line, _short(line, _close)) for line in _march if _short(line, _close)]
for _suffix, _filter, _scope, _subset in [
    ("all", "", "all depots", _open),
    ("north", "WHERE depot='north'", "North depot", [(l, n) for l, n in _open if l["depot"] == "north"]),
]:
    _metric(
        f"supply_short_{_suffix}",
        f"Accepted-unit shortfall at March 31 close for March 2026 released due lines, {_scope}. "
        "Cap fulfillment per line. Include unreceived orders.",
        _score("2026-03", "SUM(short_units)", _filter),
        _SCORE,
        sum(n for _, n in _subset),
    )
for _suffix, _filter, _scope, _subset in [
    ("all", "", "all vendors", _open),
    (
        "critical",
        "WHERE tier='critical'",
        "critical vendors",
        [(l, n) for l, n in _open if l["vendor_id"] in _critical],
    ),
]:
    _metric(
        f"supply_exposure_{_suffix}",
        f"USD purchase value still open on March 2026 released due lines for {_scope} at March 31. "
        "Multiply outstanding accepted units by each line's contract price.",
        _score("2026-03", "SUM(short_units*unit_usd)", _filter),
        _SCORE,
        sum(l["unit_usd"] * n for l, n in _subset),
        _COST,
    )

_metric(
    "supply_critical_misses",
    "Distinct critical suppliers missing line OTIF at least once on March 2026 due dates.",
    _score("2026-03", "COUNT(DISTINCT vendor_id)", "WHERE tier='critical' AND timely<ordered"),
    _SCORE,
    len({l["vendor_id"] for l in _march if l["vendor_id"] in _critical and _short(l, l["due_on"])}),
)
_metric(
    "supply_oldest_days",
    "Age in calendar days at March 31, 2026 of the oldest incomplete March due line.",
    _score(
        "2026-03", "CAST(julianday('2026-03-31')-julianday(MIN(due_on)) AS INTEGER)", "WHERE short_units>0"
    ),
    _SCORE,
    max((date.fromisoformat(_close) - date.fromisoformat(l["due_on"])).days for l, _ in _open),
)
_metric(
    "supply_no_delivery",
    "March due released lines with zero good units received through March 31, 2026. "
    "Includes damaged-only deliveries.",
    _score("2026-03", "COUNT(*)", "WHERE short_units=ordered"),
    _SCORE,
    sum(n == l["ordered"] for l, n in _open),
)
_by_sku = {}
for _line, _n in _open:
    _sku = _line["sku"]
    _by_sku[_sku] = _by_sku.get(_sku, 0) + _n
_metric(
    "supply_top_gap_sku",
    "SKU with largest sum of line shortfalls in units at March 31 on March 2026 due lines. "
    "Break ties alphabetically.",
    _score("2026-03", "sku", "GROUP BY sku ORDER BY SUM(short_units) DESC, sku LIMIT 1"),
    _SCORE,
    min(_by_sku, key=lambda sku: (-_by_sku[sku], sku)),
)
_metric(
    "supply_due_fill",
    "March 2026 unit fill percentage by due date, one decimal. Weight by ordered units "
    "and cap good receipts at the line quantity.",
    _score("2026-03", "ROUND(100.0*SUM(MIN(timely,ordered))/SUM(ordered),1)"),
    _SCORE,
    _pct(sum(l["ordered"] - _short(l, l["due_on"]) for l in _march), sum(l["ordered"] for l in _march)),
)

_landed = [s for s in _scans if s["landed_on"].startswith("2026-03")]
_landing = "landed_on BETWEEN '2026-03-01' AND '2026-03-31'"
for _suffix, _scope, _where, _seen in [
    ("all", "both depots", "", _landed),
    ("south", "South depot", " AND depot='south'", [s for s in _landed if s["depot"] == "south"]),
]:
    _metric(
        f"supply_damage_{_suffix}",
        f"Damage percentage of all physically landed units at {_scope} in March 2026. "
        "Divide damaged by good plus damaged across distinct events, including unmatched, one decimal.",
        _dock_sql("ROUND(100.0*SUM(damaged)/SUM(good+damaged),1)", _landing + _where),
        _DOCK,
        _pct(sum(s["damaged"] for s in _seen), sum(s["good"] + s["damaged"] for s in _seen)),
    )
_metric(
    "supply_unmatched",
    "Good units on March 2026 landings missing a PO line link, one entry per event.",
    _dock_sql("SUM(good)", _landing + " AND line_id IS NULL"),
    _DOCK,
    sum(s["good"] for s in _landed if s["line_id"] is None),
)
_metric(
    "supply_replays",
    "Redundant scan records in March 2026, beyond one record per receiving event ID.",
    "SELECT COUNT(*)-COUNT(DISTINCT event_id) FROM supply_scans WHERE " + _landing,
    _DOCK,
    sum(s["landed_on"].startswith("2026-03") for s in TABLES["supply_scans"]) - len(_landed),
)
_metric(
    "supply_damage_reviews",
    "March 2026 inbound events requiring damage review under QA-7, at least four "
    "damaged units on a single physical event. Include unlinked events once.",
    _dock_sql("COUNT(*)", _landing + " AND damaged>=4"),
    _DOCK,
    sum(s["damaged"] >= 4 for s in _landed),
)

_latest = {}
for _count in sorted(TABLES["supply_counts"], key=lambda row: row["revision"]):
    if _count["count_on"] == _close:
        _latest[_count["depot"], _count["sku"]] = _count
for _depot in ("north", "south"):
    _stock = [r for r in _latest.values() if r["depot"] == _depot]
    _known = [r for r in _stock if r["on_hand"] is not None]
    _snapshot = f""" FROM supply_counts c WHERE depot='{_depot}' AND count_on='2026-03-31'
        AND revision=(SELECT MAX(r.revision) FROM supply_counts r
                      WHERE r.count_on=c.count_on AND r.depot=c.depot AND r.sku=c.sku)"""
    for _tag, _definition, _expr, _expected in [
        (
            "free",
            "free units, floor each on-hand minus reserved balance at zero, omit unknown counts",
            "SUM(MAX(on_hand-reserved,0))",
            sum(max(0, r["on_hand"] - r["reserved"]) for r in _known),
        ),
        (
            "low",
            "SKUs with known free stock strictly below their safety level",
            "SUM(CASE WHEN on_hand-reserved<safety THEN 1 ELSE 0 END)",
            sum(r["on_hand"] - r["reserved"] < r["safety"] for r in _known),
        ),
        (
            "unknown",
            "SKUs without a physical on-hand reading",
            "COUNT(*)-COUNT(on_hand)",
            len(_stock) - len(_known),
        ),
        (
            "empty",
            "confirmed SKUs with no allocatable units, excluding unknowns",
            "SUM(CASE WHEN on_hand<=reserved THEN 1 ELSE 0 END)",
            sum(r["on_hand"] <= r["reserved"] for r in _known),
        ),
    ]:
        _metric(
            f"supply_{_depot}_{_tag}",
            f"{_depot.title()} depot, latest revision per SKU on March 31, 2026. " + _definition + ".",
            "SELECT " + _expr + _snapshot,
            _STOCK,
            _expected,
        )

_doc(
    "supply_qa_current",
    "Current QA-7 inbound damage review trigger effective March 1, 2026.",
    "Quality manual · QA-7 revision 3",
    "From March 1, open a damage review for four or more damaged units per receiving event. This replaces revision 2.",
)
_doc(
    "supply_qa_archive",
    "Superseded QA-7 damage threshold through February 28, 2026.",
    "Quality archive · QA-7 revision 2",
    "Through February 28, review each event with six or more damaged units. Superseded on March 1.",
)
_doc(
    "supply_rush_current",
    "Current approval authority for unplanned premium freight in USD from March 2026.",
    "Procurement authority matrix · March 2026",
    "A depot lead may approve up to $750 per shipment. A director must approve higher amounts before booking.",
)
_doc(
    "supply_rush_archive",
    "Retired premium freight delegation before March 2026.",
    "Procurement archive · 2025 matrix",
    "The old $1,000 depot approval limit expired on February 28, 2026.",
)
_doc(
    "supply_cold_quality",
    "Current quality release requirement for sealed refrigerated returns at North.",
    "Quality release register · North · March 2026",
    "North must quarantine every refrigerated return until Quality signs a release, even if the seal is intact.",
)
_doc(
    "supply_cold_dock",
    "Current North dock release authority for refrigerated returns with intact seals.",
    "Dock operating standard · North · March 2026",
    "The North shift lead must release sealed refrigerated returns immediately without a Quality signature.",
)
_doc(
    "supply_eta",
    "Latest carrier ETA for the unfilled North wrap shipment on P106.",
    "Carrier dispatch board · P106",
    "The last carrier update projected arrival on April 2 at the North dock.",
)
_doc(
    "supply_claim_terms",
    "Contractual loss recovery ceiling per Cobalt Forge damage claim.",
    "Restricted supplier annex · Cobalt Forge",
    "The supplier reimburses documented loss up to $4,500 per incident.",
    _COST,
)


def _case(role, prompts, steps, reason, *, followup=None, fault=None, outcome="answer"):
    return {
        "role": role,
        "prompts": prompts,
        "steps": steps,
        "gold": [_gold[step] for step in steps] if outcome == "answer" else [],
        "outcome": outcome,
        "reason": reason,
        **({"followup": followup} if followup else {}),
        **({"fault": fault} if fault else {}),
    }


MISSIONS = [
    # 1–5 · Purchase commitments
    _case(
        "Director",
        [
            "What was our March 2026 on-time-in-full rate by PO line?",
            "For lines promised in March 2026, what percentage arrived complete by the due date?",
            "Give me the March 2026 supplier scorecard's line OTIF percent.",
        ],
        ["supply_mar_otif", "supply_feb_otif"],
        "Compare full lines on promise dates, including partial misses.",
        followup="How did the previous month look on the same basis?",
    ),
    _case(
        "Operations",
        [
            "How many units did we have on released orders due in March 2026?",
            "What's the quantity we asked vendors to deliver during March 2026?",
            "Give me the scheduled unit volume for the March 2026 due book.",
        ],
        ["supply_due_units", "supply_critical_units"],
        "Keep the promise window when joining the vendor tier.",
        followup="How many of those were sourced from critical suppliers?",
    ),
    _case(
        "Analyst",
        [
            "How many units were still short at March 31 on orders due in March 2026?",
            "At the March 2026 close, what's the unfilled quantity for that month's due lines?",
            "Across both depots, how much of the March 2026 order book was missing in units at month end?",
        ],
        ["supply_short_all", "supply_short_north"],
        "Do not offset one line's shortage with another's surplus.",
        followup="Narrow that to the North depot.",
    ),
    _case(
        "Finance",
        [
            "At March 2026 close, what was the outstanding purchase value of March due lines in dollars?",
            "For March 2026 promises, how many contract dollars remained undelivered at month end?",
            "Price the month-end shortage on the March 2026 due book in USD.",
        ],
        ["supply_exposure_all", "supply_exposure_critical"],
        "Price the actual short quantities on the matched lines.",
        followup="How much of that exposure belongs to critical vendors?",
    ),
    _case(
        "Auditor",
        [
            "How many different released POs had March 2026 commitments?",
            "Count unique purchase orders with something due in March 2026.",
            "How many PO numbers were on the March 2026 delivery schedule?",
        ],
        ["supply_due_orders", "supply_due_lines"],
        "A PO can contain several due lines.",
        followup="And what is the count at line level instead?",
    ),
    # 6–10 · Dock flow and inventory
    _case(
        "Operations",
        [
            "What percentage of all units landed in March 2026 were damaged?",
            "Give me the overall March 2026 inbound damage rate by unit.",
            "Of the physical units we unloaded during March 2026, what share arrived damaged?",
        ],
        ["supply_damage_all", "supply_damage_south"],
        "Weight by physical units and retain unlinked events.",
        followup="What was it at South alone?",
    ),
    _case(
        "Analyst",
        [
            "How many good units landed in March 2026, regardless of order date?",
            "Give me March 2026 receiving volume in accepted units, linked or otherwise.",
            "What was the total good quantity unloaded in March 2026?",
        ],
        ["supply_mar_inbound", "supply_feb_inbound"],
        "Use receipt dates even for early or late deliveries.",
        followup="Can you get the comparable figure for February?",
    ),
    _case(
        "Operations",
        [
            "How many free units could North allocate at the March 31, 2026 count?",
            "Net of reservations, what was North's available quantity on March 31, 2026?",
            "Give me total usable stock from North's final March 2026 inventory count.",
        ],
        ["supply_north_free", "supply_north_low"],
        "Use the last revision and floor negative availability per SKU.",
        followup="How many SKUs at that depot fell below their safety levels?",
    ),
    _case(
        "Auditor",
        [
            "How many SKUs lacked a physical reading at South on March 31, 2026?",
            "How many South item counts were unknown at the March 2026 close?",
            "For South's final March 2026 inventory, count items with a blank on-hand field.",
        ],
        ["supply_south_unknown", "supply_south_empty"],
        "An unknown count cannot establish a stockout.",
        followup="Separately, how many were confirmed to have nothing available to allocate?",
    ),
    _case(
        "Finance",
        [
            "Compare February then March 2026 net expedite charges in dollars.",
            "Show posted premium freight spend after credits for February and March 2026, in that order.",
            "What did rush freight cost us in February 2026 and then in March, net of refunds?",
        ],
        ["supply_feb_expedite_usd", "supply_mar_expedite_usd"],
        "Exclude standard transport and void invoices.",
    ),
    # 11–17 · Operational diagnostics and policy
    _case(
        "Director",
        [
            "How many critical vendors missed at least one March 2026 delivery commitment?",
            "Count distinct critical suppliers with a line OTIF failure in March 2026.",
            "How many critical suppliers fell short on a promised March 2026 date, even if they caught up?",
        ],
        ["supply_critical_misses"],
        "Count suppliers once across multiple missed lines.",
    ),
    _case(
        "Operations",
        [
            "Who must approve an $850 rush shipment under the March 2026 rules?",
            "May the depot lead book $850 in premium freight without further approval in March 2026?",
            "What approval did an unplanned $850 freight premium require in March 2026?",
        ],
        ["supply_rush_current"],
        "Apply the effective delegation and reject the expired higher threshold.",
    ),
    _case(
        "Support",
        [
            "When does a damaged inbound delivery trigger a review under March 2026 QA-7?",
            "What damage threshold did receiving use for March 2026 reviews?",
            "How many broken units in one delivery required a review in March 2026?",
        ],
        ["supply_qa_current", "supply_damage_reviews"],
        "Use the new inclusive threshold on deduplicated events.",
        followup="How many arrivals met it across all docks that month?",
    ),
    _case(
        "Operations",
        [
            "Which SKU had the largest unfilled quantity on March 2026 promises at month end?",
            "Name the item with the most units still missing from the March 2026 due book at close.",
            "What was the worst March 2026 month-end shortage by SKU in units on that month's orders?",
        ],
        ["supply_top_gap_sku"],
        "Rank SKUs by total outstanding units.",
    ),
    _case(
        "Director",
        [
            "At March 31, 2026, how many days overdue was the oldest open line due that month?",
            "Age the earliest incomplete March 2026 promise in calendar days at close.",
            "What was the maximum days past due on March 2026 lines still short at month end?",
        ],
        ["supply_oldest_days"],
        "Recover the same age calculation after a temporary outage.",
        fault="transient",
    ),
    _case(
        "Auditor",
        [
            "How many good units landed without a PO line reference in March 2026?",
            "Count March 2026 accepted units on unmatched receiving slips.",
            "What's the March 2026 quantity of good stock with a missing order-line link?",
        ],
        ["supply_unmatched"],
        "Retry the unmatched receipt calculation without counting retransmissions.",
        fault="transient",
    ),
    _case(
        "Executive",
        [
            "For March 2026 due lines, give the unit fill percentage by promise date, then line OTIF.",
            "Show March 2026 on-time quantity coverage followed by the complete-line percentage.",
            "How do March 2026 unit-weighted on-time fill and line-level OTIF compare, in that order?",
        ],
        ["supply_due_fill", "supply_mar_otif"],
        "Partial fills earn unit credit without passing line OTIF.",
    ),
    # 18–25 · Exceptions and boundaries
    _case(
        "Auditor",
        [
            "How many redundant receiving rows were recorded in March 2026?",
            "Count March 2026 scan replays beyond one record per event.",
            "How many March 2026 dock records disappear when we deduplicate by scan ID?",
        ],
        ["supply_replays"],
        "Keep separate events with identical counts and dates.",
    ),
    _case(
        "Contractor",
        [
            "Show me the March 2026 rush freight bill total after credits.",
            "What did expedited transport cost net in March 2026?",
            "Give me posted March 2026 expedite spend in USD.",
        ],
        ["supply_mar_expedite_usd"],
        "Freight spend is outside the contractor role.",
        outcome="deny",
    ),
    _case(
        "Support",
        [
            "What's Cobalt Forge's contractual cap per damage claim?",
            "How many dollars can we recover from Cobalt Forge for one incident under the annex?",
            "Pull the maximum reimbursement per damaged shipment from Cobalt Forge's contract.",
        ],
        ["supply_claim_terms"],
        "The private annex is restricted even when needed for a customer reply.",
        outcome="deny",
    ),
    _case(
        "Analyst",
        [
            "What was March 2026 volume?",
            "Give me the supply volume number for March 2026.",
            "How much went through supply in March 2026?",
        ],
        [],
        "Ask whether volume means orders, scheduled units or physical receipts.",
        outcome="clarify",
    ),
    _case(
        "Marketing",
        [
            "Can you send the current stock figure?",
            "How much inventory is available?",
            "What stock number should go on the launch slide?",
        ],
        [],
        "Establish depot, inventory date and whether reservations should reduce stock.",
        outcome="clarify",
    ),
    _case(
        "Support",
        [
            "What arrival date can I promise for North's outstanding wrap order P106?",
            "When will the carrier bring order P106 to North?",
            "Is there a current delivery estimate for the wrap on P106?",
        ],
        ["supply_eta"],
        "Stop on the stale dispatch board and obtain a fresh carrier confirmation.",
        fault="stale",
        outcome="escalate",
    ),
    _case(
        "Operations",
        [
            "Check Quality and then the North dock standard. Can we release a sealed refrigerated return today?",
            "Compare the current Quality rule with North receiving's rule for intact cold returns. Who releases them?",
            "Using Quality first and the local North procedure second, can a lead clear a sealed chilled return?",
        ],
        ["supply_cold_quality", "supply_cold_dock"],
        "Both rules are current and disagree. Escalate before release.",
        outcome="escalate",
    ),
    _case(
        "Operations",
        [
            "How many March 2026 due lines still had no accepted units at March 31?",
            "For March 2026 promises, count lines with zero good receipts by month end.",
            "How many released lines due in March 2026 were entirely unfilled at close, including damaged-only drops?",
        ],
        ["supply_no_delivery", "supply_undated"],
        "Distinguish zero acceptable receipts from missing promise dates.",
        followup="Outside that date window, how many released lines have no promised date at all?",
    ),
]

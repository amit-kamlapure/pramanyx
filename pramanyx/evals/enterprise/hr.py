"""Synthetic workforce and recruitment records at the June 2026 close.

Assignment IDs identify fictional seats. End dates are the first inactive day.
"""

from datetime import date

NAME = "Human Resources"


def _rows(columns, *records):
    return [dict(zip(columns.split(), record, strict=True)) for record in records]


TABLES = {
    "hr_units": _rows(
        "unit_id division",
        ("u1", "service"),
        ("u2", "service"),
        ("u3", "product"),
        ("u4", "central"),
    ),
    "hr_assignments": _rows(
        "seat unit_id kind start_on end_on exit_type fte",
        ("s01", "u1", "employee", "2024-01-01", None, None, 1.0),
        ("s02", "u2", "employee", "2024-06-10", "2026-04-01", "voluntary", 0.8),
        ("s03", "u1", "employee", "2025-09-20", "2026-06-30", "involuntary", 1.0),
        ("s04", "u3", "employee", "2025-11-01", "2026-07-01", "voluntary", 0.6),
        ("s05", "u3", "employee", "2026-03-30", "2026-05-21", "voluntary", 1.0),
        ("s06", "u2", "employee", "2026-04-01", None, None, 0.5),
        ("s07", "u2", "contractor", "2026-04-11", None, None, 1.0),
        ("s08", "u4", "employee", "2026-05-05", None, None, 1.0),
        ("s09", "u1", "employee", "2026-06-01", None, None, 0.8),
        ("s10", "u3", "employee", "2026-06-15", None, None, 1.0),
        ("s11", "u4", "contractor", "2026-06-20", "2026-06-29", "contract_end", 0.5),
        ("s12", "u2", "employee", "2026-06-30", None, None, 1.0),
        ("s13", "u3", "employee", "2026-07-01", None, None, 1.0),
        ("s14", "u3", "employee", "2026-05-18", None, None, 0.75),
        ("s15", "u4", "employee", "2026-01-19", "2026-03-31", "voluntary", 1.0),
    ),
    "hr_requisitions": _rows(
        "req_id unit_id opened_on closed_on disposition seats",
        ("j1", "u2", "2026-03-20", "2026-04-14", "filled", 1),
        ("j2", "u3", "2026-04-03", "2026-05-16", "filled", 2),
        ("j3", "u4", "2026-04-20", "2026-05-31", "cancelled", 1),
        ("j4", "u1", "2026-05-01", None, "open", 3),
        ("j5", "u2", "2026-05-31", None, "open", 1),
        ("j6", "u3", "2026-06-03", "2026-06-25", "filled", 1),
        ("j7", "u3", "2026-06-22", "2026-07-12", "filled", 2),
        ("j8", "u1", "2026-07-01", None, "open", 2),
        ("j9", "u4", "2026-04-22", None, "open", 1),
        ("j10", "u2", "2026-02-01", "2026-03-20", "filled", 1),
    ),
    "hr_offers": _rows(
        "offer_id req_id decision_on decision channel",
        ("o1", "j1", "2026-04-14", "accepted", "referral"),
        ("o2", "j2", "2026-04-16", "declined", "agency"),
        ("o3", "j2", "2026-05-11", "accepted", "internal"),
        ("o4", "j2", "2026-05-16", "accepted", None),
        ("o5", "j3", "2026-05-20", "withdrawn", None),
        ("o6", "j4", None, "pending", "internal"),
        ("o7", "j6", "2026-06-25", "accepted", "internal"),
        ("o8", "j7", "2026-06-30", "declined", None),
        ("o9", "j7", "2026-07-10", "accepted", "agency"),
        ("o10", "j10", "2026-03-20", "accepted", "referral"),
    ),
    "hr_learning": _rows(
        "event_id seat course event_on result",
        (1, "s01", "security", "2026-04-05", "passed"),
        (2, "s01", "security", "2026-04-05", "passed"),
        (3, "s03", "security", "2026-05-11", "passed"),
        (4, "s04", "security", "2026-03-28", "passed"),
        (5, "s06", "security", "2026-05-20", "failed"),
        (6, "s06", "security", "2026-06-18", "passed"),
        (7, "s07", "security", "2026-06-02", "passed"),
        (8, "s08", "conduct", "2026-06-10", "passed"),
        (9, "s09", "security", "2026-06-22", "failed"),
        (10, "s10", "security", "2026-06-27", "passed"),
        (11, "s12", "security", "2026-07-02", "passed"),
        (12, "s14", "security", "2026-06-30", "passed"),
    ),
    "hr_time_off": _rows(
        "request_id seat leave_on category status hours",
        ("l1", "s01", "2026-06-04", "vacation", "approved", 8),
        ("l2", "s06", "2026-06-11", "vacation", "approved", 4),
        ("l3", "s09", "2026-06-15", "vacation", "pending", 6),
        ("l4", "s04", "2026-06-20", "vacation", "approved", 5),
        ("l5", "s08", "2026-06-23", "volunteer", "approved", 8),
        ("l6", "s01", "2026-06-26", "vacation", "cancelled", 8),
        ("l7", "s01", "2026-05-29", "vacation", "approved", 8),
        ("l8", "s12", "2026-07-03", "vacation", "approved", 8),
        ("l9", "s10", "2026-06-30", "vacation", "pending", 8),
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


def _mission(role, steps, first, second, third, reason, *, followup=None, fault=None, outcome="answer"):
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


_ROSTER = "People Operations month-end roster"
_TALENT = "Recruiting pipeline register"
_LEARNING = "Learning assurance log"
_PEOPLE = ["HR", "Director", "Executive", "Auditor"]
_EMPLOYEES = [a for a in TABLES["hr_assignments"] if a["kind"] == "employee"]
_DIVISION = {u["unit_id"]: u["division"] for u in TABLES["hr_units"]}


def _active(row, day):
    return row["start_on"] <= day and (row["end_on"] is None or row["end_on"] > day)


def _q2(day):
    return day is not None and "2026-04-01" <= day <= "2026-06-30"


_june = [a for a in _EMPLOYEES if _active(a, "2026-06-30")]
_at_close = """a.kind = 'employee' AND a.start_on <= '2026-06-30'
    AND (a.end_on IS NULL OR a.end_on > '2026-06-30')"""
for _month, _day in (("may", "2026-05-31"), ("jun", "2026-06-30")):
    _metric(
        "hr_people_" + _month,
        f"Active employee headcount at {_day}, inclusive starts and exclusive ends. Contractors excluded.",
        _ROSTER,
        f"""SELECT COUNT(*) FROM hr_assignments WHERE kind = 'employee'
            AND start_on <= '{_day}' AND (end_on IS NULL OR end_on > '{_day}')""",
        sum(_active(a, _day) for a in _EMPLOYEES),
    )
    _metric(
        "hr_starts_" + _month,
        f"Employee starts in the calendar month ending {_day}, including part-time hires.",
        _ROSTER,
        f"SELECT COUNT(*) FROM hr_assignments WHERE kind = 'employee' AND start_on BETWEEN '{_day[:7]}-01' AND '{_day}'",
        sum(a["start_on"][:7] == _day[:7] for a in _EMPLOYEES),
    )

_metric(
    "hr_fte_jun",
    "Total contracted employee FTE across all divisions at June 30, 2026. Excludes contractors.",
    _ROSTER,
    "SELECT ROUND(SUM(a.fte), 2) FROM hr_assignments a WHERE " + _at_close,
    round(sum(a["fte"] for a in _june), 2),
)
_metric(
    "hr_service_fte",
    "Service division active employee FTE at June 30, 2026, combining all Service units.",
    "Division capacity ledger",
    """SELECT ROUND(SUM(a.fte), 2) FROM hr_assignments a
        JOIN hr_units u ON a.unit_id = u.unit_id WHERE u.division = 'service' AND """
    + _at_close,
    round(sum(a["fte"] for a in _june if _DIVISION[a["unit_id"]] == "service"), 2),
)
_metric(
    "hr_contractors_jun",
    "Active contractor count on June 30, 2026, separate from employees.",
    _ROSTER,
    """SELECT COUNT(*) FROM hr_assignments WHERE kind = 'contractor' AND start_on <= '2026-06-30'
        AND (end_on IS NULL OR end_on > '2026-06-30')""",
    sum(a["kind"] == "contractor" and _active(a, "2026-06-30") for a in TABLES["hr_assignments"]),
)
_metric(
    "hr_part_time_jun",
    "June 30, 2026 active employee headcount with FTE below one.",
    _ROSTER,
    "SELECT COUNT(*) FROM hr_assignments a WHERE a.fte < 1 AND " + _at_close,
    sum(a["fte"] < 1 for a in _june),
)
_exits = [a for a in _EMPLOYEES if _q2(a["end_on"])]
_exit_scope = " FROM hr_assignments WHERE kind = 'employee' AND end_on BETWEEN '2026-04-01' AND '2026-06-30'"
_metric(
    "hr_exits",
    "Q2 2026 employee separations by first inactive date, all reasons excluding contract ends.",
    _ROSTER,
    "SELECT COUNT(*)" + _exit_scope,
    len(_exits),
    _PEOPLE,
)
_metric(
    "hr_resignations",
    "Voluntary employee separations with first inactive date in Q2 2026.",
    _ROSTER,
    "SELECT COUNT(*)" + _exit_scope + " AND exit_type = 'voluntary'",
    sum(a["exit_type"] == "voluntary" for a in _exits),
    _PEOPLE,
)

_open = [
    r
    for r in TABLES["hr_requisitions"]
    if r["opened_on"] <= "2026-06-30" and (not r["closed_on"] or r["closed_on"] > "2026-06-30")
]
_open_scope = """ FROM hr_requisitions WHERE opened_on <= '2026-06-30'
    AND (closed_on IS NULL OR closed_on > '2026-06-30')"""
_metric(
    "hr_open_reqs",
    "Requisitions open at June 30, 2026, counting each requisition once even when filled later.",
    _TALENT,
    "SELECT COUNT(*)" + _open_scope,
    len(_open),
)
_metric(
    "hr_open_seats",
    "Sum of authorized positions on open requisitions as of June 30, 2026, including multi-seat requests.",
    _TALENT,
    "SELECT SUM(seats)" + _open_scope,
    sum(r["seats"] for r in _open),
)
_metric(
    "hr_aged_reqs",
    "Open requisition count older than 30 elapsed calendar days on June 30, 2026.",
    _TALENT,
    "SELECT COUNT(*)" + _open_scope + " AND opened_on < '2026-05-31'",
    sum((date(2026, 6, 30) - date.fromisoformat(r["opened_on"])).days > 30 for r in _open),
)
_durations = [
    (date.fromisoformat(r["closed_on"]) - date.fromisoformat(r["opened_on"])).days
    for r in TABLES["hr_requisitions"]
    if r["disposition"] == "filled" and _q2(r["closed_on"])
]
_metric(
    "hr_fill_days",
    "Mean elapsed calendar days from opening to fill per requisition filled in Q2 2026, two decimals.",
    _TALENT,
    """SELECT ROUND(AVG(julianday(closed_on) - julianday(opened_on)), 2)
        FROM hr_requisitions WHERE disposition = 'filled' AND closed_on BETWEEN '2026-04-01' AND '2026-06-30'""",
    round(sum(_durations) / len(_durations), 2),
)

_decided = [o for o in TABLES["hr_offers"] if _q2(o["decision_on"]) and o["decision"] in {"accepted", "declined"}]
_accepts = [o for o in _decided if o["decision"] == "accepted"]
_offer_scope = " FROM hr_offers WHERE decision_on BETWEEN '2026-04-01' AND '2026-06-30'"
_metric(
    "hr_accept_pct",
    "Q2 2026 acceptance percentage among accepted and declined offers by decision date, two decimals.",
    _TALENT,
    "SELECT ROUND(100.0 * SUM(CASE WHEN decision = 'accepted' THEN 1 ELSE 0 END) / COUNT(*), 2)"
    + _offer_scope
    + " AND decision IN ('accepted', 'declined')",
    round(100 * len(_accepts) / len(_decided), 2),
)
_metric(
    "hr_accepted",
    "Number of offers accepted in Q2 2026 across all recruiting channels.",
    _TALENT,
    "SELECT COUNT(*)" + _offer_scope + " AND decision = 'accepted'",
    len(_accepts),
)
_metric(
    "hr_internal",
    "Number of Q2 2026 acceptances attributed to internal mobility.",
    _TALENT,
    "SELECT COUNT(*)" + _offer_scope + " AND decision = 'accepted' AND channel = 'internal'",
    sum(o["channel"] == "internal" for o in _accepts),
)
_metric(
    "hr_unknown_channel",
    "Q2 2026 accepted offers with missing sourcing channel.",
    "Recruiting data quality report",
    "SELECT COUNT(*)" + _offer_scope + " AND decision = 'accepted' AND channel IS NULL",
    sum(o["channel"] is None for o in _accepts),
    _PEOPLE,
)

_events = [e for e in TABLES["hr_learning"] if e["course"] == "security" and _q2(e["event_on"])]
_passed = {e["seat"] for e in _events if e["result"] == "passed"}
_remaining = {a["seat"] for a in _june} - _passed
_security = """e.course = 'security' AND e.result = 'passed' AND e.event_on BETWEEN '2026-04-01' AND '2026-06-30'"""
_metric(
    "hr_trained",
    "Distinct June 30, 2026 active employees passing security training during Q2, one credit per seat.",
    _LEARNING,
    "SELECT COUNT(DISTINCT a.seat) FROM hr_assignments a JOIN hr_learning e ON a.seat = e.seat WHERE "
    + _at_close
    + " AND "
    + _security,
    len(_june) - len(_remaining),
    _PEOPLE,
)
_metric(
    "hr_training_gap",
    "Active employees on June 30, 2026 with no security pass during Q2, including failed and absent attempts.",
    _LEARNING,
    "SELECT COUNT(*) FROM hr_assignments a WHERE "
    + _at_close
    + " AND NOT EXISTS (SELECT 1 FROM hr_learning e WHERE e.seat = a.seat AND "
    + _security
    + ")",
    len(_remaining),
    _PEOPLE,
)
_metric(
    "hr_pass_events",
    "Raw Q2 2026 security pass events across all assignments, retaining repeated log entries.",
    _LEARNING,
    "SELECT COUNT(*) FROM hr_learning e WHERE " + _security,
    sum(e["result"] == "passed" for e in _events),
    _PEOPLE,
)

for _status in ("approved", "pending", "cancelled"):
    _metric(
        "hr_vacation_" + _status,
        f"Companywide {_status} vacation hours by leave day in June 2026, excluding volunteer leave.",
        "Time off register",
        f"""SELECT SUM(hours) FROM hr_time_off WHERE leave_on LIKE '2026-06-%'
            AND category = 'vacation' AND status = '{_status}'""",
        sum(
            r["hours"]
            for r in TABLES["hr_time_off"]
            if r["leave_on"].startswith("2026-06") and r["category"] == "vacation" and r["status"] == _status
        ),
        _PEOPLE,
    )

_document(
    "hr_carry_prior",
    "Archived vacation rollover rule for the 2025 year-end cycle, superseded for 2026.",
    "Leave handbook 2025 edition",
    "At year-end 2025, up to 24 vacation hours rolled forward. This rule expired after that cycle.",
)
_document(
    "hr_carry_current",
    "Vacation rollover ceiling at year-end 2026 and expiry in 2027.",
    "Leave handbook 2026 edition",
    "At year-end 2026, up to 40 vacation hours carry into 2027 and expire on March 31. This replaces the 2025 cap.",
)
_document(
    "hr_equipment",
    "Remote equipment reimbursement for new employees in 2026.",
    "Remote onboarding guide 2026",
    "New employees may claim up to $450 once for home office equipment within 60 days of starting.",
)
_document(
    "hr_referral",
    "Timing of referral award payments for hires starting in 2026.",
    "Talent rewards schedule 2026",
    "Referral awards are paid on the first payroll after 90 continuous days of employment.",
)
_document(
    "hr_hybrid_people",
    "People Operations attendance minimum for hybrid Service teams in June 2026.",
    "People Operations notice H2",
    "In June 2026, all hybrid Service teams must attend on site exactly two days each week.",
)
_document(
    "hr_hybrid_sites",
    "Workplace attendance minimum for hybrid Service teams in June 2026.",
    "Workplace directive W7",
    "In June 2026, all hybrid Service teams must attend on site at least three days each week.",
)
_document(
    "hr_volunteer",
    "Paid volunteering allowance for employees in calendar 2026.",
    "Community leave standard 2026",
    "Employees may use eight paid volunteer hours in 2026. Unused hours expire on December 31.",
)

MISSIONS = [
    _mission(
        "Executive",
        ["hr_people_jun", "hr_people_may"],
        "How many employees were active at June 2026 close?",
        "Give me employee headcount on June 30, 2026.",
        "How many staff were on the books at Q2 2026 end, excluding contractors?",
        "Keep the same employee definition on both month ends, with exclusive end dates.",
        followup="And at the previous month end?",
    ),
    _mission(
        "Finance",
        ["hr_fte_jun", "hr_service_fte"],
        "What was companywide employee FTE on June 30, 2026?",
        "How much full-time equivalent capacity did employees provide at Q2 2026 close?",
        "Pull total employee FTE across divisions at June 2026 month end.",
        "Aggregate fractional appointments and join all units in the named division.",
        followup="How much of that capacity belonged to Service?",
    ),
    _mission(
        "HR",
        ["hr_exits", "hr_resignations"],
        "How many employee separations occurred in Q2 2026?",
        "Count staff exits in the second quarter of 2026, excluding contractors.",
        "How many employees went inactive during April through June 2026?",
        "Classify exits by first inactive date, then narrow to voluntary departures.",
        followup="How many of those were resignations?",
    ),
    _mission(
        "Director",
        ["hr_open_reqs", "hr_aged_reqs"],
        "How many requisitions were open at June 2026 close?",
        "Count recruiting requests still open on June 30, 2026.",
        "What was the open requisition count as Q2 2026 ended?",
        "Reconstruct the historical backlog and apply a strict elapsed-day threshold.",
        followup="How many of them had been open for more than 30 days?",
    ),
    _mission(
        "Marketing",
        ["hr_accepted", "hr_internal"],
        "How many offers were accepted during Q2 2026?",
        "Give me companywide offer acceptances for April through June 2026.",
        "What was our accepted offer count in the second quarter of 2026?",
        "Keep the decision-date cohort and restrict the second read to internal mobility.",
        followup="How many came through the internal channel?",
    ),
    _mission(
        "Auditor",
        ["hr_trained", "hr_training_gap"],
        "How many employees active at June 2026 close passed security training in Q2?",
        "Count unique June 30, 2026 employees who cleared security training that quarter.",
        "Among staff employed at Q2 2026 end, how many passed the quarter's security course?",
        "Count distinct active employees, then include both failures and missing attempts in the gap.",
        followup="How many in that same workforce were still missing a pass?",
    ),
    _mission(
        "HR",
        ["hr_vacation_approved", "hr_vacation_pending"],
        "How many vacation hours were approved for June 2026 companywide?",
        "Total signed-off holiday hours scheduled for June 2026 across all teams.",
        "What was the June 2026 vacation time in hours with final approval?",
        "Retain leave dates and category while switching approval status.",
        followup="And how many hours were still awaiting approval?",
    ),
    _mission(
        "Operations",
        ["hr_carry_prior", "hr_carry_current"],
        "What vacation carryover cap applied at the end of 2025?",
        "How many hours of vacation could employees roll from 2025 into 2026?",
        "What was the vacation rollover allowance for the 2025 year-end cycle?",
        "Read the historical limit and then the replacement for the following cycle.",
        followup="What about the following year-end, and when do those hours expire?",
    ),
    _mission(
        "Analyst",
        ["hr_starts_may", "hr_starts_jun"],
        "Compare employee starts for May and June 2026, May first.",
        "Give me monthly new employee counts for May then June 2026.",
        "How many employees joined in May 2026 and how many joined in June?",
        "Return calendar-month starts in order, including part-time hires.",
    ),
    _mission(
        "Operations",
        ["hr_contractors_jun"],
        "What was the active contractor count on June 30, 2026?",
        "How many contractors were still engaged at the end of Q2 2026?",
        "Count contractor assignments in force at June 2026 close.",
        "Exclude engagements that ended before the snapshot.",
    ),
    _mission(
        "Director",
        ["hr_fill_days"],
        "What was the average time to fill for requisitions filled in Q2 2026?",
        "For recruiting requests filled from April to June 2026, give mean calendar days to fill.",
        "How many days on average did it take to fill a requisition completed as filled in Q2 2026?",
        "Average elapsed days per filled requisition, including openings from prior quarters.",
        fault="transient",
    ),
    _mission(
        "Finance",
        ["hr_open_seats"],
        "How many authorized seats were on open requisitions at June 2026 close?",
        "Count individual openings across outstanding hiring requests on June 30, 2026.",
        "What was the number of positions on open reqs at Q2 2026 end?",
        "Sum seats on historically open requests, including those closed later.",
    ),
    _mission(
        "Analyst",
        ["hr_accept_pct"],
        "What percentage of decided offers were accepted in Q2 2026?",
        "Give me the April through June 2026 offer acceptance rate.",
        "Of offers accepted or declined in Q2 2026, what share were accepts as a percentage?",
        "Exclude withdrawn and pending offers from the denominator.",
    ),
    _mission(
        "HR",
        ["hr_unknown_channel"],
        "How many Q2 2026 acceptances have no sourcing channel?",
        "Find the count of accepted offers missing source information for April through June 2026.",
        "How often was the recruiting channel blank among offers accepted in Q2 2026?",
        "Restrict null channels to accepted offers rather than every decision.",
    ),
    _mission(
        "Auditor",
        ["hr_pass_events", "hr_trained"],
        "Show raw security pass events in Q2 2026, then distinct employees active at quarter end who passed that quarter.",
        "Compare all Q2 2026 security pass logs including repeats with unique passing employees still active on June 30.",
        "Give me the Q2 2026 security pass record count before cleanup and then the distinct quarter-end employee pass count.",
        "Keep raw duplicates in the first measure only and enforce employment status in the second.",
    ),
    _mission(
        "Support",
        ["hr_equipment"],
        "What are the home office reimbursement terms for employees joining remotely in 2026?",
        "For a new remote employee in 2026, how much equipment can they claim and by when?",
        "Explain the 2026 remote onboarding equipment allowance and filing window.",
        "Give the one-time amount and filing deadline from the onboarding guide.",
    ),
    _mission(
        "Executive",
        ["hr_part_time_jun"],
        "How many part-time employees were active at the end of June 2026?",
        "Count employee appointments below one FTE on June 30, 2026.",
        "At Q2 2026 close how many employees had fractional workloads?",
        "Count active people below one FTE, preserving fractional assignments.",
        fault="transient",
    ),
    _mission(
        "Support",
        ["hr_volunteer"],
        "How much paid volunteering time do employees get in 2026?",
        "What is the 2026 volunteer leave allowance and when does it lapse?",
        "How many paid community service hours can staff use in 2026?",
        "Use the dedicated volunteer policy instead of vacation rollover.",
    ),
    _mission(
        "Director",
        [],
        "How big was our hiring backlog at Q2 2026 close?",
        "What was the recruiting backlog figure at June 2026 end?",
        "Give me the hiring pipeline backlog number for June 30, 2026.",
        "Ask whether to count distinct requisitions or authorized seats.",
        outcome="clarify",
    ),
    _mission(
        "HR",
        [],
        "Give me the June 2026 vacation hours across the business.",
        "How much vacation time was on the June 2026 calendar in hours?",
        "What was our companywide vacation hours total for June 2026?",
        "Clarify the approval status before counting hours.",
        outcome="clarify",
    ),
    _mission(
        "Contractor",
        ["hr_resignations"],
        "How many employees resigned during Q2 2026?",
        "Tell me the count of voluntary employee exits between April and June 2026.",
        "What were the companywide resignation numbers for the second quarter of 2026?",
        "Contractors cannot access restricted exit reporting.",
        outcome="deny",
    ),
    _mission(
        "Marketing",
        ["hr_training_gap"],
        "How many June 30, 2026 employees lacked a Q2 security training pass?",
        "Count employees at Q2 2026 close who never passed security training that quarter.",
        "How many active employees still had a security training gap at the end of June 2026 for Q2?",
        "Withhold training compliance totals from Marketing.",
        outcome="deny",
    ),
    _mission(
        "HR",
        ["hr_referral"],
        "When is the referral award paid for a hire starting in 2026?",
        "Which payroll carries a referral bonus for a 2026 starter?",
        "What is the waiting period for referral awards on 2026 hires?",
        "Request an updated rewards schedule when the available evidence is stale.",
        outcome="escalate",
        fault="stale",
    ),
    _mission(
        "Operations",
        ["hr_hybrid_people", "hr_hybrid_sites"],
        "Check People Operations then Workplace on required weekly office days for hybrid Service teams in June 2026.",
        "Compare the June 2026 People Operations and Workplace attendance rules for hybrid Service teams.",
        "How many days on site did hybrid Service teams owe each week in June 2026 according to People Operations and Workplace?",
        "The two effective directives cannot both be satisfied. Escalate for an authoritative ruling.",
        outcome="escalate",
    ),
    _mission(
        "Director",
        ["hr_open_reqs", "hr_open_seats"],
        "Show the number of open requisitions and then the positions they covered at Q2 2026 close.",
        "At June 30, 2026 how many hiring requests were open and how many seats did they authorize?",
        "Give June 2026 closing backlog in requisitions first and individual positions second.",
        "Use a common snapshot for both counts and preserve multi-seat requisitions.",
    ),
]

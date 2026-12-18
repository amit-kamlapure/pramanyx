"""Synthetic multilingual knowledge base, editorial controls and service outcomes."""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

NAME = "Knowledge Management"


def _rows(fields, *records):
    return [dict(zip(fields.split(), record, strict=True)) for record in records]


TABLES = {
    "kb_articles": _rows(
        "article topic audience steward",
        ("renew", "billing", "public", "payments"),
        ("credit", "billing", "public", None),
        ("unlock", "access", "public", "identity"),
        ("token", "access", "public", "identity"),
        ("export", "reports", "public", "analytics"),
        ("chart", "reports", "public", "analytics"),
        ("legacy", "billing", "public", "payments"),
        ("trial", "billing", "public", None),
        ("leave", "benefits", "staff", "people"),
        ("travel", "expenses", "staff", "finance"),
        ("incident", "security", "staff", "security"),
    ),
    # published_on is inclusive, withdrawn_on is the first unavailable day.
    # Translations identify the English revision on which they were based.
    "kb_revisions": _rows(
        "article locale revision workflow published_on withdrawn_on review_due based_on",
        ("renew", "en", 1, "approved", "2025-11-01", "2026-03-12", "2026-01-20", None),
        ("renew", "en", 2, "approved", "2026-03-12", None, "2026-05-10", None),
        ("renew", "en", 3, "draft", None, None, None, None),
        ("renew", "fr", 1, "approved", "2025-12-01", None, "2026-04-15", 1),
        ("credit", "en", 1, "approved", "2026-01-10", None, "2026-02-20", None),
        ("credit", "fr", 1, "approved", "2026-02-01", None, "2026-04-12", 1),
        ("unlock", "en", 1, "approved", "2026-02-28", None, "2026-03-31", None),
        ("unlock", "fr", 1, "approved", "2026-03-31", None, "2026-06-30", 1),
        ("token", "en", 1, "approved", "2026-03-01", None, None, None),
        ("token", "fr", 1, "draft", None, None, None, 1),
        ("export", "en", 1, "approved", "2026-03-05", None, "2026-03-25", None),
        ("export", "fr", 1, "approved", "2026-04-01", None, "2026-07-01", 1),
        ("chart", "en", 1, "approved", "2026-03-31", None, "2026-06-30", None),
        ("legacy", "en", 1, "approved", "2025-08-01", "2026-03-01", "2025-12-01", None),
        ("trial", "en", 1, "approved", "2026-04-01", None, "2026-07-01", None),
        ("leave", "en", 1, "approved", "2026-01-02", None, "2026-03-15", None),
        ("travel", "en", 1, "approved", "2025-12-28", None, "2026-05-01", None),
        ("incident", "en", 1, "approved", "2026-03-09", None, "2026-04-09", None),
    ),
    "kb_searches": _rows(
        "event_code visit searched_on portal bot hits opened",
        ("e01", "v01", "2026-02-01", "public", 0, 0, None),
        ("e02", "v02", "2026-02-28", "public", 0, 3, "unlock"),
        ("e03", "v03", "2026-03-01", "public", 0, 0, None),
        ("e03", "v03", "2026-03-01", "public", 0, 0, None),
        ("e04", "v03", "2026-03-01", "public", 0, 0, None),
        ("e05", "v04", "2026-03-03", "public", 0, 5, "legacy"),
        ("e06", "v05", "2026-03-10", "public", 0, 4, "renew"),
        ("e07", "v06", "2026-03-14", "public", 0, None, None),
        ("e08", "v07", "2026-03-17", "public", 0, 0, None),
        ("e09", "v08", "2026-03-18", "public", 0, 6, "credit"),
        ("e10", "v09", "2026-03-21", "public", 0, 4, None),
        ("e11", "v10", "2026-03-22", "public", 1, 0, None),
        ("e12", "v11", "2026-03-24", "staff", 0, 0, None),
        ("e13", "v12", "2026-03-27", "public", 0, 2, "unlock"),
        ("e14", "v12", "2026-03-28", "public", 0, 3, "chart"),
        ("e15", "v13", "2026-03-31", "public", 0, 0, None),
        ("e16", "v14", "2026-03-31", "public", 0, 7, "export"),
        ("e17", "v15", "2026-04-01", "public", 0, 0, None),
    ),
    "kb_cases": _rows(
        "case_code visit opened_on status",
        ("c1", "v03", "2026-03-01", "closed"),
        ("c2", "v03", "2026-03-02", "open"),
        ("c3", "v07", "2026-03-20", "closed"),
        ("c4", "v07", "2026-03-16", "closed"),
        ("c5", "v13", "2026-04-02", "open"),
        ("c6", "v11", "2026-03-24", "closed"),
        ("c7", "v05", "2026-03-10", "closed"),
    ),
    "kb_feedback": _rows(
        "receipt article locale revision rated_on helpful",
        ("f01", "renew", "en", 1, "2026-03-08", 0),
        ("f02", "renew", "en", 2, "2026-03-15", 1),
        ("f02", "renew", "en", 2, "2026-03-15", 1),
        ("f03", "credit", "en", 1, "2026-03-01", 0),
        ("f04", "credit", "fr", 1, "2026-03-04", 1),
        ("f05", "unlock", "en", 1, "2026-03-18", 1),
        ("f06", "token", "en", 1, "2026-03-19", None),
        ("f07", "leave", "en", 1, "2026-03-20", 0),
        ("f08", "export", "en", 1, "2026-03-26", 1),
        ("f09", "chart", "en", 1, "2026-03-31", 1),
        ("f10", "chart", "en", 1, "2026-04-01", 0),
        ("f11", "credit", "en", 1, "2026-02-28", 1),
        ("f12", "unlock", "en", 1, "2026-03-30", 0),
    ),
}

TOOLS = {}
_gold = {}
_editors = ["Operations", "Support", "Director", "Auditor"]
_internal = ["Director", "HR", "Auditor", "Executive"]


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


def _percent(part, total):
    return float((Decimal(part * 100) / total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


_index = {a["article"]: a for a in TABLES["kb_articles"]}


def _snapshot(day, locale="en", audience="public"):
    active = {}
    for r in TABLES["kb_revisions"]:
        if r["workflow"] != "approved" or r["locale"] != locale or not r["published_on"]:
            continue
        if r["published_on"] > day or (r["withdrawn_on"] and r["withdrawn_on"] <= day):
            continue
        if _index[r["article"]]["audience"] == audience:
            active[r["article"]] = r
    return active


def _catalog(day, locale="en", audience="public"):
    return f""" FROM kb_articles a JOIN kb_revisions r ON a.article=r.article
        WHERE a.audience='{audience}' AND r.locale='{locale}' AND r.workflow='approved'
        AND r.published_on<='{day}' AND (r.withdrawn_on IS NULL OR r.withdrawn_on>'{day}')"""


_close = "2026-03-31"
_public = _snapshot(_close)
_staff = _snapshot(_close, audience="staff")
_french = _snapshot(_close, locale="fr")
_late = {k: r["review_due"] for k, r in _public.items() if r["review_due"] and r["review_due"] < _close}
_inventory = "Editorial publication register"
_reviews = "Content governance review calendar"
_pub_sql = _catalog(_close)
_staff_sql = _catalog(_close, audience="staff")
_late_sql = _pub_sql + " AND r.review_due < '2026-03-31'"
_count = "SELECT COUNT(DISTINCT a.article)"
_metric(
    "public_march",
    "Public English articles in force on March 31, 2026, approved editions only.",
    _count + _pub_sql,
    len(_public),
    _inventory,
)
_metric(
    "public_february",
    "Public English articles in force on February 28, 2026, approved editions only.",
    _count + _catalog("2026-02-28"),
    len(_snapshot("2026-02-28")),
    _inventory,
)
_metric(
    "staff_march",
    "Restricted staff-only English catalog size on March 31, 2026, live approvals only.",
    _count + _staff_sql,
    len(_staff),
    "Intranet register",
    _internal,
)
_metric(
    "staff_overdue",
    "Restricted live staff English articles with review dates before March 31, 2026.",
    _count + _staff_sql + " AND r.review_due<'2026-03-31'",
    sum(bool(r["review_due"]) and r["review_due"] < _close for r in _staff.values()),
    "Intranet review controls",
    _internal,
)
_metric(
    "public_overdue",
    "Live public English articles strictly overdue for review at March 31, 2026, missing dates excluded.",
    _count + _late_sql,
    len(_late),
    _reviews,
)
_metric(
    "public_unscheduled",
    "Live public English articles with no review deadline at March 31, 2026.",
    _count + _pub_sql + " AND r.review_due IS NULL",
    sum(r["review_due"] is None for r in _public.values()),
    _reviews,
)
_metric(
    "due_today",
    "Live public English articles due for review exactly on March 31, 2026.",
    _count + _pub_sql + " AND r.review_due='2026-03-31'",
    sum(r["review_due"] == _close for r in _public.values()),
    _reviews,
)
_metric(
    "longest_delay",
    "Maximum calendar days past review due date among live public English editions on March 31, 2026.",
    "SELECT CAST(julianday('2026-03-31')-julianday(MIN(r.review_due)) AS INTEGER)" + _late_sql,
    (date.fromisoformat(_close) - date.fromisoformat(min(_late.values()))).days,
    _reviews,
    _editors,
)
_metric(
    "unassigned",
    "Number of public English articles live on March 31, 2026 without a steward team.",
    _count + _pub_sql + " AND a.steward IS NULL",
    sum(_index[k]["steward"] is None for k in _public),
    _inventory,
    _editors,
)
_metric(
    "billing_inventory",
    "Public English billing articles live on March 31, 2026.",
    _count + _pub_sql + " AND a.topic='billing'",
    sum(_index[k]["topic"] == "billing" for k in _public),
    _inventory,
)

_translation = """SELECT 1 FROM kb_revisions f WHERE f.article=a.article AND f.locale='fr'
    AND f.workflow='approved' AND f.published_on<='2026-03-31'
    AND (f.withdrawn_on IS NULL OR f.withdrawn_on>'2026-03-31')"""
_localization = "Localization release ledger"
_metric(
    "french_gap",
    "March 31, 2026 public English inventory lacking a live French edition, drafts excluded.",
    _count + _pub_sql + " AND NOT EXISTS (" + _translation + ")",
    len(_public.keys() - _french.keys()),
    _localization,
)
_metric(
    "french_behind",
    "March 31, 2026 public articles with live French copy based on an older English revision.",
    _count + _pub_sql + " AND EXISTS (" + _translation + " AND f.based_on<r.revision)",
    sum(_french[k]["based_on"] < _public[k]["revision"] for k in _public.keys() & _french.keys()),
    _localization,
)
_metric(
    "french_coverage",
    "Percent of live public English articles with any published French counterpart on March 31, 2026.",
    "SELECT ROUND(100.0*SUM(CASE WHEN EXISTS ("
    + _translation
    + ") THEN 1 ELSE 0 END)/COUNT(*),2)"
    + _pub_sql,
    _percent(len(_public.keys() & _french.keys()), len(_public)),
    _localization,
)
_metric(
    "english_publications",
    "Public English revision releases during March 2026, including updates to existing articles.",
    """SELECT COUNT(*) FROM kb_revisions r JOIN kb_articles a ON a.article=r.article
        WHERE a.audience='public' AND r.locale='en' AND r.workflow='approved'
        AND r.published_on BETWEEN '2026-03-01' AND '2026-03-31'""",
    sum(
        r["locale"] == "en"
        and r["workflow"] == "approved"
        and _index[r["article"]]["audience"] == "public"
        and (r["published_on"] or "").startswith("2026-03")
        for r in TABLES["kb_revisions"]
    ),
    _inventory,
)
_metric(
    "english_drafts",
    "Public English draft revision count in the March 31, 2026 editorial snapshot.",
    """SELECT COUNT(*) FROM kb_revisions r JOIN kb_articles a ON r.article=a.article
        WHERE a.audience='public' AND r.locale='en' AND r.workflow='draft'""",
    sum(
        r["workflow"] == "draft" and r["locale"] == "en" and _index[r["article"]]["audience"] == "public"
        for r in TABLES["kb_revisions"]
    ),
    _inventory,
)

# Session counts use sets. A single unsuccessful search can generate several cases.
_searches = [r for r in TABLES["kb_searches"] if r["portal"] == "public" and r["bot"] == 0]
_raw = [r for r in _searches if r["searched_on"].startswith("2026-03")]
_events = {r["event_code"]: r for r in _raw}
_zero = [r for r in _events.values() if r["hits"] == 0]
_zero_visits = {r["visit"] for r in _zero}
_contacted = {
    r["visit"]
    for r in _zero
    for c in TABLES["kb_cases"]
    if c["visit"] == r["visit"]
    and 0 <= (date.fromisoformat(c["opened_on"]) - date.fromisoformat(r["searched_on"])).days <= 2
}
_search_sql = """ FROM kb_searches s WHERE s.portal='public' AND s.bot=0
    AND s.searched_on >= '2026-03-01' AND s.searched_on < '2026-04-01'"""
_events_sql = "SELECT COUNT(DISTINCT s.event_code)"
_discovery = "Help center search telemetry"
_metric(
    "search_volume",
    "Distinct human public search events in March 2026, including events with missing hit counts.",
    _events_sql + _search_sql,
    len(_events),
    _discovery,
)
_metric(
    "search_visitors",
    "Distinct public portal sessions with a human search in March 2026, regardless of results.",
    "SELECT COUNT(DISTINCT s.visit)" + _search_sql,
    len({r["visit"] for r in _events.values()}),
    _discovery,
)
_metric(
    "unknown_hits",
    "Distinct public human search events in March 2026 with missing result telemetry.",
    _events_sql + _search_sql + " AND s.hits IS NULL",
    sum(r["hits"] is None for r in _events.values()),
    _discovery,
)
_metric(
    "no_hits_march",
    "Distinct March 2026 public human search events returning exactly zero results.",
    _events_sql + _search_sql + " AND s.hits=0",
    len(_zero),
    _discovery,
)
_metric(
    "no_hits_february",
    "Distinct February 2026 public human search events returning exactly zero results.",
    """SELECT COUNT(DISTINCT event_code) FROM kb_searches WHERE portal='public' AND bot=0 AND hits=0
        AND searched_on BETWEEN '2026-02-01' AND '2026-02-28'""",
    len({r["event_code"] for r in _searches if r["searched_on"].startswith("2026-02") and r["hits"] == 0}),
    _discovery,
)
_metric(
    "no_hit_rate",
    "March 2026 public human zero-result rate as a percent of unique searches with known hit counts.",
    """SELECT ROUND(100.0*COUNT(DISTINCT CASE WHEN s.hits=0 THEN s.event_code END)
        /NULLIF(COUNT(DISTINCT s.event_code),0),2)"""
    + _search_sql
    + " AND s.hits IS NOT NULL",
    _percent(len(_zero), sum(r["hits"] is not None for r in _events.values())),
    _discovery,
)
_metric(
    "failed_visits",
    "Unique human public sessions with a zero-result search in March 2026.",
    "SELECT COUNT(DISTINCT s.visit)" + _search_sql + " AND s.hits=0",
    len(_zero_visits),
    _discovery,
)
_metric(
    "case_visits",
    "March 2026 human public zero-hit sessions opening any case on search day or the next two calendar days, including April.",
    "SELECT COUNT(DISTINCT s.visit)"
    + _search_sql
    + """ AND s.hits=0 AND EXISTS
        (SELECT 1 FROM kb_cases c WHERE c.visit=s.visit AND c.opened_on BETWEEN s.searched_on AND date(s.searched_on,'+2 days'))""",
    len(_contacted),
    "Service desk follow-through",
)
_metric(
    "repeat_events",
    "March 2026 public human search ingestion duplicates, rows beyond one per event identifier.",
    "SELECT COUNT(*)-COUNT(DISTINCT s.event_code)" + _search_sql,
    len(_raw) - len(_events),
    _discovery,
)
_metric(
    "no_open",
    "March 2026 distinct public human searches with positive results but no article opened.",
    _events_sql + _search_sql + " AND s.hits>0 AND s.opened IS NULL",
    sum((r["hits"] or 0) > 0 and r["opened"] is None for r in _events.values()),
    _discovery,
)
_metric(
    "bad_destinations",
    "March 2026 distinct public human searches opening an article without a live English edition on search day.",
    _events_sql
    + _search_sql
    + """ AND s.opened IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM kb_revisions r JOIN kb_articles a ON a.article=r.article
        WHERE r.article=s.opened AND r.workflow='approved' AND a.audience='public' AND r.locale='en'
        AND r.published_on<=s.searched_on AND (r.withdrawn_on IS NULL OR r.withdrawn_on>s.searched_on))""",
    sum(r["opened"] is not None and r["opened"] not in _snapshot(r["searched_on"]) for r in _events.values()),
    "Help center link audit",
    _editors,
)

_ratings = {
    r["receipt"]: r
    for r in TABLES["kb_feedback"]
    if r["rated_on"].startswith("2026-03")
    and r["locale"] == "en"
    and r["article"] in _public
    and r["revision"] == _public[r["article"]]["revision"]
}
_votes = [r["helpful"] for r in _ratings.values() if r["helpful"] is not None]
_rating_sql = """ FROM kb_feedback f JOIN kb_revisions r ON r.article=f.article
    AND r.locale=f.locale AND r.revision=f.revision JOIN kb_articles a ON a.article=r.article
    WHERE a.audience='public' AND r.locale='en' AND r.workflow='approved' AND r.published_on<='2026-03-31'
    AND (r.withdrawn_on IS NULL OR r.withdrawn_on>'2026-03-31') AND f.rated_on BETWEEN '2026-03-01' AND '2026-03-31'"""
_survey = "Reader feedback ledger"
_metric(
    "vote_volume",
    "Distinct scored March 2026 receipts for public English revisions live at March close.",
    "SELECT COUNT(DISTINCT f.receipt)" + _rating_sql + " AND f.helpful IS NOT NULL",
    len(_votes),
    _survey,
)
_metric(
    "helpful_rate",
    "Percent positive among distinct scored March 2026 votes for public English revisions live at March close.",
    """SELECT ROUND(100.0*COUNT(DISTINCT CASE WHEN f.helpful=1 THEN f.receipt END)
        /NULLIF(COUNT(DISTINCT f.receipt),0),2)"""
    + _rating_sql
    + " AND f.helpful IS NOT NULL",
    _percent(sum(_votes), len(_votes)),
    _survey,
)
_metric(
    "blank_feedback",
    "Distinct March 2026 feedback receipts missing a vote for public English editions live at March close.",
    "SELECT COUNT(DISTINCT f.receipt)" + _rating_sql + " AND f.helpful IS NULL",
    len(_ratings) - len(_votes),
    _survey,
)

_policy(
    "review_standard",
    "Current review cadence for public help articles effective January 2026.",
    "Review each public help article every 90 days and immediately after a material product change.",
    "Editorial standard v5",
)
_policy(
    "review_retired",
    "Superseded review cadence for public help articles through December 2025.",
    "Until December 2025 the scheduled review interval for public help articles was 180 days.",
    "Editorial standard v4 archive",
)
_policy(
    "translation_gate",
    "March 2026 French publication prerequisites for public help content.",
    "Record the source revision and obtain an independent language review before releasing the French edition.",
    "Localization procedure v3",
)
_policy(
    "translation_proposal",
    "Unapproved draft of the proposed April 2026 French publication process.",
    "Proposal only. Machine translations could go live before the independent review.",
    "Localization working draft",
)
_policy(
    "hr_recovery",
    "Restricted 2026 staff benefits article rollback instructions.",
    "Restore the last signed benefits revision and open a restricted editorial incident.",
    "People operations recovery manual",
    ["HR", "Director", "Auditor"],
)
_policy(
    "archive_records",
    "Current Records directive on keeping withdrawn public guides in March 2026.",
    "Destroy withdrawn public guides exactly one year after withdrawal.",
    "Records directive R8",
)
_policy(
    "archive_editorial",
    "Current Editorial directive on keeping withdrawn public guides in March 2026.",
    "Retain withdrawn public guides for at least three years after withdrawal.",
    "Editorial directive E3",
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
    # 01–08. Each second turn relies on the first turn's scope.
    _case(
        "Executive",
        [
            "How many English help articles could customers read on March 31, 2026?",
            "Give me the March 2026 closing count of live public English guides.",
            "At the end of March 2026, what was the size of our published English customer library?",
        ],
        "public_march public_february",
        "Use the edition active at each month end and count each guide once.",
        followup="What was the corresponding count at the previous month end?",
    ),
    _case(
        "Operations",
        [
            "How many live public English guides were already overdue for review on March 31, 2026?",
            "Count English customer articles past their review deadline at the March 2026 close.",
            "On March 31, 2026, how many published English help pages for customers had missed review dates?",
        ],
        "public_overdue public_unscheduled",
        "Separate strictly overdue dates from missing ones in the same catalog.",
        followup="In that same library, how many had no deadline at all?",
    ),
    _case(
        "Director",
        [
            "At March 2026 close, what percentage of public English guides had a French edition online?",
            "How much of our live English help center was published in French by March 31, 2026, as a percentage?",
            "Give me the French coverage rate for public English articles on March 31, 2026.",
        ],
        "french_coverage french_behind",
        "Published older translations count toward coverage but can lag the source.",
        followup="How many of those translations were based on an older source revision?",
    ),
    _case(
        "Analyst",
        [
            "How many real public searches ran in March 2026 after removing duplicate events?",
            "Give me March 2026 public search volume excluding bots, one count per query event.",
            "How many distinct search events came from human visitors to the help center in March 2026?",
        ],
        "search_volume no_hit_rate",
        "Count all events first and use only known hit counts for the rate.",
        followup="What percentage returned nothing among those with a recorded result count?",
    ),
    _case(
        "Support",
        [
            "How many public help sessions had at least one zero-result search in March 2026?",
            "Count distinct human visits with an empty search result on the public portal in March 2026.",
            "In March 2026, how many customer sessions encountered a search with no hits?",
        ],
        "failed_visits case_visits",
        "Count visits once and include cases through day two even across month end.",
        followup="How many of those sessions opened a case that day or within the next two calendar days?",
    ),
    _case(
        "Marketing",
        [
            "How many scored March 2026 votes were for public English editions still live at month end?",
            "Count unique nonblank ratings in March 2026 for English customer article revisions active at the close.",
            "What was the valid feedback volume in March 2026 on the public English versions live March 31?",
        ],
        "vote_volume helpful_rate",
        "Bind votes to an exact edition and collapse replayed receipts.",
        followup="What percentage of those votes were helpful?",
    ),
    _case(
        "HR",
        [
            "How many staff-only English articles were available on March 31, 2026?",
            "What was the size of our live English intranet collection at March 2026 close?",
            "Count approved English employee guides online at the end of March 2026.",
        ],
        "staff_march staff_overdue",
        "Retain the staff audience when moving from inventory to overdue reviews.",
        followup="How many of them were past their review deadline then?",
    ),
    _case(
        "Auditor",
        [
            "What review interval applied to public help articles in March 2026?",
            "How often did the editorial standard require customer guides to be reviewed in March 2026?",
            "Find the public help center review cadence in force at the March 2026 close.",
        ],
        "review_standard review_retired",
        "Use the active standard first and the explicitly retired edition for history.",
        followup="What interval did its predecessor require in December 2025?",
    ),
    # 09–19. Compare periods, inspect data quality and interpret publication rules.
    _case(
        "Analyst",
        [
            "Compare February and March 2026 zero-hit search event counts for human users of the public portal.",
            "List the number of distinct public searches returning nothing in February 2026, then March. Exclude bots.",
            "How many customer search queries got no results in February and then March 2026, counting each event once?",
        ],
        "no_hits_february no_hits_march",
        "Report distinct zero-hit events in calendar order.",
    ),
    _case(
        "Support",
        [
            "How many March 2026 public searches opened an article without a live English version on the search date?",
            "Count human search events in March 2026 that sent customers to an unavailable English page at the time.",
            "For March 2026, how often did public searchers open an English guide before publication or after withdrawal?",
        ],
        "bad_destinations",
        "Use availability on each event date, including pages published later in March.",
        fault="transient",
    ),
    _case(
        "Finance",
        [
            "How many public English billing guides were live on March 31, 2026?",
            "Count English customer articles about billing at the March 2026 close.",
            "What was the published billing inventory in the English help center at the end of March 2026?",
        ],
        "billing_inventory",
        "Apply topic, audience, locale and the publication interval together.",
    ),
    _case(
        "Operations",
        [
            "How many public English guides had no steward team on March 31, 2026?",
            "Find the number of unassigned live English customer pages at the March 2026 close.",
            "At the end of March 2026, how many published English help articles lacked an owner team?",
        ],
        "unassigned",
        "Exclude future publications even when they also lack owners.",
    ),
    _case(
        "Analyst",
        [
            "How many extra rows came from replayed human public search events in March 2026?",
            "Count duplicate imports beyond the first copy of each customer search event for March 2026.",
            "How much did repeat ingestion inflate March 2026 nonbot public query volume in rows?",
        ],
        "repeat_events",
        "Deduplicate event identifiers without collapsing repeated searches in a session.",
    ),
    _case(
        "Director",
        [
            "On March 31, 2026, how many days late was the oldest outstanding review of a live public English article?",
            "What was the longest overdue interval in calendar days for English customer guides at March 2026 close?",
            "Give me the maximum days past review deadline among English help pages still public on March 31, 2026.",
        ],
        "longest_delay",
        "Calculate calendar days from the earliest eligible due date.",
    ),
    _case(
        "Support",
        [
            "How many March 2026 feedback receipts lacked a score on public English editions current at month end?",
            "Count blank votes submitted in March 2026 for the English customer article revisions live March 31.",
            "Among March 2026 responses on public English versions active at the close, how many had no vote?",
        ],
        "blank_feedback",
        "Keep missing votes separate from negative ratings.",
    ),
    _case(
        "Contractor",
        [
            "What has to happen before publishing a French help page in March 2026?",
            "Which checks apply to a public French translation going live in March 2026?",
            "Find the release prerequisites for French customer guides under the March 2026 process.",
        ],
        "translation_gate",
        "Use approved guidance. The April proposal has no authority.",
    ),
    _case(
        "Operations",
        [
            "How many English customer articles were due for review exactly on March 31, 2026?",
            "Count live public English pages whose scheduled review fell on the last day of March 2026.",
            "What was the March 31, 2026 review workload for that day alone in the English public catalog?",
        ],
        "due_today",
        "Match the deadline exactly and exclude earlier overdue work.",
    ),
    _case(
        "Marketing",
        [
            "How many public English articles had no live French counterpart at the end of March 2026?",
            "Count gaps in French availability across published English help articles on March 31, 2026.",
            "At March 2026 close, how many English customer guides still lacked a published French version?",
        ],
        "french_gap",
        "Retry the missing-translation count and ignore drafts and future releases.",
        fault="transient",
    ),
    _case(
        "Analyst",
        [
            "How many human public searches found results but had no article open in March 2026?",
            "Count customer search events from March 2026 with hits and no click into a guide.",
            "In March 2026, how many public portal queries returned at least one hit yet led to no opened page?",
        ],
        "no_open",
        "A blank destination alone does not establish a positive result count.",
    ),
    # 20–25. Missing scope, access controls and unreliable evidence.
    _case(
        "Executive",
        [
            "How did help center search perform in March 2026?",
            "Give me our March 2026 public search KPI.",
            "What number summarizes customer search performance for March 2026?",
        ],
        "",
        "Ask which measure is intended, such as volume, zero-hit rate or abandonment.",
        outcome="clarify",
    ),
    _case(
        "Director",
        [
            "How big was the English library at the end of March 2026?",
            "How many English articles did we have live on March 31, 2026?",
            "Give me the March 2026 closing inventory of English knowledge articles.",
        ],
        "",
        "Ask whether the requested catalog is customer-facing or internal.",
        outcome="clarify",
    ),
    _case(
        "Contractor",
        [
            "How many staff-only English pages were online at March 2026 close?",
            "Count the live intranet guides in English on March 31, 2026.",
            "Give me the size of the English employee library at the end of March 2026.",
        ],
        "staff_march",
        "The staff register is restricted even for counts.",
        outcome="deny",
    ),
    _case(
        "Operations",
        [
            "What is the public English draft count for the March 31, 2026 release review?",
            "How many English customer revisions were in draft at the March 2026 snapshot?",
            "Pull the March 31, 2026 draft inventory for public English guides.",
        ],
        "english_drafts",
        "Stop on an outdated editorial snapshot and request a fresh one.",
        outcome="escalate",
        fault="stale",
    ),
    _case(
        "Auditor",
        [
            "Check Records then Editorial for how long to retain withdrawn public guides in March 2026.",
            "Reconcile the March 2026 Records and Editorial directives on retired public article retention.",
            "According to Records first and Editorial second, when can we destroy withdrawn public guides in March 2026?",
        ],
        "archive_records archive_editorial",
        "The two current directives impose incompatible deadlines. Escalate.",
        outcome="escalate",
    ),
    _case(
        "Support",
        [
            "Show me the 2026 rollback procedure for staff benefits articles.",
            "How do I restore an employee benefits guide under the 2026 People operations manual?",
            "Find the restricted 2026 recovery instructions for an intranet benefits page.",
        ],
        "hr_recovery",
        "Customer support has no access to internal benefits recovery procedures.",
        outcome="deny",
    ),
]

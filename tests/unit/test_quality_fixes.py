"""Regression tests for the post-assessment quality fixes (2026-06-08):
A) headline grounding, B) missing-column repair diagnosis, C) unsafe-metric guard.
Each locks a concrete bug found by reading real outputs."""
from pramanyx.routers.investigations import (
    _ground_headline, _apply_currency, _is_time_series, _narrator_sample, _narrator_rows_label,
)
from pramanyx.agent.investigate import (
    _missing_column_hint, _unsafe_metric_sql, _safe_metric_fallback,
    _build_grounded_schema, _filter_schema,
)


# ── A3. Currency in chat prose (eval 2026-06-21) ──────────────────────────────
# An EUR org rendered '$' in Insight/Deep ledes; tables/charts already honoured the
# org currency. _apply_currency rewrites '$<number>' → the business symbol in prose.
def test_currency_rewrites_dollar_before_number():
    assert _apply_currency("Revenue is $104.8M across $5.00 orders", "€") == \
        "Revenue is €104.8M across €5.00 orders"


def test_currency_usd_is_a_noop():
    assert _apply_currency("Revenue is $104.8M", "$") == "Revenue is $104.8M"


def test_currency_leaves_bare_dollar_alone():
    # '$' not followed by a number must not be rewritten.
    assert _apply_currency("Costs are in $ terms", "€") == "Costs are in $ terms"


def test_currency_empty_text_safe():
    assert _apply_currency("", "€") == ""


# ── A4. Insight time-series recent-window (eval 2026-06-21, Q15) ───────────────
# Q15 (inventory turnover by month, 2022→2025) narrated "January through August 2022"
# and never reached 2025 — the narrator got rows[:20] (oldest). _narrator_sample now
# recent-weights a long time series so the narrative leads with current state.
_TS_ROWS = [[f"{y}-{m:02d}", round(0.2 + 0.01 * i, 2)]
            for i, (y, m) in enumerate((y, m) for y in (2022, 2023, 2024, 2025) for m in range(1, 13))][:42]


def test_time_series_detected_by_column_name():
    assert _is_time_series(["month", "turnover"], _TS_ROWS) is True
    assert _is_time_series(["customer_country", "rev"], [["DE", 1], ["FR", 2], ["IT", 3]]) is False


def test_time_series_detected_by_value_shape():
    rows = [["2023-Q1", 1], ["2023-Q2", 2], ["2023-Q3", 3]]
    assert _is_time_series(["period", "x"], rows) is True


def test_narrator_sample_recent_weights_long_series():
    sample, is_ts = _narrator_sample(["month", "turnover"], _TS_ROWS, n=20)
    assert is_ts and len(sample) == 20
    assert sample[0] == _TS_ROWS[0]                       # series start kept for net-change framing
    assert any(str(r[0]).startswith("2025") for r in sample)  # most-recent periods present
    assert sample[-1] == _TS_ROWS[-1]


def test_narrator_sample_breakdown_keeps_head():
    rows = [["credit_card", 70.8], ["debit", 70.1], ["voucher", 69.9]]
    sample, is_ts = _narrator_sample(["payment_type", "aov"], rows)
    assert not is_ts and sample == rows


def test_narrator_sample_short_series_unchanged():
    rows = [["2025-01", 1], ["2025-02", 2], ["2025-03", 3]]
    sample, _ = _narrator_sample(["month", "x"], rows, n=20)
    assert sample == rows  # ≤ n rows → all kept

def test_the_narrator_is_told_a_whole_result_is_whole():
    # An attached sheet, 2026-11-17: all ten cities were shown, labelled "sample of 10 rows", and the summary said
    # "the sample covers only 10 of the plotted cities".
    ten = [[f"city{i}", i] for i in range(10)]
    sample, is_ts = _narrator_sample(["city", "orders"], ten)
    label = _narrator_rows_label(sample, 10, is_ts)
    assert label == "Results (all 10 rows: the whole result, not a sample):" and "sample of" not in label
    sixty = [[f"city{i}", i] for i in range(60)]
    sample, is_ts = _narrator_sample(["city", "orders"], sixty)
    assert sample == sixty and _narrator_rows_label(sample, 60, is_ts) == "Results (all 60 rows: the whole result, not a sample):"
    many = [[f"city{i}", i] for i in range(100)]
    sample, is_ts = _narrator_sample(["city", "orders"], many)
    assert _narrator_rows_label(sample, 100, is_ts).startswith("Results (the first 15 and the last 5 of 100 rows")


def test_the_narrator_reads_a_ranked_breakdown_to_its_last_row():
    """theLook, 2026-11-30: 26 categories cut to their first 20 were narrated as "Socks closed the list at $4,751.78";
    the list closed on Clothing Sets at $1,037.92. A short result is read whole; a long one keeps its last rows."""
    cats = [[f"cat{i}", 50000 - i * 1900] for i in range(26)]
    sample, _ = _narrator_sample(["category", "revenue_usd"], cats)
    assert sample[-1] == cats[-1] and len(sample) == 26
    many = [[f"cat{i}", 100000 - i] for i in range(200)]
    sample, _ = _narrator_sample(["category", "revenue_usd"], many)
    assert sample[:15] == many[:15] and sample[-5:] == many[-5:] and len(sample) == 20
    sample, is_ts = _narrator_sample(["month", "turnover"], _TS_ROWS, n=20)
    assert _narrator_rows_label(sample, len(_TS_ROWS), is_ts).startswith(
        f"Results (TIME SERIES — series start then the 19 most recent of {len(_TS_ROWS)} periods")


_SCHEMA = """TABLE: analytics.invoices  (1000 rows)
  invoice_id  BIGINT
  order_id  BIGINT
  revenue_net  DOUBLE

TABLE: analytics.orders  (1000 rows)
  order_id  BIGINT
  order_ts  TIMESTAMP
  customer_id  BIGINT

TABLE: analytics.unrelated  (10 rows)
  foo  BIGINT
  bar  VARCHAR"""


# ── A. Headline grounding ─────────────────────────────────────────────────────
def test_headline_grounds_wrong_leader_and_number():
    rows = [["EUROPE", 45793265459.71], ["ASIA", 45613415042.56],
            ["AMERICA", 45306943255.21], ["MIDDLE EAST", 44885458787.76]]
    out = _ground_headline("Total revenue by region, with AMERICA leading at $1.62B",
                           ["region", "total_revenue"], rows)
    assert out != "Total revenue by region, with AMERICA leading at $1.62B"
    assert "EUROPE" in out and "45" in out and "AMERICA" not in out


def test_headline_grounds_wrong_scalar():
    out = _ground_headline("Average order value for completed orders is $184,112.61",
                           ["average_order_value"], [["150398.22"]])
    assert "150,398" in out and "184,112" not in out


def test_headline_unchanged_when_consistent():
    # correct leader + number present → untouched
    rows = [["PROD-1", 49749.45], ["PROD-2", 47080.06]]
    hl = "PROD-1 leads the top 10 with $49,749.45"
    assert _ground_headline(hl, ["product_id", "revenue"], rows) == hl


def test_headline_accepts_legitimate_total():
    # a headline citing the column SUM (≈$226.6B) must NOT be flagged
    rows = [["EUROPE", 45793265459.71], ["ASIA", 45613415042.56],
            ["AMERICA", 45306943255.21], ["AFRICA", 45000000000.0],
            ["MIDDLE EAST", 44885458787.76]]
    hl = "Total revenue across all regions is $226.6B"
    assert _ground_headline(hl, ["region", "total_revenue"], rows) == hl


# ── A2. Scalar percent/rate grounding (eval 2026-06-21, Q6) ───────────────────
# The repeat-rate result was a single cell 28.62 but the headline asserted 42.3% —
# both < 100, so the old >=100 floor let it through. A single-row result is one
# metric value, so EVERY number in the headline must match it.
def test_headline_grounds_wrong_scalar_percent():
    out = _ground_headline("Overall repeat purchase rate is 42.3%",
                           ["repeat_purchase_rate"], [["28.62"]])
    assert out != "Overall repeat purchase rate is 42.3%"
    assert "28.62%" in out and "42.3" not in out


def test_headline_keeps_correct_scalar_percent():
    hl = "Repeat purchase rate is 28.62%"
    assert _ground_headline(hl, ["repeat_purchase_rate"], [["28.62"]]) == hl


def test_headline_percent_matches_fraction_stored_rate():
    # a rate stored as a fraction (0.2862) still grounds a "28.6%" claim
    hl = "Repeat rate is 28.6%"
    assert _ground_headline(hl, ["repeat_rate"], [["0.2862"]]) == hl


def test_headline_breakdown_small_count_not_flagged():
    # "across 5 payment types" is a row count, not a data value — multi-row keeps the
    # >=100 floor so 5 is never grounded-out; the AOV cells are present and match.
    rows = [["credit_card", "70.82"], ["debit", "70.1"], ["voucher", "69.9"],
            ["paypal", "69.6"], ["boleto", "69.35"]]
    hl = "AOV is roughly flat across 5 payment types (69.35-70.82)"
    assert _ground_headline(hl, ["payment_type", "aov"], rows) == hl


CITIES = [["Mumbai", 19.07, 72.88, 412], ["Delhi", 28.61, 77.21, 388], ["Bengaluru", 12.97, 77.59, 301],
          ["Chennai", 13.08, 80.27, 254], ["Kolkata", 22.57, 88.36, 240], ["Hyderabad", 17.39, 78.49, 233],
          ["Pune", 18.52, 73.86, 190], ["Ahmedabad", 23.02, 72.57, 162], ["Jaipur", 26.91, 75.79, 121],
          ["Lucknow", 26.85, 80.95, 98]]


def test_a_count_the_rows_refute_is_corrected_in_place():
    # An attached sheet, 2026-11-17: ten cities, and the headline said five; the map under it drew ten.
    cols = ["city", "latitude", "longitude", "orders"]
    sql = "SELECT city, latitude, longitude, COUNT(*) AS orders FROM sheet GROUP BY 1, 2, 3"
    assert (_ground_headline("Orders by city plotted as map points across five Indian metros", cols, CITIES, sql)
            == "Orders by city plotted as map points across ten Indian metros")
    assert _ground_headline("Orders across 5 cities", cols, CITIES, sql) == "Orders across 10 cities"
    assert _ground_headline("All Five metros order steadily", cols, CITIES, sql) == "All Ten metros order steadily"
    # a numeric id counts its things too
    stores = [[i, 1000 + i] for i in range(1, 8)]
    assert _ground_headline("Revenue across four stores", ["store_id", "revenue"], stores) == \
        "Revenue across seven stores"


def test_a_count_the_rows_do_not_refute_is_left_alone():
    cols = ["city", "latitude", "longitude", "orders"]
    sql = "SELECT city, latitude, longitude, COUNT(*) AS orders FROM sheet GROUP BY 1, 2, 3"
    for said in ("Orders across ten Indian metros",                 # right
                 "Orders across the 3 largest cities",              # some of them
                 "Orders across these five other cities",           # some of them
                 "Orders across 12 months, Mumbai first",           # a period the rows add up
                 "Orders across 40 cities, ten shown",              # more than the rows: they cannot say
                 "Top 3 cities hold a third of orders"):            # not a count of the rows
        assert _ground_headline(said, cols, CITIES, sql) == said
    # a count of what the statement filters on but does not return
    by_region = "SELECT city, latitude, longitude, COUNT(*) AS orders FROM sheet WHERE region IN ('N','E','W') GROUP BY 1, 2, 3"
    assert _ground_headline("Orders across 3 regions", cols, CITIES, by_region) == "Orders across 3 regions"
    # the count of another column the rows hold
    rows = [[c, t, 1] for c in ("Mumbai", "Delhi") for t in ("cash", "card", "upi")]
    assert _ground_headline("Orders across 3 payment types", ["city", "payment_type", "orders"], rows) == \
        "Orders across 3 payment types"


def test_headline_scalar_year_not_flagged():
    hl = "In 2025 revenue was $104.8M"
    assert _ground_headline(hl, ["revenue"], [["104800000"]]) == hl


# ── B. Missing-column repair diagnosis ────────────────────────────────────────
def test_missing_column_hint_extracts_and_instructs_join():
    h = _missing_column_hint('Binder Error: Table "invoices" does not have a column named "order_ts"')
    assert h and "order_ts" in h and "JOIN" in h


def test_missing_column_hint_surfaces_candidate_bindings():
    h = _missing_column_hint('Referenced column "order_ts" not found!\nCandidate bindings: "invoices.order_id"')
    assert h and "invoices.order_id" in h


def test_missing_column_hint_silent_on_unrelated():
    assert _missing_column_hint("syntax error near SELECT") is None
    assert _missing_column_hint('Table with name "x" does not exist!') is None


# ── C. Unsafe-metric guard ────────────────────────────────────────────────────
def test_unsafe_metric_flags_subquery_in_aggregate():
    bad = ("SUM(gross_margin_usd - (SELECT COALESCE(SUM(spend_usd),0) "
           "FROM marketing_ledger) / COUNT(DISTINCT order_id))")
    assert _unsafe_metric_sql(bad)
    assert _safe_metric_fallback(bad) == "SUM(gross_margin_usd)"


def test_unsafe_metric_flags_product_of_aggregates():
    assert _unsafe_metric_sql("SUM(price)*SUM(qty)")


def test_unsafe_metric_silent_on_clean():
    for ok in ("SUM(final_price_usd * quantity)", "SUM(revenue_net)",
               "SUM(margin_usd) - SUM(spend_usd)", "COUNT(DISTINCT order_id)"):
        assert _unsafe_metric_sql(ok) is None


# ── ADA grounding: join-complete schema ───────────────────────────────────────
def test_grounded_schema_includes_date_columns_host_table():
    """The metric is on `invoices`; the timestamp is on `orders`. The old metric-only
    filter dropped `orders` (so the coder hallucinated a date column); the grounded
    schema must include `orders` + a join hint."""
    old = _filter_schema(_SCHEMA, ["analytics.invoices"])
    new = _build_grounded_schema(_SCHEMA, "analytics.invoices", [],
                                 "analytics.orders.order_ts", "Why did revenue change monthly?")
    assert "order_ts" not in old            # the bug
    assert "order_ts" in new                # the fix — orders is now visible
    assert "foo" not in new                 # still focused (unrelated table excluded)
    assert "JOIN PATHS" in new and "order_id" in new   # explicit join keys provided


def test_grounded_schema_expands_fk_neighbour_without_date_table():
    """Even without an explicit date table, an FK neighbour holding needed columns is added."""
    new = _build_grounded_schema(_SCHEMA, "analytics.invoices", [], "", "revenue by customer")
    assert "analytics.orders" in new        # reached via FK on order_id
    assert "foo" not in new


def test_grounded_schema_falls_back_safely_on_garbage():
    # never raises; returns at least the metric table block
    out = _build_grounded_schema(_SCHEMA, "analytics.invoices", None, None, None)
    assert "invoices" in out


# ── ADA grounding: date-column resolution ─────────────────────────────────────
def test_resolve_hallucinated_date_column_to_joinable_table():
    from pramanyx.agent.investigate import _resolve_date_column
    r, changed = _resolve_date_column(
        "analytics.invoices.invoice_date", "analytics.invoices", _SCHEMA + """
TABLE: analytics.orders2  (1 rows)
  order_id  BIGINT
  order_ts  TIMESTAMP""", [])
    assert changed and r.endswith("order_ts")   # resolved to the real timestamp on a joinable table


def test_resolve_leaves_valid_date_column_untouched():
    from pramanyx.agent.investigate import _resolve_date_column
    r, changed = _resolve_date_column("analytics.orders.order_ts", "analytics.orders", _SCHEMA, [])
    assert not changed and r == "analytics.orders.order_ts"


# ── ADA grounding: resolver works on the Data Catalog (## markdown) format ─────
_CATALOG = """## analytics.invoices

| Column | Type | Nullable |
|---|---|---|
| order_id | VARCHAR | YES |
| revenue_net | DOUBLE | YES |

Sample (5 rows):
| order_id | revenue_net |
|---|---|
| ORD-1 | 112.2 |

## analytics.orders

| Column | Type | Nullable |
|---|---|---|
| order_id | VARCHAR | YES |
| order_ts | TIMESTAMP | YES |
"""


def test_resolver_handles_data_catalog_markdown_format():
    from pramanyx.agent.investigate import _typed_columns, _resolve_date_column
    typed = _typed_columns(_CATALOG)
    assert ("order_ts", "TIMESTAMP") in typed.get("analytics.orders", [])
    assert "order_id" not in [c for c, _ in typed.get("analytics.orders", []) if c == "ORD-1"]  # sample rows ignored
    r, changed = _resolve_date_column("analytics.invoices.order_id", "analytics.invoices", _CATALOG, [])
    assert changed and r == "analytics.orders.order_ts"


# ── Latency: skip narrator when a phase has no usable data ─────────────────────
def test_has_usable_data():
    from pramanyx.agent.investigate import _has_usable_data
    class R:
        def __init__(self, err, n): self.error=err; self.row_count=n
    q=object()
    assert _has_usable_data([(q, R(None, 5))]) is True
    assert _has_usable_data([(q, R("boom", 0))]) is False
    assert _has_usable_data([(q, R(None, 0))]) is False
    assert _has_usable_data([(q, R("e", 0)), (q, R(None, 3))]) is True   # one good is enough
    assert _has_usable_data([]) is False


# ── A3. Scalar restatement is held to the cell's rounding, not a 2% band ──────
# Superstore 2026-08-14: the query returned 3.96 and the narrator wrote "3.99 days" —
# 0.76% off, so the 2% band that forgives "$1.2M" for 1,187,432 forgave a wrong digit.
def test_headline_scalar_wrong_digit_is_grounded():
    out = _ground_headline("Average days between order date and ship date is 3.99",
                           ["avg_days"], [["3.9584750850510306"]])
    assert "3.99" not in out and "3.96" in out


def test_headline_scalar_legitimate_rounding_still_passes():
    rows = [["3.9584750850510306"]]
    for hl in ("Average days between order and ship is 3.96",
               "Average days between order and ship is 4.0",
               "Orders ship in about 4 days on average"):
        assert _ground_headline(hl, ["avg_days"], rows) == hl, hl


def test_headline_scalar_percent_rounding_still_passes():
    # a fraction stated as a percent, at the precision the headline shows
    assert _ground_headline("Return rate is 8.6%", ["return_rate"], [["0.0857"]]) == "Return rate is 8.6%"
    out = _ground_headline("Return rate is 9.1%", ["return_rate"], [["0.0857"]])
    assert "9.1" not in out


def test_a_currency_sign_the_figures_do_not_carry_is_never_printed():
    """2026-11-26: theLook's dollars were headlined "€676,320.85" — the organisation reports in EUR, the dataset's
    currency was never confirmed, and only "$" was ever rewritten. A sign is one the figures carry: the answer's own
    money columns' (`gmv_eur`) or the dataset's confirmed one — else a plain amount."""
    assert _apply_currency("Revenue was €676,320.85 over the period", "") == "Revenue was 676,320.85 over the period"
    assert _apply_currency("Revenue was €676,320.85", "$") == "Revenue was $676,320.85"
    assert _apply_currency("GMV was €17.9m, $2m of it refunds", "", {"EUR"}) == "GMV was €17.9m, €2m of it refunds"
    assert _apply_currency("GMV was R$ 5m", "", {"BRL"}) == "GMV was R$ 5m"
    assert _apply_currency("EUR and USD both named, €1 and $2", "", {"EUR", "USD"}) == "EUR and USD both named, €1 and $2"

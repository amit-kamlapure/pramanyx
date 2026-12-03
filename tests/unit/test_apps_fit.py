"""How one measure moves with another within each group (`pramanyx/apps/fit.py`; 2026-12-03, Pricing What-if)."""
import pytest

from pramanyx.apps import fit as F

COLS = ["product_id", "period", "units", "sales", "retail"]


def test_a_discount_that_sells_more_is_fitted_within_each_product():
    # two products, each selling more in the month it was cheaper; the second always sells ten times more
    rows = [
        [1, "2026-01", 10, 100, 100], [1, "2026-02", 15, 80, 100],
        [2, "2026-01", 100, 50, 50], [2, "2026-02", 150, 40, 50],
    ]
    got = F.fit(F.points(COLS, rows, within="product_id", y="units", x="sales", per="retail"), x_name="share of sales off retail",
                y_name="units", within_name="product_id")
    slope, r2, groups, points, words = (got[k] for k in ("slope", "r2", "groups", "points", "fit"))
    assert groups == 2 and points == 4
    # each sells 20% above its own mean when its share off is 10 points above its mean: a slope of 2
    assert slope == pytest.approx(2.0)
    assert r2 == pytest.approx(1.0)
    assert words.startswith("Strong fit, R² 1.00")


def test_no_variation_says_so_and_takes_the_slope_as_zero():
    # every sale at its list price: nothing to fit (theLook's own order lines)
    rows = [[1, "2026-01", 10, 100, 100], [1, "2026-02", 15, 100, 100], [2, "2026-01", 3, 50, 50], [2, "2026-02", 4, 50, 50]]
    got = F.fit(F.points(COLS, rows, within="product_id", y="units", x="sales", per="retail"), x_name="share of sales off retail",
                y_name="units", within_name="product_id")
    slope, r2, groups, points, words = (got[k] for k in ("slope", "r2", "groups", "points", "fit"))
    assert slope == 0 and r2 is None
    assert words == ("No usable fit (R² unavailable): too little variation in share of sales off retail or units within "
                     "each product id. Its slope is taken as zero.")


def test_a_group_of_one_point_and_a_point_without_a_list_price_are_left_out():
    rows = [[1, "2026-01", 10, 100, 100], [2, "2026-01", 5, 10, 0], [2, "2026-02", 5, 10, 20], [3, "2026-01", 9, 9, None]]
    got = F.fit(F.points(COLS, rows, within="product_id", y="units", x="sales", per="retail"))
    assert (got["groups"], got["points"]) == (0, 0)


def test_a_column_the_query_does_not_return_is_refused_in_words():
    with pytest.raises(F.FitRefused, match="does not return 'margin'"):
        F.points(COLS, [], within="product_id", y="margin", x="sales")

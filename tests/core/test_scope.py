"""The load plan is pure arithmetic over counts, so it tests headless."""

from __future__ import annotations

import pytest

from iceberg_toolkit.core import scope


def test_a_table_under_the_limit_loads_whole_with_no_limit_in_the_sql():
    plan = scope.Plan(total_rows=87, limit=500_000)
    assert plan.fits is True
    assert plan.truncates is False
    assert plan.effective_limit is None
    assert plan.expected_rows == 87
    assert "all 87 rows" in scope.describe(plan)


def test_a_table_over_the_limit_truncates_and_says_what_that_means():
    plan = scope.Plan(total_rows=1_943_065, limit=500_000)
    assert plan.fits is False
    assert plan.effective_limit == 500_000
    assert plan.expected_rows == 500_000
    said = scope.describe(plan)
    assert "1,943,065" in said
    assert "scattered" in said


def test_a_table_exactly_at_the_limit_still_fits():
    plan = scope.Plan(total_rows=500_000, limit=500_000)
    assert plan.fits is True
    assert plan.effective_limit is None


def test_no_limit_always_fits():
    plan = scope.Plan(total_rows=58_352_900, limit=None)
    assert plan.fits is True
    assert plan.effective_limit is None
    assert plan.expected_rows == 58_352_900


def test_an_uncounted_map_view_reports_unknown_rather_than_guessing():
    plan = scope.Plan(total_rows=1_943_065, view_rows=None, use_view=True, limit=500_000)
    assert plan.fits is None
    assert plan.truncates is None
    assert plan.expected_rows is None
    # The limit still goes into the SQL: an uncounted view is not a licence
    # to pull 1.9 million rows.
    assert plan.effective_limit == 500_000
    assert "Count rows in view" in scope.describe(plan)


def test_a_counted_map_view_that_fits_loads_in_full():
    plan = scope.Plan(total_rows=1_943_065, view_rows=26_187, use_view=True, limit=500_000)
    assert plan.fits is True
    assert plan.effective_limit is None
    assert "all 26,187 rows in the current map view" in scope.describe(plan)


def test_a_counted_map_view_over_the_limit_says_to_zoom_in():
    plan = scope.Plan(total_rows=1_943_065, view_rows=900_000, use_view=True, limit=500_000)
    assert plan.truncates is True
    assert plan.expected_rows == 500_000
    assert "Zoom in" in scope.describe(plan)


def test_a_table_with_no_stated_count_falls_back_to_the_limit():
    plan = scope.Plan(total_rows=None, limit=500_000)
    assert plan.fits is None
    assert plan.effective_limit == 500_000
    assert "up to 500,000 rows" in scope.describe(plan)


@pytest.mark.parametrize(
    ("plan", "loaded", "wanted"),
    [
        (scope.Plan(total_rows=87, limit=500_000), 87, "the whole table"),
        (
            scope.Plan(total_rows=1_943_065, limit=500_000),
            500_000,
            "Copied 500,000 of 1,943,065 rows",
        ),
        (
            scope.Plan(total_rows=1_943_065, view_rows=26_187, use_view=True, limit=500_000),
            26_187,
            "everything in the map view",
        ),
        # Uncounted view that came back exactly at the cap: assume it bit.
        (
            scope.Plan(total_rows=None, use_view=True, limit=500_000),
            500_000,
            "the row limit was reached",
        ),
    ],
)
def test_the_outcome_message_matches_what_landed(plan, loaded, wanted):
    assert wanted in scope.outcome(plan, loaded)


# -- the one-click decision ----------------------------------------------


def test_a_table_that_fits_is_taken_whole_even_with_a_map_view():
    plan = scope.choose(87, has_view=True, limit=500_000)
    assert plan.use_view is False
    assert plan.effective_limit is None
    assert plan.expected_rows == 87


def test_a_table_too_big_falls_back_to_the_map_view():
    plan = scope.choose(1_943_065, has_view=True, limit=500_000)
    assert plan.use_view is True
    assert plan.effective_limit == 500_000
    # Nobody counted the view, so the plan refuses to predict.
    assert plan.expected_rows is None


def test_with_no_map_view_a_big_table_keeps_the_limit_as_the_only_guard():
    plan = scope.choose(1_943_065, has_view=False, limit=500_000)
    assert plan.use_view is False
    assert plan.truncates is True
    assert "scattered" in scope.describe(plan)


def test_an_unstated_row_count_does_not_claim_to_fit():
    plan = scope.choose(None, has_view=True, limit=500_000)
    assert plan.fits is None
    assert plan.effective_limit == 500_000


# -- when a whole-table copy is worth a warning first --------------------


def test_a_big_table_is_worth_a_word_before_copying_it_whole():
    assert scope.should_warn(scope.WARN_ROWS + 1)
    assert not scope.should_warn(scope.WARN_ROWS)


def test_the_map_view_never_warns():
    # Scoping to the view is the answer the warning would have suggested.
    assert not scope.should_warn(scope.WARN_ROWS * 100, use_view=True)


def test_an_unknown_row_count_never_warns():
    # Guessing would teach users to dismiss the warning unread.
    assert not scope.should_warn(None)


def test_the_warning_names_the_size_and_the_way_out():
    text = scope.warning(5_000_000)
    assert "5,000,000" in text
    assert "map view" in text

"""Phase 7 checks: the KPI layer behaves like the business it describes.

The dbt tests cover structure and reconciliation — grains are unique, totals
match the facts, the arithmetic matches hand calculations. What is left for
pytest is behaviour: that the numbers move the way the generator's demand model
says they should, and that the documented edges in docs/kpi_definitions.md are
real rather than aspirational.

These read the `kpi` schema in the development database and skip when it is
empty (dbt has not been run) or Postgres is down.
"""

from __future__ import annotations

from datetime import date
from itertools import pairwise

import psycopg
import pytest

pytestmark = pytest.mark.integration

REQUIRED_TABLES = ("kpi_sales_monthly", "kpi_customer_monthly", "kpi_executive_summary")

WINDOW_START_MONTH = date(2023, 1, 1)
WINDOW_END_MONTH = date(2026, 8, 1)
EXPECTED_MONTHS = 44

# The generator compounds ANNUAL_GROWTH_RATE = 0.15 into customer acquisition
# only; revenue grows faster because each year's cohorts stack on the ones
# already ordering. The observed 19-22% is that compounding, not a defect, so
# the band is set from the output rather than from the input parameter.
MIN_ANNUAL_GROWTH_PCT = 10.0
MAX_ANNUAL_GROWTH_PCT = 30.0


@pytest.fixture(scope="module")
def kpis(settings) -> psycopg.Connection:
    try:
        conn = psycopg.connect(settings.postgres.dsn, connect_timeout=3)
    except psycopg.OperationalError as exc:  # pragma: no cover
        pytest.skip(f"Postgres unavailable ({exc}). Run `make up`.")

    present = {
        row[0]
        for row in conn.execute(
            "select table_name from information_schema.tables where table_schema = 'kpi'"
        ).fetchall()
    }
    missing = [table for table in REQUIRED_TABLES if table not in present]
    if missing:
        conn.close()
        pytest.skip(f"kpi tables missing: {missing}. Run `make dbt-build`.")

    try:
        yield conn
    finally:
        conn.close()


def scalar(conn: psycopg.Connection, sql: str):
    row = conn.execute(sql).fetchone()
    return row[0] if row else None


# --- the documented exclusions are real -------------------------------------


def test_cancelled_orders_are_excluded(kpis) -> None:
    """docs/kpi_definitions.md excludes them once, for everything below it."""
    kpi_revenue = scalar(kpis, "select sum(revenue_usd) from kpi.kpi_sales_monthly")
    completed = scalar(
        kpis,
        "select sum(net_revenue_usd) from marts.fact_sales where not is_cancelled",
    )
    everything = scalar(kpis, "select sum(net_revenue_usd) from marts.fact_sales")

    assert kpi_revenue == completed
    assert kpi_revenue < everything, "cancelled orders do not appear to be excluded"


def test_the_exclusion_is_material_enough_to_matter(kpis) -> None:
    """If cancellations were negligible the exclusion test above would be weak."""
    excluded = scalar(
        kpis,
        "select sum(net_revenue_usd) from marts.fact_sales where is_cancelled",
    )
    assert excluded > 0, "no cancelled revenue, so the exclusion is untested"


# --- the series is complete and correctly shaped ----------------------------


def test_every_month_of_the_window_is_present(kpis) -> None:
    months = scalar(kpis, "select count(*) from kpi.kpi_executive_summary")
    first = scalar(kpis, "select min(month_start_date) from kpi.kpi_executive_summary")
    last = scalar(kpis, "select max(month_start_date) from kpi.kpi_executive_summary")

    assert months == EXPECTED_MONTHS
    assert first == WINDOW_START_MONTH
    assert last == WINDOW_END_MONTH


def test_yoy_is_null_for_exactly_the_first_twelve_months(kpis) -> None:
    """Null, not zero: those months have no prior year in the data at all."""
    null_months = scalar(
        kpis,
        "select count(*) from kpi.kpi_executive_summary where revenue_yoy_pct is null",
    )
    assert null_months == 12

    latest_null = scalar(
        kpis,
        """
        select max(month_start_date) from kpi.kpi_executive_summary
        where revenue_yoy_pct is null
        """,
    )
    assert latest_null == date(2023, 12, 1)


def test_retention_is_null_for_exactly_the_first_month(kpis) -> None:
    null_months = scalar(
        kpis,
        """
        select count(*) from kpi.kpi_executive_summary
        where retention_rate_pct is null
        """,
    )
    assert null_months == 1


def test_the_first_month_is_all_new_customers(kpis) -> None:
    """Nobody can be returning in the first month of the window."""
    row = kpis.execute(
        """
        select active_customers, new_customers
        from kpi.kpi_executive_summary
        where month_start_date = %s
        """,
        (WINDOW_START_MONTH,),
    ).fetchone()
    active, new = row
    assert active == new


# --- the numbers move like the generator's demand model ---------------------


def test_annual_revenue_grows_year_on_year(kpis) -> None:
    rows = kpis.execute(
        """
        select year_number, sum(revenue_usd) as revenue
        from kpi.kpi_executive_summary
        where year_number in (2023, 2024, 2025)
        group by year_number
        order by year_number
        """
    ).fetchall()
    assert len(rows) == 3, "need three complete years to measure growth"

    revenues = [revenue for _, revenue in rows]
    for earlier, later in pairwise(revenues):
        growth_pct = float((later - earlier) / earlier * 100)
        assert MIN_ANNUAL_GROWTH_PCT <= growth_pct <= MAX_ANNUAL_GROWTH_PCT, (
            f"annual growth {growth_pct:.1f}% outside the expected band"
        )


def test_q4_outsells_the_rest_of_the_year(kpis) -> None:
    """The generator builds in a Q4 peak; it should survive into the KPI layer."""
    rows = kpis.execute(
        """
        select quarter_of_year, avg(revenue_usd) as avg_monthly_revenue
        from kpi.kpi_executive_summary
        where year_number in (2023, 2024, 2025)
        group by quarter_of_year
        order by quarter_of_year
        """
    ).fetchall()
    by_quarter = {quarter: revenue for quarter, revenue in rows}
    assert by_quarter[4] == max(by_quarter.values()), (
        f"Q4 is not the strongest quarter: {by_quarter}"
    )


def test_retention_sits_in_a_plausible_band(kpis) -> None:
    """A retention rate pinned at 0 or 1 means the join is wrong, not the business."""
    row = kpis.execute(
        """
        select min(retention_rate_pct), max(retention_rate_pct), avg(retention_rate_pct)
        from kpi.kpi_executive_summary
        where retention_rate_pct is not null
        """
    ).fetchone()
    lowest, highest, average = (float(value) for value in row)
    assert lowest > 0, "some month retained nobody"
    assert highest < 1, "some month retained everyone"
    assert 0.2 < average < 0.9, f"average retention {average:.2f} is implausible"


def test_acquisition_accounts_for_every_customer_who_ordered(kpis) -> None:
    """Every customer is acquired exactly once, in the month of their first order."""
    acquired = scalar(kpis, "select sum(new_customers) from kpi.kpi_executive_summary")
    ever_ordered = scalar(
        kpis,
        """
        select count(distinct c.customer_id)
        from marts.fact_sales as f
        join marts.dim_customer as c on f.customer_key = c.customer_key
        where not f.is_cancelled
        """,
    )
    assert acquired == ever_ordered


# --- ratios agree with their components -------------------------------------


def test_stored_ratios_match_their_components(kpis) -> None:
    """The stored ratio is a convenience; the components are the truth."""
    mismatched = scalar(
        kpis,
        """
        select count(*) from kpi.kpi_executive_summary
        where abs(gross_margin_pct - gross_margin_usd / revenue_usd) > 0.000001
            or abs(return_rate_units_pct - returned_units::numeric / units_sold) > 0.000001
        """,
    )
    assert mismatched == 0


def test_revenue_slices_sum_to_the_company_total(kpis) -> None:
    """Revenue is additive across every grain column, unlike customer counts."""
    sliced = scalar(kpis, "select sum(revenue_usd) from kpi.kpi_sales_monthly")
    company = scalar(kpis, "select sum(revenue_usd) from kpi.kpi_executive_summary")
    assert sliced == company


def test_customer_counts_by_segment_may_exceed_the_company_total(kpis) -> None:
    """The documented consequence of counting segment at order time.

    Asserted rather than merely written down, so that if the definition ever
    changes the docs and the data cannot drift apart silently. The gap is small
    and bounded; what matters is that it is explainable, not zero.
    """
    by_segment = scalar(
        kpis,
        """
        select sum(active_customers) from (
            select month_start_date, segment, max(active_customers) as active_customers
            from (
                select month_start_date, segment, sum(active_customers) as active_customers
                from kpi.kpi_customer_monthly
                group by month_start_date, segment
            ) t
            group by month_start_date, segment
        ) s
        """,
    )
    company = scalar(kpis, "select sum(active_customers) from kpi.kpi_executive_summary")
    assert by_segment >= company, "segment slices should never undercount"
    overcount_pct = float((by_segment - company) / company * 100)
    assert overcount_pct < 5, f"segment over-count {overcount_pct:.1f}% is larger than documented"

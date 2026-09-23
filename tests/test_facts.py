"""Phase 6 checks: the facts measure what they claim to.

The dbt tests cover structure — keys resolve, ranges are sane, the reconciliation
holds. What is left for pytest is the semantics: that FX was applied at the right
date and in the right direction, that COGS came from the dimension version valid
at the sale, that cancelled orders are present rather than quietly dropped, and
that returns can be attributed to the cohort of the sale they came from.

They read the `marts` tables in the development database and skip when those are
absent (dbt has not been run) or Postgres is down.
"""

from __future__ import annotations

import os
import subprocess

import psycopg
import pytest

from ingestion.config import REPO_ROOT

pytestmark = pytest.mark.integration

REQUIRED_TABLES = ("fact_sales", "fact_returns", "dim_product", "dim_date")

UNKNOWN_MEMBER_KEY = "-1"


@pytest.fixture(scope="module")
def marts(settings) -> psycopg.Connection:
    try:
        conn = psycopg.connect(settings.postgres.dsn, connect_timeout=3)
    except psycopg.OperationalError as exc:  # pragma: no cover
        pytest.skip(f"Postgres unavailable ({exc}). Run `make up`.")

    present = {
        row[0]
        for row in conn.execute(
            "select table_name from information_schema.tables where table_schema = 'marts'"
        ).fetchall()
    }
    missing = [table for table in REQUIRED_TABLES if table not in present]
    if missing:
        conn.close()
        pytest.skip(f"marts tables missing: {missing}. Run `make dbt-build`.")

    try:
        yield conn
    finally:
        conn.close()


def scalar(conn: psycopg.Connection, sql: str):
    row = conn.execute(sql).fetchone()
    return row[0] if row else None


# --- currency conversion ----------------------------------------------------


def test_usd_amounts_divide_local_by_the_rate(marts) -> None:
    """USD = local / rate, not local * rate.

    stg_fx_rates quotes units of local per USD, so the direction is easy to
    invert and the result still looks plausible in aggregate. A per-row check
    catches it; a total would not.
    """
    wrong = scalar(
        marts,
        """
        select count(*) from marts.fact_sales
        where abs(net_revenue_usd - net_amount_local / fx_rate) > 0.01
        """,
    )
    assert wrong == 0


def test_usd_orders_convert_at_par(marts) -> None:
    mismatched = scalar(
        marts,
        """
        select count(*) from marts.fact_sales
        where currency_code = 'USD'
            and (fx_rate <> 1 or net_revenue_usd <> net_amount_local)
        """,
    )
    assert mismatched == 0


def test_sales_use_the_order_date_rate(marts) -> None:
    mismatched = scalar(
        marts,
        """
        select count(*) from marts.fact_sales as f
        join staging.stg_fx_rates as fx
            on f.order_date = fx.rate_date and f.currency_code = fx.quote_currency
        where f.fx_rate <> fx.rate
        """,
    )
    assert mismatched == 0


def test_refunds_use_the_return_date_rate(marts) -> None:
    """Refunds convert when the cash moved, not when the sale happened."""
    mismatched = scalar(
        marts,
        """
        select count(*) from marts.fact_returns as r
        join staging.stg_fx_rates as fx
            on r.return_date = fx.rate_date and r.currency_code = fx.quote_currency
        where r.fx_rate <> fx.rate
        """,
    )
    assert mismatched == 0


# --- COGS comes from the dimension version valid at the sale ----------------


def test_cogs_uses_the_cost_in_force_on_the_order_date(marts) -> None:
    """The reason dim_product is SCD2.

    Recomputes COGS from the product version whose validity range covers the
    order date. Joining on is_current instead would pass on any product whose
    price never moved and fail on the rest, so this is the check that the dated
    join is real.
    """
    mismatched = scalar(
        marts,
        """
        select count(*) from marts.fact_sales as f
        join marts.dim_product as p on f.product_key = p.product_key
        where abs(f.cogs_usd - round(f.quantity * p.unit_cost_usd, 2)) > 0.01
            or f.order_date < p.valid_from
            or f.order_date >= p.valid_to
        """,
    )
    assert mismatched == 0


def test_margin_is_revenue_less_cogs(marts) -> None:
    mismatched = scalar(
        marts,
        """
        select count(*) from marts.fact_sales
        where abs(gross_margin_usd - (net_revenue_usd - cogs_usd)) > 0.001
        """,
    )
    assert mismatched == 0


def test_realised_margin_tracks_the_catalogue_by_category(marts, settings) -> None:
    """Gross margin per category should match the catalogue margin closely.

    Not exactly, for two reasons. Local shelf prices come from a fixed price book
    that drifts from spot FX by design, so converting back to USD moves the
    realised figure a little. And the realised margin is revenue-weighted while
    the catalogue figure is a plain average, so which products actually sold
    matters — at CI scale that sample is coarse enough to open a gap of several
    points on its own. The tolerance widens accordingly rather than being set
    loose enough to pass at any scale, which would stop it catching anything.

    A gap beyond that would mean COGS is valued against the wrong dimension
    version or converted in the wrong currency.
    """
    tolerance = 3 if settings.generator_scale >= 0.5 else 8
    rows = marts.execute(
        """
        select
            p.category,
            round(100 * avg(p.list_margin_pct), 1) as catalogue_pct,
            round(
                100 * (sum(f.gross_amount_usd) - sum(f.cogs_usd)) / sum(f.gross_amount_usd), 1
            ) as realised_pct
        from marts.fact_sales as f
        join marts.dim_product as p on f.product_key = p.product_key
        group by p.category
        """
    ).fetchall()
    assert rows, "no categories found"
    for category, catalogue_pct, realised_pct in rows:
        assert abs(catalogue_pct - realised_pct) < tolerance, (
            f"{category}: catalogue {catalogue_pct}% vs realised {realised_pct}% "
            f"(tolerance {tolerance} at scale {settings.generator_scale})"
        )


# --- cancelled orders are present and flagged -------------------------------


def test_cancelled_orders_are_kept_and_flagged(marts) -> None:
    cancelled = scalar(marts, "select count(*) from marts.fact_sales where is_cancelled")
    assert cancelled > 0, "no cancelled lines in the fact — were they dropped?"

    inconsistent = scalar(
        marts,
        """
        select count(*) from marts.fact_sales
        where is_cancelled <> (order_status = 'cancelled')
        """,
    )
    assert inconsistent == 0


def test_every_clean_order_line_became_a_fact(marts) -> None:
    """Nothing is lost between staging and the fact."""
    staged = scalar(marts, "select count(*) from staging.stg_order_lines")
    facts = scalar(marts, "select count(*) from marts.fact_sales")
    assert facts == staged


# --- returns attribute to the sale's cohort ---------------------------------


def test_returns_inherit_the_sales_dimension_keys(marts) -> None:
    """Return rate is defined by order-date cohort, so the keys must match.

    Re-resolving the dimensions at return_date would put the numerator and
    denominator of that ratio on different versions.
    """
    mismatched = scalar(
        marts,
        """
        select count(*) from marts.fact_returns as r
        join marts.fact_sales as s on r.order_line_id = s.order_line_id
        where r.customer_key <> s.customer_key
            or r.product_key <> s.product_key
            or r.region_key <> s.region_key
            or r.order_date_key <> s.date_key
        """,
    )
    assert mismatched == 0


def test_returns_never_precede_their_sale(marts) -> None:
    impossible = scalar(
        marts,
        "select count(*) from marts.fact_returns where return_date_key < order_date_key",
    )
    assert impossible == 0


def test_return_rate_is_in_the_generators_band(marts) -> None:
    """PLAN.md specifies a 6-12% return rate varying by category."""
    overall = scalar(
        marts,
        """
        select round(
            100.0 * (select sum(returned_quantity) from marts.fact_returns)
            / (select sum(quantity) from marts.fact_sales), 2)
        """,
    )
    assert 5 <= overall <= 13, f"overall return rate {overall}% outside the expected band"

    spread = marts.execute(
        """
        select p.category,
               round(100.0 * sum(r.returned_quantity) / sum(f.quantity), 1) as rate
        from marts.fact_sales as f
        join marts.dim_product as p on f.product_key = p.product_key
        left join marts.fact_returns as r on r.order_line_id = f.order_line_id
        group by p.category
        """
    ).fetchall()
    rates = [rate for _, rate in spread]
    assert max(rates) - min(rates) > 1, "return rate does not vary by category"


# --- no fact falls back to the unknown member -------------------------------


@pytest.mark.parametrize("table", ["fact_sales", "fact_returns"])
def test_no_fact_lands_on_the_unknown_member(marts, table) -> None:
    """The sentinel exists for safety, but nothing on this dataset should need it.

    Staging rejects orphan product ids and orphan return lines, and the
    dimensions cover their whole timelines, so a row here means a dimension gap.
    """
    unresolved = scalar(
        marts,
        f"""
        select count(*) from marts.{table}
        where '{UNKNOWN_MEMBER_KEY}' in (customer_key, product_key, region_key)
        """,
    )
    assert unresolved == 0


# --- incremental equals full refresh ----------------------------------------


@pytest.mark.skipif(
    os.environ.get("RUN_INCREMENTAL_CHECK") != "1",
    reason="rebuilds the warehouse twice; set RUN_INCREMENTAL_CHECK=1 to run",
)
def test_incremental_matches_full_refresh() -> None:
    """PLAN.md Phase 6, condition 4, via `make verify-incremental`.

    Kept out of the default run because it regenerates the dataset and rebuilds
    the facts three times. The make target is self-checking: the comparison
    raises in Postgres, so a non-zero exit is the assertion.
    """
    result = subprocess.run(
        ["make", "verify-incremental"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "matches full refresh exactly" in (result.stdout + result.stderr)

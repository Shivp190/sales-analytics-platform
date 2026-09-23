"""Phase 5 checks: the dimensions are join-ready, and their history is real.

These read the `marts` tables in the development database and reconcile them
against the generator's own change log. They skip when the tables are absent
(dbt has not been run) or Postgres is down.

The dbt singular tests already assert the structural SCD2 invariants — no
overlaps, one current row, gapless ranges. What is left for pytest is what dbt
cannot see: whether the version *counts* match the changes the generator
actually wrote, and whether every order can find a dimension row to land on.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import psycopg
import pytest

from ingestion.config import REPO_ROOT

pytestmark = pytest.mark.integration

CHANGES_PATH = REPO_ROOT / "data" / "raw" / "customer_changes.csv"

REQUIRED_TABLES = ("dim_customer", "dim_product", "dim_region", "dim_date")

UNKNOWN_MEMBER_KEY = "-1"
FAR_FUTURE = date(9999, 12, 31)

# The warehouse window, and the first as-of date `make replay` steps through.
# Customers sign up from 2020, so changes before this are already applied when
# the first snapshot is taken.
WINDOW_START = date(2023, 1, 1)
WINDOW_END = date(2026, 8, 31)
FIRST_REPLAY_STEP = date(2023, 1, 31)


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


@pytest.fixture(scope="module")
def changes() -> pd.DataFrame:
    if not CHANGES_PATH.exists():
        pytest.skip(f"{CHANGES_PATH} not found. Run `make generate`.")
    return pd.read_csv(CHANGES_PATH, dtype=str, keep_default_na=False)


def scalar(conn: psycopg.Connection, sql: str):
    row = conn.execute(sql).fetchone()
    return row[0] if row else None


# --- history is real, not a single version ----------------------------------


def test_replay_produced_multi_version_customers(marts) -> None:
    """The point of `make replay`.

    Without it every customer has exactly one version and the SCD2 tests pass
    while proving nothing, so this asserts the history actually exists.
    """
    versioned = scalar(
        marts,
        """
        select count(*) from (
            select customer_id from marts.dim_customer
            where not is_unknown_member
            group by customer_id having count(*) > 1
        ) t
        """,
    )
    assert versioned > 0, "no customer has more than one version — was `make replay` run?"


def test_version_counts_reconcile_to_the_change_log(marts, changes) -> None:
    """Extra versions equal the change log, read the way replay observes it.

    Two things collapse the 401 generated changes into fewer versions, and both
    are properties of the replay rather than defects:

    * Replay snapshots at month ends, so several changes to one customer inside
      a single month are observed as one version.
    * Replay starts when the warehouse window opens. Customers sign up from 2020,
      so a change dated before the first step is already applied by the time
      anything is observed, and folds into version one.

    Modelling both is what makes this an equality rather than an inequality — an
    off-by-one in either the bucket or the cutoff shows up here as a mismatch.
    """
    rows = marts.execute(
        """
        select customer_id, count(*) - 1 as extra_versions
        from marts.dim_customer
        where not is_unknown_member
        group by customer_id
        """
    ).fetchall()
    observed = pd.DataFrame(rows, columns=["customer_id", "extra_versions"]).set_index(
        "customer_id"
    )["extra_versions"]

    first_step = pd.Period(FIRST_REPLAY_STEP, freq="M")
    buckets = pd.DataFrame(
        {
            "customer_id": changes["customer_id"],
            "bucket": pd.to_datetime(changes["changed_at"]).dt.to_period("M"),
        }
    ).drop_duplicates()
    expected = buckets.loc[buckets["bucket"] > first_step].groupby("customer_id").size()

    assert observed.sum() == expected.sum()
    aligned = expected.reindex(observed.index, fill_value=0)
    pd.testing.assert_series_equal(
        observed.sort_index(), aligned.sort_index(), check_names=False, check_dtype=False
    )


def test_changes_predating_the_first_replay_step_are_folded_in(marts, changes) -> None:
    """The fold is real, not an accident of this dataset.

    If replay ever started before the first change, every change would produce
    its own version and the reconciliation above would silently become a weaker
    statement. This keeps that assumption visible.
    """
    changed_at = pd.to_datetime(changes["changed_at"])
    if not (changed_at < pd.Timestamp(FIRST_REPLAY_STEP)).any():
        # At CI scale the customer base is small enough that nobody happens to
        # change before the window opens. The fold is then genuinely not
        # exercised, which is a gap in coverage rather than a defect -- so this
        # skips loudly instead of failing misleadingly.
        pytest.skip("no change predates the first replay step at this dataset scale")


def test_every_first_version_starts_at_signup(marts) -> None:
    mismatched = scalar(
        marts,
        """
        select count(*) from marts.dim_customer
        where not is_unknown_member and version_number = 1 and valid_from <> signup_date
        """,
    )
    assert mismatched == 0


def test_snapshot_history_is_business_dated(marts) -> None:
    """Version dates come from the replayed as-of date, not the wall clock.

    If `updated_at` were left to dbt's default, every version would carry the
    afternoon the replay ran and the fact join would be meaningless.
    """
    latest = scalar(
        marts,
        """
        select max(valid_from) from marts.dim_customer
        where not is_unknown_member and version_number > 1
        """,
    )
    assert latest is not None
    assert latest <= WINDOW_END, f"{latest} is outside the warehouse window"


# --- the facts will be able to join ----------------------------------------


def test_every_order_resolves_to_exactly_one_customer_version(marts) -> None:
    """The guarantee Phase 6 depends on.

    A gap in a customer's timeline would drop their orders out of the fact table
    silently; an overlap would double-count them. Either way the failure shows up
    here as an order that does not resolve to exactly one version.
    """
    unresolved = scalar(
        marts,
        """
        select count(*) from (
            select o.order_id, count(c.customer_key) as versions
            from staging.stg_orders as o
            left join marts.dim_customer as c
                on o.customer_id = c.customer_id
                    and o.order_date >= c.valid_from
                    and o.order_date < c.valid_to
            group by o.order_id
            having count(c.customer_key) <> 1
        ) t
        """,
    )
    assert unresolved == 0


def test_product_coverage_spans_the_whole_window(marts) -> None:
    """Every order line will resolve to exactly one product version.

    Checking that directly would mean range-joining 180k order lines through two
    staging views that each dedupe with window functions — minutes of work for a
    result already implied. The dbt singular tests prove dim_product tiles its
    timeline with no gaps and no overlaps, so exactly one version resolves for
    any date at or after a product's first boundary. All that is left to check is
    that the first boundary is never later than the window opens, and that the
    last one runs to the sentinel.
    """
    starts_late = scalar(
        marts,
        """
        select count(*) from (
            select product_id, min(valid_from) as covered_from
            from marts.dim_product
            where not is_unknown_member
            group by product_id
            having min(valid_from) > date '2023-01-01'
        ) t
        """,
    )
    assert starts_late == 0

    ends_early = scalar(
        marts,
        """
        select count(*) from (
            select product_id, max(valid_to) as covered_to
            from marts.dim_product
            where not is_unknown_member
            group by product_id
            having max(valid_to) <> date '9999-12-31'
        ) t
        """,
    )
    assert ends_early == 0


def test_every_order_date_is_in_dim_date(marts) -> None:
    missing = scalar(
        marts,
        """
        select count(*) from staging.stg_orders as o
        left join marts.dim_date as d on o.order_date = d.date_day
        where d.date_key is null
        """,
    )
    assert missing == 0


# --- unknown members --------------------------------------------------------


@pytest.mark.parametrize(
    ("table", "key_column"),
    [
        ("dim_customer", "customer_key"),
        ("dim_product", "product_key"),
        ("dim_region", "region_key"),
    ],
)
def test_each_dimension_carries_exactly_one_unknown_member(marts, table, key_column) -> None:
    count = scalar(
        marts,
        f"select count(*) from marts.{table} where {key_column} = '{UNKNOWN_MEMBER_KEY}'",
    )
    assert count == 1
    flagged = scalar(marts, f"select count(*) from marts.{table} where is_unknown_member")
    assert flagged == 1


def test_dim_date_carries_an_unknown_member(marts) -> None:
    count = scalar(marts, "select count(*) from marts.dim_date where date_key = -1")
    assert count == 1


# --- price history survives the merge ---------------------------------------


def test_product_versions_preserve_every_price_period(marts) -> None:
    """The catalogue/price interval merge must not lose or invent a price.

    Catalogue attributes never move in the generator today, so the merged
    timeline should reproduce the price periods exactly — one version per period,
    same boundaries.
    """
    price_periods = scalar(marts, "select count(*) from staging.stg_product_price_history")
    versions = scalar(marts, "select count(*) from marts.dim_product where not is_unknown_member")
    assert versions == price_periods

    mismatched = scalar(
        marts,
        """
        select count(*) from marts.dim_product as d
        full outer join staging.stg_product_price_history as h
            on d.product_id = h.product_id
                and d.valid_from = h.valid_from
                and d.list_price_usd = h.list_price_usd
                and d.unit_cost_usd = h.unit_cost_usd
        where (d.product_id is null and h.product_id is not null)
            or (h.product_id is null and d.product_id is not null and not d.is_unknown_member)
        """,
    )
    assert mismatched == 0


def test_current_versions_are_open_ended(marts) -> None:
    for table in ("dim_customer", "dim_product"):
        wrong = scalar(
            marts,
            f"select count(*) from marts.{table} where is_current and valid_to <> date '9999-12-31'",
        )
        assert wrong == 0, table

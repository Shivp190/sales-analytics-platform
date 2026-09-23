"""Phase 4 checks: the staging layer cleans what it should, rejects what it must,
and loses nothing in between.

These read the `staging` models in the development database and reconcile them
against the generator's injection manifest. They skip when the models are absent
(dbt has not been run) or Postgres is down.
"""

from __future__ import annotations

import json

import psycopg
import pytest

from ingestion.config import REPO_ROOT

pytestmark = pytest.mark.integration

MANIFEST_PATH = REPO_ROOT / "data" / "raw" / "_injection_manifest.json"

REQUIRED_MODELS = (
    "stg_regions",
    "stg_products",
    "stg_product_price_history",
    "stg_customers",
    "stg_customer_changes",
    "stg_orders",
    "stg_order_lines",
    "stg_order_lines_rejected",
    "stg_returns",
    "stg_returns_rejected",
    "stg_fx_rates",
)


@pytest.fixture(scope="module")
def manifest() -> dict:
    if not MANIFEST_PATH.exists():
        pytest.skip(f"{MANIFEST_PATH} not found. Run `make generate`.")
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def injections(manifest: dict) -> dict[str, dict]:
    return {i["issue_key"]: i for i in manifest["injections"]}


@pytest.fixture(scope="module")
def warehouse(settings) -> psycopg.Connection:
    try:
        conn = psycopg.connect(settings.postgres.dsn, connect_timeout=3)
    except psycopg.OperationalError as exc:  # pragma: no cover
        pytest.skip(f"Postgres unavailable ({exc}). Run `make up`.")

    # information_schema.tables covers both tables and views. Staging was
    # materialised as views until Phase 6 moved it to tables for the query
    # planner's sake; querying information_schema.views made every test in this
    # module skip silently the moment that changed.
    present = {
        row[0]
        for row in conn.execute(
            "select table_name from information_schema.tables where table_schema = 'staging'"
        ).fetchall()
    }
    missing = [model for model in REQUIRED_MODELS if model not in present]
    if missing:
        conn.close()
        pytest.skip(f"staging models missing: {missing}. Run `make dbt-build`.")

    try:
        yield conn
    finally:
        conn.close()


def scalar(conn: psycopg.Connection, sql: str) -> int:
    row = conn.execute(sql).fetchone()
    return row[0] if row else 0


# --- rejected rows reconcile to the manifest --------------------------------


@pytest.mark.parametrize("issue_key", ["negative_quantity", "orphan_product_id"])
def test_rejected_counts_match_the_manifest(warehouse, injections, issue_key: str) -> None:
    expected = injections[issue_key]["row_count"]
    actual = scalar(
        warehouse,
        "select count(*) from staging.stg_order_lines_rejected "
        f"where rejection_reason = '{issue_key}'",
    )
    assert actual == expected


@pytest.mark.parametrize("issue_key", ["negative_quantity", "orphan_product_id"])
def test_rejected_ids_match_the_manifest(warehouse, injections, issue_key: str) -> None:
    expected = set(injections[issue_key]["affected_ids"])
    rows = warehouse.execute(
        "select order_line_id from staging.stg_order_lines_rejected "
        f"where rejection_reason = '{issue_key}'"
    ).fetchall()
    assert {row[0] for row in rows} == expected


def test_total_rejected_equals_the_two_hard_rule_injections(warehouse, injections) -> None:
    expected = (
        injections["negative_quantity"]["row_count"] + injections["orphan_product_id"]["row_count"]
    )
    assert scalar(warehouse, "select count(*) from staging.stg_order_lines_rejected") == expected


def test_duplicates_are_collapsed_not_rejected(warehouse, injections) -> None:
    """Duplicates are a dedupe concern, not a hard-rule failure."""
    raw_rows = scalar(warehouse, "select count(*) from raw.order_lines")
    distinct_rows = scalar(warehouse, "select count(distinct order_line_id) from raw.order_lines")
    assert raw_rows - distinct_rows == injections["duplicate_order_line"]["row_count"]

    duplicated_ids = set(injections["duplicate_order_line"]["affected_ids"])
    rejected = warehouse.execute(
        "select order_line_id from staging.stg_order_lines_rejected"
    ).fetchall()
    assert duplicated_ids.isdisjoint({row[0] for row in rejected})


def test_no_order_line_is_lost_between_raw_and_staging(warehouse) -> None:
    distinct_raw = scalar(warehouse, "select count(distinct order_line_id) from raw.order_lines")
    clean = scalar(warehouse, "select count(*) from staging.stg_order_lines")
    rejected = scalar(warehouse, "select count(*) from staging.stg_order_lines_rejected")
    assert clean + rejected == distinct_raw


def test_clean_and_rejected_sets_are_disjoint(warehouse) -> None:
    overlap = scalar(
        warehouse,
        """
        select count(*) from staging.stg_order_lines clean
        join staging.stg_order_lines_rejected bad
          on clean.order_line_id = bad.order_line_id
        """,
    )
    assert overlap == 0


# --- the rejection cascade --------------------------------------------------


def test_returns_against_rejected_lines_are_themselves_rejected(warehouse) -> None:
    expected = scalar(
        warehouse,
        """
        select count(*) from raw.returns r
        where trim(r.order_line_id) not in (
            select order_line_id from staging.stg_order_lines
        )
        """,
    )
    actual = scalar(warehouse, "select count(*) from staging.stg_returns_rejected")
    assert actual == expected
    assert actual > 0, "the injected defects should orphan at least some returns"


def test_no_return_is_lost_between_raw_and_staging(warehouse) -> None:
    raw_rows = scalar(warehouse, "select count(*) from raw.returns")
    clean = scalar(warehouse, "select count(*) from staging.stg_returns")
    rejected = scalar(warehouse, "select count(*) from staging.stg_returns_rejected")
    assert clean + rejected == raw_rows


# --- cleaning ---------------------------------------------------------------


def test_null_emails_match_the_manifest(warehouse, injections) -> None:
    """Blank emails become null, so a missing email reads as missing."""
    actual = scalar(warehouse, "select count(*) from staging.stg_customers where email is null")
    assert actual == injections["null_email"]["row_count"]
    assert scalar(warehouse, "select count(*) from staging.stg_customers where email = ''") == 0


def test_customer_text_is_trimmed_and_lowercased(warehouse) -> None:
    untrimmed = scalar(
        warehouse,
        """
        select count(*) from staging.stg_customers
        where email <> trim(email)
           or email <> lower(email)
           or first_name <> trim(first_name)
           or last_name <> trim(last_name)
        """,
    )
    assert untrimmed == 0


def test_product_casing_defects_are_repaired(warehouse) -> None:
    """Raw fragments the five categories; staging must put them back together."""
    raw_categories = scalar(warehouse, "select count(distinct category) from raw.products")
    clean_categories = scalar(
        warehouse, "select count(distinct category) from staging.stg_products"
    )
    assert raw_categories > 5, "the casing injection should have fragmented categories"
    assert clean_categories == 5


def test_no_staging_text_carries_stray_whitespace(warehouse) -> None:
    for table, column in (
        ("stg_products", "category"),
        ("stg_products", "brand"),
        ("stg_customers", "first_name"),
        ("stg_regions", "sales_territory"),
    ):
        untrimmed = scalar(
            warehouse,
            f"select count(*) from staging.{table} where {column} <> trim({column})",
        )
        assert untrimmed == 0, f"{table}.{column}"


def test_segment_acronym_survives_normalisation(warehouse) -> None:
    """initcap would turn SMB into Smb; segment must keep its casing."""
    rows = warehouse.execute("select distinct segment from staging.stg_customers").fetchall()
    assert {row[0] for row in rows} == {"Consumer", "SMB", "Enterprise"}


def test_late_arriving_orders_are_flagged_and_match_the_manifest(warehouse, injections) -> None:
    actual = scalar(warehouse, "select count(*) from staging.stg_orders where is_late_arriving")
    assert actual == injections["late_arriving_order"]["row_count"]


# --- fx spine ---------------------------------------------------------------


def test_fx_spine_has_no_gaps(warehouse) -> None:
    """Every calendar day must carry a rate, or weekend orders lose their FX."""
    assert scalar(warehouse, "select count(*) from staging.stg_fx_rates where rate is null") == 0

    gaps = scalar(
        warehouse,
        """
        with expected as (
            select count(*) * (select count(distinct quote_currency) from staging.stg_fx_rates)
                   as n
            from generate_series(
                (select min(rate_date) from staging.stg_fx_rates),
                (select max(rate_date) from staging.stg_fx_rates),
                interval '1 day'
            )
        )
        select (select n from expected) - (select count(*) from staging.stg_fx_rates)
        """,
    )
    assert gaps == 0


def test_fx_includes_the_base_currency_at_par(warehouse) -> None:
    off_par = scalar(
        warehouse,
        "select count(*) from staging.stg_fx_rates "
        "where quote_currency = base_currency and rate <> 1",
    )
    assert off_par == 0


def test_carried_forward_rates_are_flagged(warehouse) -> None:
    """Weekends are filled, and the fill is visible rather than silent."""
    carried = scalar(
        warehouse, "select count(*) from staging.stg_fx_rates where is_carried_forward"
    )
    assert carried > 0
    weekend_unflagged = scalar(
        warehouse,
        """
        select count(*) from staging.stg_fx_rates
        where extract(isodow from rate_date) in (6, 7)
          and quote_currency <> base_currency
          and not is_carried_forward
        """,
    )
    assert weekend_unflagged == 0


def test_every_order_currency_resolves_to_a_rate(warehouse) -> None:
    unresolved = scalar(
        warehouse,
        """
        select count(*) from staging.stg_orders o
        left join staging.stg_fx_rates f
          on f.rate_date = o.order_date and f.quote_currency = o.currency_code
        where f.rate is null
        """,
    )
    assert unresolved == 0


# --- deterministic dedupe ---------------------------------------------------


def test_dedupe_ordering_has_no_ties(warehouse) -> None:
    """Every row in a batch shares one _loaded_at.

    Ordering the dedupe on the timestamp alone is therefore a total tie, and
    which row survives would be whatever the scan happened to yield -- so the
    same input could produce different numbers on different runs.
    _source_row_number breaks the tie.
    """
    for table, key in (
        ("order_lines", "order_line_id"),
        ("orders", "order_id"),
        ("products", "product_id"),
        ("customers", "customer_id"),
    ):
        tied = scalar(
            warehouse,
            f"""
            select count(*) from (
                select {key} from raw.{table}
                group by 1
                having count(*) > count(distinct (_loaded_at, _source_row_number))
            ) t
            """,
        )
        assert tied == 0, f"raw.{table} has rows the dedupe cannot order deterministically"


def test_dedupe_keeps_the_first_occurrence_in_the_file(warehouse) -> None:
    """A replayed duplicate must not override the original record."""
    duplicated = scalar(
        warehouse,
        """
        select count(*) from (
            select order_line_id from raw.order_lines group by 1 having count(*) > 1
        ) d
        """,
    )
    assert duplicated > 0, "expected the injected duplicates to be present"

    kept_earliest = scalar(
        warehouse,
        """
        select count(*)
        from staging.stg_order_lines s
        join (
            select order_line_id, min(_source_row_number) as first_row
            from raw.order_lines group by 1 having count(*) > 1
        ) d on d.order_line_id = s.order_line_id
        join raw.order_lines r
          on r.order_line_id = s.order_line_id
         and r._source_row_number = d.first_row
        """,
    )
    assert kept_earliest == duplicated


def test_source_row_numbers_trace_back_to_the_file(warehouse) -> None:
    """Raw rows stay traceable to their line in the source CSV."""
    low, high, total = warehouse.execute(
        """
        select min(_source_row_number), max(_source_row_number), count(*)
        from raw.order_lines where _source_file = 'order_lines.csv'
        """
    ).fetchone()
    assert low == 1
    assert high == total

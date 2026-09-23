"""Phase 3 checks on the raw loaders.

These run against a throwaway database created by the ``raw_db`` fixture, and
skip when Postgres is unreachable. The FX API is mocked.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import psycopg
import pytest

from ingestion.extract.fx import FrankfurterClient, FxRate
from ingestion.load.loaders import (
    FX_SOURCE,
    FX_TABLE,
    ingest_csvs,
    ingest_fx,
    load_csv_file,
    materialise_customers_as_of,
    new_batch_id,
    resolve_only,
)
from ingestion.load.postgres import (
    METADATA_COLUMNS,
    SchemaMismatchError,
    count_rows,
    normalise_column,
    table_columns,
)

pytestmark = pytest.mark.integration

EXPECTED_RAW_TABLES = {
    "regions",
    "products",
    "product_price_history",
    "customers",
    "customer_changes",
    "orders",
    "order_lines",
    "returns",
}


def connect(settings):
    return psycopg.connect(settings.postgres.dsn)


def raw_counts(settings) -> dict[str, int]:
    with connect(settings) as conn:
        rows = conn.execute(
            """
            select table_name from information_schema.tables
            where table_schema = 'raw'
            """
        ).fetchall()
        return {name: count_rows(conn, name) for (name,) in rows}


# --- CSV loading ------------------------------------------------------------


def test_all_csvs_load_into_raw(raw_db, small_source_dir) -> None:
    result = ingest_csvs(raw_db, source_dir=small_source_dir)
    loaded = {t.table for t in result.tables}
    assert loaded >= EXPECTED_RAW_TABLES
    counts = raw_counts(raw_db)
    assert all(counts[table] > 0 for table in EXPECTED_RAW_TABLES)


def test_row_counts_match_the_source_files(raw_db, small_source_dir) -> None:
    import pandas as pd

    ingest_csvs(raw_db, source_dir=small_source_dir)
    counts = raw_counts(raw_db)
    for table in ("regions", "products", "orders", "order_lines", "returns"):
        expected = len(pd.read_csv(small_source_dir / f"{table}.csv"))
        assert counts[table] == expected, table


def test_every_raw_column_is_text_plus_metadata(raw_db, small_source_dir) -> None:
    ingest_csvs(raw_db, source_dir=small_source_dir)
    with connect(raw_db) as conn:
        columns = table_columns(conn, "raw", "order_lines")
        types = conn.execute(
            """
            select column_name, data_type from information_schema.columns
            where table_schema = 'raw' and table_name = 'order_lines'
            """
        ).fetchall()
    assert columns[-len(METADATA_COLUMNS) :] == list(METADATA_COLUMNS)
    by_name = dict(types)
    assert by_name["_loaded_at"] == "timestamp with time zone"
    assert by_name["_source_row_number"] == "integer"
    source_columns = [c for c in columns if c not in METADATA_COLUMNS]
    assert {by_name[c] for c in source_columns} == {"text"}


def test_metadata_columns_are_populated(raw_db, small_source_dir) -> None:
    result = ingest_csvs(raw_db, source_dir=small_source_dir)
    with connect(raw_db) as conn:
        row = conn.execute(
            """
            select distinct _source_file, _batch_id from raw.orders
            """
        ).fetchall()
    assert len(row) == 1
    source_file, batch_id = row[0]
    assert source_file == "orders.csv"
    assert batch_id == result.batch_id


# --- idempotency ------------------------------------------------------------


def test_rerunning_a_load_leaves_counts_unchanged(raw_db, small_source_dir) -> None:
    ingest_csvs(raw_db, source_dir=small_source_dir)
    first = raw_counts(raw_db)
    ingest_csvs(raw_db, source_dir=small_source_dir)
    assert raw_counts(raw_db) == first


def test_rerunning_replaces_rather_than_appends(raw_db, small_source_dir) -> None:
    ingest_csvs(raw_db, source_dir=small_source_dir)
    second = ingest_csvs(raw_db, source_dir=small_source_dir)
    orders = next(t for t in second.tables if t.table == "orders")
    assert orders.rows_replaced == orders.rows_loaded
    assert orders.total_rows == orders.rows_loaded


def test_a_reload_carries_the_new_batch_id(raw_db, small_source_dir) -> None:
    ingest_csvs(raw_db, source_dir=small_source_dir, batch_id="batch_one")
    ingest_csvs(raw_db, source_dir=small_source_dir, batch_id="batch_two")
    with connect(raw_db) as conn:
        batches = conn.execute("select distinct _batch_id from raw.orders").fetchall()
    assert [b[0] for b in batches] == ["batch_two"]


def test_reloading_one_file_leaves_another_files_rows_alone(raw_db, small_source_dir) -> None:
    """Deleting by _source_file, not truncating, is what allows a delta batch."""
    ingest_csvs(raw_db, source_dir=small_source_dir, include_delta=True)
    before = raw_counts(raw_db)["orders"]

    batch = new_batch_id()
    with connect(raw_db) as conn:
        load_csv_file(conn, small_source_dir / "orders.csv", "orders", batch_id=batch)
        conn.commit()

    assert raw_counts(raw_db)["orders"] == before


# --- late-arriving delta batch ---------------------------------------------


def test_delta_files_append_under_their_own_source_file(raw_db, small_source_dir) -> None:
    import pandas as pd

    ingest_csvs(raw_db, source_dir=small_source_dir, include_delta=True)
    main = len(pd.read_csv(small_source_dir / "orders.csv"))
    late = len(pd.read_csv(small_source_dir / "orders_late.csv"))

    with connect(raw_db) as conn:
        by_file = dict(
            conn.execute("select _source_file, count(*) from raw.orders group by 1").fetchall()
        )
    assert by_file == {"orders.csv": main, "orders_late.csv": late}
    assert raw_counts(raw_db)["orders"] == main + late


def test_delta_is_skipped_unless_requested(raw_db, small_source_dir) -> None:
    ingest_csvs(raw_db, source_dir=small_source_dir, include_delta=False)
    with connect(raw_db) as conn:
        files = conn.execute("select distinct _source_file from raw.orders").fetchall()
    assert [f[0] for f in files] == ["orders.csv"]


# --- as-of customer materialisation ----------------------------------------


def test_as_of_replays_changes_up_to_the_date(small_source_dir) -> None:
    early_header, early = materialise_customers_as_of(small_source_dir, date(2023, 1, 1))
    late_header, late = materialise_customers_as_of(small_source_dir, date(2026, 8, 31))
    assert early_header == late_header
    assert len(early) == len(late), "replaying changes must not add or drop customers"
    assert early != late, "some customer state must differ between the two dates"


def test_as_of_before_any_change_matches_the_signup_state(small_source_dir) -> None:
    import pandas as pd

    signup = pd.read_csv(small_source_dir / "customers.csv", dtype=str, keep_default_na=False)
    _, rows = materialise_customers_as_of(small_source_dir, date(2019, 1, 1))
    assert rows == signup.astype(str).values.tolist()


def test_current_state_applies_every_change(small_source_dir) -> None:
    import pandas as pd

    changes = pd.read_csv(small_source_dir / "customer_changes.csv", dtype=str)
    header, rows = materialise_customers_as_of(small_source_dir, None)
    by_id = {row[header.index("customer_id")]: row for row in rows}

    latest = (
        changes.sort_values(["changed_at", "change_id"])
        .groupby(["customer_id", "field_name"])
        .last()
        .reset_index()
    )
    for row in latest.itertuples(index=False):
        assert by_id[row.customer_id][header.index(row.field_name)] == row.new_value


# --- table filter -----------------------------------------------------------


def test_only_loads_the_named_table(raw_db, small_source_dir) -> None:
    result = ingest_csvs(raw_db, source_dir=small_source_dir, only=["customers"])
    assert {t.table for t in result.tables} == {"customers"}
    counts = raw_counts(raw_db)
    assert counts["customers"] > 0
    # Nothing else was even created, let alone loaded.
    assert not (EXPECTED_RAW_TABLES - {"customers"}) & set(counts)


def test_only_leaves_other_tables_untouched(raw_db, small_source_dir) -> None:
    ingest_csvs(raw_db, source_dir=small_source_dir)
    before = raw_counts(raw_db)
    ingest_csvs(raw_db, source_dir=small_source_dir, only=["customers"], as_of=date(2023, 6, 30))
    after = raw_counts(raw_db)
    for table in EXPECTED_RAW_TABLES - {"customers"}:
        assert after[table] == before[table]
    # The as-of reload replaced the customer state rather than appending to it.
    assert after["customers"] == before["customers"]


def test_only_accepts_several_tables(raw_db, small_source_dir) -> None:
    result = ingest_csvs(raw_db, source_dir=small_source_dir, only=["regions", "products"])
    assert {t.table for t in result.tables} == {"regions", "products"}


def test_unknown_table_in_only_is_rejected() -> None:
    with pytest.raises(ValueError, match="nonesuch"):
        resolve_only(["customers", "nonesuch"])


def test_empty_only_means_load_everything() -> None:
    assert resolve_only(None) is None
    assert resolve_only([]) is None


def test_as_of_load_replaces_the_previous_point_in_time(raw_db, small_source_dir) -> None:
    ingest_csvs(raw_db, source_dir=small_source_dir, as_of=date(2023, 1, 1))
    early = raw_counts(raw_db)["customers"]
    ingest_csvs(raw_db, source_dir=small_source_dir, as_of=date(2026, 8, 31))
    assert raw_counts(raw_db)["customers"] == early


# --- FX loading -------------------------------------------------------------


def fake_fx_client() -> FrankfurterClient:
    payload = {
        "base": "USD",
        "rates": {
            "2023-01-02": {"CAD": 1.3579, "EUR": 0.93607},
            "2023-01-03": {"CAD": 1.3669, "EUR": 0.94832},
        },
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
    return FrankfurterClient(
        "https://fx.test/v1",
        "USD",
        ["CAD", "EUR"],
        client=httpx.Client(transport=transport),
    )


def test_fx_rates_load_into_raw(raw_db) -> None:
    with fake_fx_client() as client:
        result = ingest_fx(raw_db, start=date(2023, 1, 1), end=date(2023, 1, 3), client=client)
    assert result.tables[0].rows_loaded == 4
    with connect(raw_db) as conn:
        rows = conn.execute(
            "select rate_date, quote_currency, rate, _source_file from raw.fx_rates "
            "order by rate_date, quote_currency"
        ).fetchall()
    assert rows[0] == ("2023-01-02", "CAD", "1.3579", FX_SOURCE)


def test_rerunning_fx_leaves_counts_unchanged(raw_db) -> None:
    for _ in range(2):
        with fake_fx_client() as client:
            ingest_fx(raw_db, start=date(2023, 1, 1), end=date(2023, 1, 3), client=client)
    assert raw_counts(raw_db)[FX_TABLE] == 4


# --- audit.load_log ---------------------------------------------------------


def test_audit_log_records_every_table(raw_db, small_source_dir) -> None:
    result = ingest_csvs(raw_db, source_dir=small_source_dir)
    with connect(raw_db) as conn:
        rows = conn.execute(
            """
            select table_name, row_count, status, duration_seconds
            from audit.load_log where batch_id = %s
            """,
            [result.batch_id],
        ).fetchall()
    logged = {name: (count, status) for name, count, status, _ in rows}
    assert set(logged) >= EXPECTED_RAW_TABLES
    assert all(status == "success" for _, status in logged.values())
    assert all(duration is not None and duration >= 0 for *_, duration in rows)


def test_audit_log_row_counts_match_the_tables(raw_db, small_source_dir) -> None:
    result = ingest_csvs(raw_db, source_dir=small_source_dir)
    counts = raw_counts(raw_db)
    with connect(raw_db) as conn:
        rows = conn.execute(
            "select table_name, row_count from audit.load_log where batch_id = %s",
            [result.batch_id],
        ).fetchall()
    for table_name, row_count in rows:
        assert row_count == counts[table_name], table_name


def test_a_failed_load_is_recorded_and_raises(raw_db, small_source_dir, tmp_path) -> None:
    """The audit connection is separate so the failure survives the rollback."""
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "regions.csv").write_text(
        "territory_id,sales_territory\nT-US-W,US West\n", encoding="utf-8"
    )
    ingest_csvs(raw_db, source_dir=broken)

    # Same table, a different header: the raw table no longer matches.
    (broken / "regions.csv").write_text(
        "territory_id,different_column\nT-US-W,US West\n", encoding="utf-8"
    )
    with pytest.raises(SchemaMismatchError):
        ingest_csvs(raw_db, source_dir=broken)

    with connect(raw_db) as conn:
        rows = conn.execute(
            "select status, error_message from audit.load_log "
            "where table_name = 'regions' order by load_id desc limit 1"
        ).fetchall()
    assert rows[0][0] == "failed"
    assert "SchemaMismatchError" in rows[0][1]


def test_failed_load_leaves_the_previous_rows_intact(raw_db, tmp_path) -> None:
    good = tmp_path / "good"
    good.mkdir()
    (good / "regions.csv").write_text(
        "territory_id,sales_territory\nT-US-W,US West\n", encoding="utf-8"
    )
    ingest_csvs(raw_db, source_dir=good)
    before = raw_counts(raw_db)["regions"]

    (good / "regions.csv").write_text("territory_id,other\nT-US-W,US West\n", encoding="utf-8")
    with pytest.raises(SchemaMismatchError):
        ingest_csvs(raw_db, source_dir=good)
    assert raw_counts(raw_db)["regions"] == before


# --- helpers ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_name", "expected"),
    [
        ("order_id", "order_id"),
        ("Order ID", "order_id"),
        ("  net_amount_local  ", "net_amount_local"),
        ("2023_total", "c_2023_total"),
    ],
)
def test_column_names_are_normalised(raw_name: str, expected: str) -> None:
    assert normalise_column(raw_name) == expected


def test_batch_ids_are_timestamped_and_sortable() -> None:
    early = new_batch_id(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    later = new_batch_id(datetime(2026, 1, 2, 3, 4, 6, tzinfo=UTC))
    assert early == "batch_20260102T030405Z"
    assert early < later


def test_fx_rate_row_is_text() -> None:
    rate = FxRate(date(2023, 1, 2), "USD", "CAD", 1.3579)
    assert rate.as_row() == ("2023-01-02", "USD", "CAD", "1.3579")


def test_source_row_numbers_are_dense_and_one_based(raw_db, small_source_dir) -> None:
    """The dedupe tiebreaker is only meaningful if the numbering is complete."""
    ingest_csvs(raw_db, source_dir=small_source_dir)
    with connect(raw_db) as conn:
        low, high, total, distinct = conn.execute(
            """
            select min(_source_row_number), max(_source_row_number),
                   count(*), count(distinct _source_row_number)
            from raw.order_lines where _source_file = 'orders_late.csv'
                or _source_file = 'order_lines.csv'
            """
        ).fetchone()
    assert low == 1
    assert high == total == distinct


def test_row_numbers_restart_per_source_file(raw_db, small_source_dir) -> None:
    ingest_csvs(raw_db, source_dir=small_source_dir, include_delta=True)
    with connect(raw_db) as conn:
        rows = conn.execute(
            """
            select _source_file, min(_source_row_number), max(_source_row_number), count(*)
            from raw.orders group by 1 order by 1
            """
        ).fetchall()
    assert len(rows) == 2
    for _, low, high, total in rows:
        assert low == 1 and high == total


def test_audit_durations_are_never_negative(raw_db, small_source_dir) -> None:
    """started_at and the end time must come from one clock.

    The host and the Postgres container drift by a few milliseconds. Taking
    started_at from Python and the end time from the server recorded a negative
    duration for any table that loaded faster than the skew -- which the small
    reference tables routinely do.
    """
    result = ingest_csvs(raw_db, source_dir=small_source_dir)
    with connect(raw_db) as conn:
        rows = conn.execute(
            """
            select table_name, duration_seconds, started_at, finished_at
            from audit.load_log where batch_id = %s
            """,
            [result.batch_id],
        ).fetchall()

    assert rows
    for table_name, duration, started_at, finished_at in rows:
        assert duration is not None, table_name
        assert duration >= 0, f"{table_name} recorded a negative duration: {duration}"
        assert finished_at >= started_at, table_name

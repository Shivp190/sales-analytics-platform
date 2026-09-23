"""Loading CSVs and FX rates into the ``raw`` schema.

Every load is idempotent: rows previously loaded from the same ``_source_file``
are deleted before the new copy, inside one transaction. Rerunning a load
therefore leaves row counts unchanged, and reloading one file never disturbs
another file's rows in the same table.
"""

from __future__ import annotations

import csv
import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import psycopg

from ingestion.config import Settings
from ingestion.extract.fx import FrankfurterClient, FxRate
from ingestion.load.audit import LoadLog
from ingestion.load.postgres import (
    copy_rows,
    count_rows,
    delete_source_file_rows,
    ensure_raw_table,
    normalise_column,
)

logger = logging.getLogger(__name__)

FX_TABLE = "fx_rates"
FX_COLUMNS = ["rate_date", "base_currency", "quote_currency", "rate"]
FX_SOURCE = "frankfurter_api"

CUSTOMERS_TABLE = "customers"
CUSTOMER_CHANGES_FILE = "customer_changes.csv"

# Files the CSV loader picks up, in dependency order. Late-arriving delta files
# append into the same raw table as their main file, under their own
# _source_file, so the two coexist without either clobbering the other.
CSV_TABLE_FILES: dict[str, str] = {
    "regions": "regions.csv",
    "products": "products.csv",
    "product_price_history": "product_price_history.csv",
    "customers": "customers.csv",
    "customer_changes": "customer_changes.csv",
    "orders": "orders.csv",
    "order_lines": "order_lines.csv",
    "returns": "returns.csv",
}

DELTA_TABLE_FILES: dict[str, str] = {
    "orders": "orders_late.csv",
    "order_lines": "order_lines_late.csv",
}


@dataclass
class TableLoadResult:
    table: str
    source_file: str
    rows_loaded: int
    rows_replaced: int
    total_rows: int


@dataclass
class BatchResult:
    batch_id: str
    tables: list[TableLoadResult]

    @property
    def total_rows_loaded(self) -> int:
        return sum(t.rows_loaded for t in self.tables)


def new_batch_id(now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return f"batch_{stamp}"


def _read_header_and_rows(path: Path) -> tuple[list[str], Iterator[list[str]]]:
    handle = path.open("r", encoding="utf-8", newline="")
    reader = csv.reader(handle)
    try:
        header = next(reader)
    except StopIteration as exc:
        handle.close()
        raise ValueError(f"{path} is empty") from exc

    def rows() -> Iterator[list[str]]:
        try:
            yield from reader
        finally:
            handle.close()

    return [normalise_column(c) for c in header], rows()


def load_csv_file(
    conn: psycopg.Connection,
    path: Path,
    table: str,
    *,
    batch_id: str,
    source_file: str | None = None,
    loaded_at: datetime | None = None,
) -> TableLoadResult:
    """Load one CSV into ``raw.<table>``, replacing any prior load of that file."""
    source = source_file or path.name
    columns, rows = _read_header_and_rows(path)
    ensure_raw_table(conn, table, columns)
    replaced = delete_source_file_rows(conn, table, source)
    written = copy_rows(
        conn,
        table,
        columns,
        rows,
        loaded_at=loaded_at or datetime.now(UTC),
        source_file=source,
        batch_id=batch_id,
    )
    return TableLoadResult(
        table=table,
        source_file=source,
        rows_loaded=written,
        rows_replaced=replaced,
        total_rows=count_rows(conn, table),
    )


def materialise_customers_as_of(
    source_dir: Path, as_of: date | None
) -> tuple[list[str], list[list[str]]]:
    """Customer state on a given date: signup rows plus changes up to that date.

    ``customers.csv`` holds state as at signup and ``customer_changes.csv`` is a
    forward change log, so replaying it is how Phase 5 walks the timeline and
    lets ``dbt snapshot`` build real SCD2 history. With no date, this returns
    current state.
    """
    customers = pd.read_csv(source_dir / "customers.csv", dtype=str, keep_default_na=False)
    changes_path = source_dir / CUSTOMER_CHANGES_FILE
    if not changes_path.exists():
        return list(customers.columns), customers.astype(str).values.tolist()

    changes = pd.read_csv(changes_path, dtype=str, keep_default_na=False)
    if as_of is not None:
        changes = changes.loc[changes["changed_at"] <= as_of.isoformat()]
    # Apply in chronological order so the last change for a field wins.
    changes = changes.sort_values(["changed_at", "change_id"], kind="stable")

    indexed = customers.set_index("customer_id")
    for row in changes.itertuples(index=False):
        if row.customer_id in indexed.index and row.field_name in indexed.columns:
            indexed.loc[row.customer_id, row.field_name] = row.new_value

    materialised = indexed.reset_index()[list(customers.columns)]
    return list(materialised.columns), materialised.astype(str).values.tolist()


def load_customers_as_of(
    conn: psycopg.Connection,
    source_dir: Path,
    *,
    batch_id: str,
    as_of: date | None = None,
    loaded_at: datetime | None = None,
) -> TableLoadResult:
    """Load materialised customer state into ``raw.customers``."""
    header, rows = materialise_customers_as_of(source_dir, as_of)
    columns = [normalise_column(c) for c in header]
    ensure_raw_table(conn, CUSTOMERS_TABLE, columns)
    # One _source_file for every as-of load, so each replaces the last and the
    # table always holds exactly one point-in-time state.
    replaced = delete_source_file_rows(conn, CUSTOMERS_TABLE, "customers.csv")
    written = copy_rows(
        conn,
        CUSTOMERS_TABLE,
        columns,
        rows,
        loaded_at=loaded_at or datetime.now(UTC),
        source_file="customers.csv",
        batch_id=batch_id,
    )
    return TableLoadResult(
        table=CUSTOMERS_TABLE,
        source_file="customers.csv",
        rows_loaded=written,
        rows_replaced=replaced,
        total_rows=count_rows(conn, CUSTOMERS_TABLE),
    )


def load_fx_rates(
    conn: psycopg.Connection,
    rates: list[FxRate],
    *,
    batch_id: str,
    loaded_at: datetime | None = None,
) -> TableLoadResult:
    """Load FX rates into ``raw.fx_rates``, replacing the previous extract."""
    ensure_raw_table(conn, FX_TABLE, FX_COLUMNS)
    replaced = delete_source_file_rows(conn, FX_TABLE, FX_SOURCE)
    written = copy_rows(
        conn,
        FX_TABLE,
        FX_COLUMNS,
        (rate.as_row() for rate in rates),
        loaded_at=loaded_at or datetime.now(UTC),
        source_file=FX_SOURCE,
        batch_id=batch_id,
    )
    return TableLoadResult(
        table=FX_TABLE,
        source_file=FX_SOURCE,
        rows_loaded=written,
        rows_replaced=replaced,
        total_rows=count_rows(conn, FX_TABLE),
    )


def resolve_only(only: Iterable[str] | None) -> set[str] | None:
    """Validate a table filter, or None for "load everything"."""
    if only is None:
        return None
    requested = {name.strip().lower() for name in only if name.strip()}
    if not requested:
        return None
    unknown = sorted(requested - set(CSV_TABLE_FILES))
    if unknown:
        known = ", ".join(CSV_TABLE_FILES)
        raise ValueError(f"unknown table(s) {unknown}; choose from: {known}")
    return requested


def discover_csv_files(
    source_dir: Path, *, include_delta: bool, only: set[str] | None = None
) -> list[tuple[str, Path]]:
    """(table, path) pairs present on disk, in load order.

    ``only`` restricts the load to named tables. The replay loop uses it to
    reload just ``customers`` per as-of step instead of the whole dataset.
    """
    found: list[tuple[str, Path]] = []
    for table, filename in CSV_TABLE_FILES.items():
        if only is not None and table not in only:
            continue
        path = source_dir / filename
        if path.exists():
            found.append((table, path))
        else:
            logger.warning("skipping %s: %s not found", table, path)
    if include_delta:
        for table, filename in DELTA_TABLE_FILES.items():
            if only is not None and table not in only:
                continue
            path = source_dir / filename
            if path.exists():
                found.append((table, path))
    return found


def ingest_csvs(
    settings: Settings,
    *,
    batch_id: str | None = None,
    source_dir: Path | None = None,
    as_of: date | None = None,
    include_delta: bool = False,
    only: Iterable[str] | None = None,
) -> BatchResult:
    """Load the generated CSVs into ``raw``, or just the tables named in ``only``."""
    source = source_dir or settings.raw_data_dir
    batch = batch_id or new_batch_id()
    selected = resolve_only(only)
    results: list[TableLoadResult] = []

    with LoadLog(settings.postgres) as load_log:
        for table, path in discover_csv_files(source, include_delta=include_delta, only=selected):
            # raw.customers is built from the change log, not copied verbatim.
            if path.name == "customers.csv":
                continue
            with (
                psycopg.connect(settings.postgres.dsn) as conn,
                load_log.record(batch, table, path.name) as record,
            ):
                result = load_csv_file(conn, path, table, batch_id=batch)
                record["row_count"] = result.rows_loaded
            results.append(result)
            logger.info(
                "loaded %-22s %8d rows from %s (replaced %d)",
                table,
                result.rows_loaded,
                result.source_file,
                result.rows_replaced,
            )

        load_customers = selected is None or CUSTOMERS_TABLE in selected
        if load_customers and (source / "customers.csv").exists():
            with (
                psycopg.connect(settings.postgres.dsn) as conn,
                load_log.record(batch, CUSTOMERS_TABLE, "customers.csv") as record,
            ):
                result = load_customers_as_of(conn, source, batch_id=batch, as_of=as_of)
                record["row_count"] = result.rows_loaded
            results.append(result)
            logger.info(
                "loaded %-22s %8d rows as of %s",
                CUSTOMERS_TABLE,
                result.rows_loaded,
                as_of.isoformat() if as_of else "current",
            )

    return BatchResult(batch_id=batch, tables=results)


def ingest_fx(
    settings: Settings,
    *,
    batch_id: str | None = None,
    start: date,
    end: date,
    client: FrankfurterClient | None = None,
) -> BatchResult:
    """Fetch and load FX rates for a date range."""
    batch = batch_id or new_batch_id()
    owned = client is None
    fx_client = client or FrankfurterClient(
        settings.fx_api_base_url,
        settings.fx_base_currency,
        list(settings.fx_quote_currencies),
    )
    try:
        with (
            LoadLog(settings.postgres) as load_log,
            psycopg.connect(settings.postgres.dsn) as conn,
            load_log.record(batch, FX_TABLE, FX_SOURCE) as record,
        ):
            rates = fx_client.fetch_range(start, end)
            result = load_fx_rates(conn, rates, batch_id=batch)
            record["row_count"] = result.rows_loaded
    finally:
        if owned:
            fx_client.close()

    logger.info(
        "loaded %-22s %8d rates (replaced %d)", FX_TABLE, result.rows_loaded, result.rows_replaced
    )
    return BatchResult(batch_id=batch, tables=[result])

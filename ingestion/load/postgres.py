"""Raw-layer table management.

Raw tables mirror their source exactly: every column is ``text``, nothing is
cast, nothing is cleaned. Three metadata columns are appended so any row can be
traced back to the file and batch that produced it.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

import psycopg
from psycopg import sql

logger = logging.getLogger(__name__)

RAW_SCHEMA = "raw"
AUDIT_SCHEMA = "audit"

LOADED_AT = "_loaded_at"
SOURCE_FILE = "_source_file"
BATCH_ID = "_batch_id"
# Position of the row within its source file, 1-based. Every row in a batch
# shares one _loaded_at, so without this a dedupe ordered on the timestamp
# alone is a total tie and picks a surviving row arbitrarily -- meaning the
# same input could produce different numbers on different runs.
SOURCE_ROW_NUMBER = "_source_row_number"
METADATA_COLUMNS = (LOADED_AT, SOURCE_FILE, BATCH_ID, SOURCE_ROW_NUMBER)

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")


class SchemaMismatchError(RuntimeError):
    """The existing raw table does not match the source file's header."""


def normalise_column(name: str) -> str:
    """Source header -> a safe lowercase identifier."""
    cleaned = re.sub(r"[^0-9a-zA-Z_]+", "_", name.strip()).strip("_").lower()
    if not cleaned:
        raise ValueError(f"column name {name!r} normalises to nothing")
    if cleaned[0].isdigit():
        cleaned = f"c_{cleaned}"
    return cleaned


def validate_identifier(name: str) -> str:
    if not _IDENTIFIER.match(name):
        raise ValueError(f"unsafe identifier: {name!r}")
    return name


def table_columns(conn: psycopg.Connection, schema: str, table: str) -> list[str]:
    rows = conn.execute(
        """
        select column_name
        from information_schema.columns
        where table_schema = %s and table_name = %s
        order by ordinal_position
        """,
        [schema, table],
    ).fetchall()
    return [row[0] for row in rows]


def ensure_raw_table(
    conn: psycopg.Connection, table: str, columns: list[str], *, schema: str = RAW_SCHEMA
) -> None:
    """Create the raw table if absent; verify it matches the header if present."""
    validate_identifier(table)
    for column in columns:
        validate_identifier(column)

    existing = table_columns(conn, schema, table)
    if existing:
        expected = [*columns, *METADATA_COLUMNS]
        if existing != expected:
            raise SchemaMismatchError(
                f"{schema}.{table} has columns {existing} but the source file implies "
                f"{expected}. Drop the table (or `make db-reset`) and reload."
            )
        return

    column_defs = [sql.SQL("{} text").format(sql.Identifier(column)) for column in columns]
    column_defs += [
        sql.SQL("{} timestamptz not null").format(sql.Identifier(LOADED_AT)),
        sql.SQL("{} text not null").format(sql.Identifier(SOURCE_FILE)),
        sql.SQL("{} text not null").format(sql.Identifier(BATCH_ID)),
        sql.SQL("{} integer not null").format(sql.Identifier(SOURCE_ROW_NUMBER)),
    ]
    conn.execute(
        sql.SQL("create table {}.{} ({})").format(
            sql.Identifier(schema), sql.Identifier(table), sql.SQL(", ").join(column_defs)
        )
    )
    conn.execute(
        sql.SQL("create index on {}.{} ({})").format(
            sql.Identifier(schema), sql.Identifier(table), sql.Identifier(SOURCE_FILE)
        )
    )
    logger.info("created %s.%s with %d source columns", schema, table, len(columns))


def delete_source_file_rows(
    conn: psycopg.Connection, table: str, source_file: str, *, schema: str = RAW_SCHEMA
) -> int:
    """Remove a previous load of the same file — this is what makes loads idempotent.

    Scoping the delete to ``_source_file`` rather than truncating means a table
    can hold several files (orders plus a late-arriving delta) while reloading
    any one of them stays safe.
    """
    cursor = conn.execute(
        sql.SQL("delete from {}.{} where {} = %s").format(
            sql.Identifier(schema), sql.Identifier(table), sql.Identifier(SOURCE_FILE)
        ),
        [source_file],
    )
    return cursor.rowcount or 0


def copy_rows(
    conn: psycopg.Connection,
    table: str,
    columns: list[str],
    rows: object,
    *,
    loaded_at: datetime,
    source_file: str,
    batch_id: str,
    schema: str = RAW_SCHEMA,
) -> int:
    """Stream rows into the raw table, appending the metadata columns."""
    all_columns = [*columns, *METADATA_COLUMNS]
    statement = sql.SQL("copy {}.{} ({}) from stdin").format(
        sql.Identifier(schema),
        sql.Identifier(table),
        sql.SQL(", ").join(sql.Identifier(c) for c in all_columns),
    )

    written = 0
    with conn.cursor() as cursor, cursor.copy(statement) as copy:
        for row_number, row in enumerate(rows, start=1):  # type: ignore[call-overload]
            copy.write_row([*row, loaded_at, source_file, batch_id, row_number])
            written = row_number
    return written


def count_rows(conn: psycopg.Connection, table: str, *, schema: str = RAW_SCHEMA) -> int:
    row = conn.execute(
        sql.SQL("select count(*) from {}.{}").format(sql.Identifier(schema), sql.Identifier(table))
    ).fetchone()
    return int(row[0]) if row else 0

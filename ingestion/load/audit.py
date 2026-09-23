"""``audit.load_log``: one row per table loaded, per batch.

The audit connection is deliberately separate and autocommitting. A load that
fails rolls its data transaction back, and the record of that failure must
survive the rollback — otherwise the only loads ever logged would be the
successful ones.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg

from ingestion.config import PostgresSettings

logger = logging.getLogger(__name__)

CREATE_LOAD_LOG = """
create table if not exists audit.load_log (
    load_id       bigserial primary key,
    batch_id      text        not null,
    table_name    text        not null,
    source_file   text,
    row_count     integer,
    status        text        not null check (status in ('started', 'success', 'failed')),
    started_at    timestamptz not null,
    finished_at   timestamptz,
    duration_seconds numeric(10, 3),
    error_message text
);
comment on table audit.load_log is
    'One row per table loaded per batch: counts, status, duration, and any error.';
create index if not exists load_log_batch_idx on audit.load_log (batch_id);
create index if not exists load_log_table_idx on audit.load_log (table_name, started_at desc);
"""


class LoadLog:
    """Writes load outcomes on a connection of its own."""

    def __init__(self, settings: PostgresSettings) -> None:
        self._conn = psycopg.connect(settings.dsn, autocommit=True)
        self._conn.execute(CREATE_LOAD_LOG)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> LoadLog:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def start(self, batch_id: str, table_name: str, source_file: str | None) -> int:
        # started_at and the duration must come from the same clock. Taking
        # started_at from Python and the end time from the server mixes the host
        # and container clocks, which drift by a few milliseconds -- enough to
        # record a negative duration for a table that loads faster than the skew.
        row = self._conn.execute(
            """
            insert into audit.load_log (batch_id, table_name, source_file, status, started_at)
            values (%s, %s, %s, 'started', clock_timestamp())
            returning load_id
            """,
            [batch_id, table_name, source_file],
        ).fetchone()
        return int(row[0])

    def finish(
        self,
        load_id: int,
        *,
        status: str,
        row_count: int | None = None,
        error_message: str | None = None,
    ) -> None:
        self._conn.execute(
            """
            update audit.load_log
            set status = %s,
                row_count = %s,
                error_message = %s,
                finished_at = clock_timestamp(),
                duration_seconds = round(
                    extract(epoch from (clock_timestamp() - started_at))::numeric, 3
                )
            where load_id = %s
            """,
            [status, row_count, error_message, load_id],
        )

    @contextmanager
    def record(
        self, batch_id: str, table_name: str, source_file: str | None
    ) -> Iterator[dict[str, int]]:
        """Log a load, marking it failed and re-raising if the body throws."""
        load_id = self.start(batch_id, table_name, source_file)
        result = {"row_count": 0}
        try:
            yield result
        except Exception as exc:
            self.finish(load_id, status="failed", error_message=f"{type(exc).__name__}: {exc}")
            logger.exception("load failed for %s (batch %s)", table_name, batch_id)
            raise
        self.finish(load_id, status="success", row_count=result["row_count"])

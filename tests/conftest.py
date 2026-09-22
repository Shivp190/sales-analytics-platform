"""Shared pytest fixtures."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest

from ingestion.config import PostgresSettings, Settings


def _connect_or_skip(settings: PostgresSettings) -> psycopg.Connection:
    try:
        return psycopg.connect(settings.dsn, connect_timeout=3)
    except psycopg.OperationalError as exc:  # pragma: no cover - environment dependent
        pytest.skip(
            f"Postgres unavailable at {settings.host}:{settings.port} ({exc}). Run `make up`."
        )


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings.from_env()


@pytest.fixture(scope="session")
def owner_conn(settings: Settings) -> Iterator[psycopg.Connection]:
    """Connection as the owning role used by ingestion and dbt."""
    conn = _connect_or_skip(settings.postgres)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture(scope="session")
def bi_reader_conn(settings: Settings) -> Iterator[psycopg.Connection]:
    """Connection as the read-only role Power BI uses."""
    conn = _connect_or_skip(settings.bi_reader_postgres)
    try:
        yield conn
    finally:
        conn.close()

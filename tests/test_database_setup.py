"""Phase 1 checks: the container's init scripts produced the expected schemas,
role, and privileges. Skipped when Postgres is not running.
"""

from __future__ import annotations

import psycopg
import pytest

from ingestion.config import Settings

pytestmark = pytest.mark.integration

EXPECTED_SCHEMAS = {"raw", "staging", "intermediate", "marts", "kpi", "audit"}
BI_READABLE_SCHEMAS = {"marts", "kpi"}


def test_all_warehouse_schemas_exist(owner_conn: psycopg.Connection) -> None:
    rows = owner_conn.execute(
        "select nspname from pg_namespace where nspname = any(%s)",
        [sorted(EXPECTED_SCHEMAS)],
    ).fetchall()
    assert {row[0] for row in rows} == EXPECTED_SCHEMAS


def test_every_schema_is_documented(owner_conn: psycopg.Connection) -> None:
    rows = owner_conn.execute(
        """
        select nspname, obj_description(oid, 'pg_namespace')
        from pg_namespace
        where nspname = any(%s)
        """,
        [sorted(EXPECTED_SCHEMAS)],
    ).fetchall()
    undocumented = [name for name, comment in rows if not comment]
    assert undocumented == []


def test_bi_reader_is_an_unprivileged_login_role(
    owner_conn: psycopg.Connection, settings: Settings
) -> None:
    row = owner_conn.execute(
        """
        select rolcanlogin, rolsuper, rolcreatedb, rolcreaterole
        from pg_roles
        where rolname = %s
        """,
        [settings.bi_reader_user],
    ).fetchone()
    assert row is not None, f"role {settings.bi_reader_user!r} does not exist"
    can_login, is_super, can_create_db, can_create_role = row
    assert can_login is True
    assert (is_super, can_create_db, can_create_role) == (False, False, False)


def test_bi_reader_sees_only_marts_and_kpi(
    owner_conn: psycopg.Connection, settings: Settings
) -> None:
    rows = owner_conn.execute(
        """
        select nspname,
               has_schema_privilege(%s, nspname, 'usage'),
               has_schema_privilege(%s, nspname, 'create')
        from pg_namespace
        where nspname = any(%s)
        """,
        [settings.bi_reader_user, settings.bi_reader_user, sorted(EXPECTED_SCHEMAS)],
    ).fetchall()
    usable = {name for name, can_use, _ in rows if can_use}
    creatable = {name for name, _, can_create in rows if can_create}
    assert usable == BI_READABLE_SCHEMAS
    assert creatable == set()


def test_bi_reader_has_default_select_on_future_tables(
    owner_conn: psycopg.Connection, settings: Settings
) -> None:
    rows = owner_conn.execute(
        """
        select n.nspname, d.defaclacl::text[]
        from pg_default_acl d
        join pg_namespace n on n.oid = d.defaclnamespace
        """
    ).fetchall()
    granted = {
        schema
        for schema, acl in rows
        if any(entry.startswith(f"{settings.bi_reader_user}=r") for entry in acl)
    }
    assert granted == BI_READABLE_SCHEMAS


def test_bi_reader_cannot_write(bi_reader_conn: psycopg.Connection) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        bi_reader_conn.execute("create table marts.should_not_exist (id int)")
    bi_reader_conn.rollback()

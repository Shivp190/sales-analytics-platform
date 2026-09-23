"""Phase 8 checks: dbt's artifacts become queryable data-quality history.

The parsing is unit-tested against hand-built artifacts rather than whatever dbt
last wrote, so a change in dbt's output shape fails here with a clear message
instead of silently producing empty columns. The loading is checked against a
throwaway database.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest

from ingestion.quality import (
    DqResult,
    load_dq_results,
    parse_run_results,
    parse_sources,
)

INVOCATION = "11111111-2222-3333-4444-555555555555"
GENERATED_AT = "2026-09-23T12:00:00.000000Z"


def write_artifacts(directory: Path, *, run_results: dict, manifest: dict) -> None:
    (directory / "run_results.json").write_text(json.dumps(run_results), encoding="utf-8")
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


@pytest.fixture
def artifacts(tmp_path: Path) -> Path:
    """A minimal but realistic pair of dbt artifacts.

    Three nodes covering the shapes that matter: a generic test attached to a
    column, a singular test that names no column, and a model run.
    """
    manifest = {
        "nodes": {
            "test.p.not_null_stg_customers_email.abc": {
                "name": "not_null_stg_customers_email",
                "resource_type": "test",
                "column_name": "email",
                "attached_node": "model.p.stg_customers",
                "config": {"severity": "warn"},
                "test_metadata": {"name": "not_null"},
                "depends_on": {"nodes": ["model.p.stg_customers"]},
            },
            "test.p.assert_fact_sales_reconciles.def": {
                "name": "assert_fact_sales_reconciles",
                "resource_type": "test",
                "column_name": None,
                "config": {"severity": "ERROR"},
                "test_metadata": None,
                "depends_on": {"nodes": ["model.p.stg_orders", "model.p.fact_sales"]},
            },
            "model.p.fact_sales": {
                "name": "fact_sales",
                "resource_type": "model",
                "config": {"severity": None},
                "depends_on": {"nodes": []},
            },
        },
        "sources": {},
    }
    run_results = {
        "metadata": {"invocation_id": INVOCATION, "generated_at": GENERATED_AT},
        "args": {"which": "build"},
        "results": [
            {
                "unique_id": "test.p.not_null_stg_customers_email.abc",
                "status": "warn",
                "failures": 120,
                "execution_time": 0.0321,
                "message": "Got 120 results",
            },
            {
                "unique_id": "test.p.assert_fact_sales_reconciles.def",
                "status": "fail",
                "failures": 1,
                "execution_time": 0.5,
                "message": "Got 1 result",
            },
            {
                "unique_id": "model.p.fact_sales",
                "status": "success",
                "failures": None,
                "execution_time": 2.1,
                "message": "SELECT 177821",
            },
        ],
    }
    write_artifacts(tmp_path, run_results=run_results, manifest=manifest)
    return tmp_path


# --- parsing ----------------------------------------------------------------


def test_every_result_is_parsed(artifacts: Path) -> None:
    results = parse_run_results(artifacts)
    assert len(results) == 3
    assert {r.status for r in results} == {"warn", "fail", "success"}


def test_generic_test_carries_its_column_and_model(artifacts: Path) -> None:
    """The enrichment run_results cannot provide on its own."""
    result = next(r for r in parse_run_results(artifacts) if r.status == "warn")
    assert result.test_type == "not_null"
    assert result.column_name == "email"
    assert result.model_name == "stg_customers"
    assert result.severity == "warn"
    assert result.failures == 120


def test_singular_test_resolves_its_subject_from_dependencies(artifacts: Path) -> None:
    """No attached_node, so the last model it depends on is the subject."""
    result = next(r for r in parse_run_results(artifacts) if r.status == "fail")
    assert result.test_type == "singular"
    assert result.model_name == "fact_sales"
    assert result.column_name is None
    assert result.severity == "ERROR"


def test_model_runs_are_recorded_too(artifacts: Path) -> None:
    result = next(r for r in parse_run_results(artifacts) if r.resource_type == "model")
    assert result.node_name == "fact_sales"
    assert result.test_type is None
    assert result.execution_time_seconds == 2.1


def test_failures_are_distinguished_from_warnings(artifacts: Path) -> None:
    """A warn is a finding; a fail is a broken build. dq-publish reports on this."""
    results = parse_run_results(artifacts)
    failing = [r for r in results if r.is_failure]
    assert [r.status for r in failing] == ["fail"]


def test_the_command_is_recorded(artifacts: Path) -> None:
    """So a freshness row and a build row can be told apart in SQL."""
    assert {r.command for r in parse_run_results(artifacts)} == {"build"}


def test_trailing_z_timestamps_are_parsed(artifacts: Path) -> None:
    result = parse_run_results(artifacts)[0]
    assert result.generated_at == datetime(2026, 9, 23, 12, 0, tzinfo=UTC)


def test_missing_artifacts_say_what_to_run(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="Run dbt first"):
        parse_run_results(tmp_path)


# --- freshness --------------------------------------------------------------


def test_freshness_results_carry_age_and_thresholds(tmp_path: Path) -> None:
    manifest = {
        "nodes": {},
        "sources": {
            "source.p.raw.orders": {
                "name": "orders",
                "resource_type": "source",
                "loaded_at_field": "_loaded_at",
                "config": {},
            }
        },
    }
    sources = {
        "metadata": {"invocation_id": INVOCATION, "generated_at": GENERATED_AT},
        "results": [
            {
                "unique_id": "source.p.raw.orders",
                "status": "pass",
                "max_loaded_at": "2026-09-23T11:58:00+00:00",
                "max_loaded_at_time_ago_in_s": 120.4,
                "execution_time": 0.03,
                "criteria": {
                    "warn_after": {"count": 24, "period": "hour"},
                    "error_after": {"count": 7, "period": "day"},
                },
            }
        ],
    }
    (tmp_path / "sources.json").write_text(json.dumps(sources), encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    result = parse_sources(tmp_path)[0]
    assert result.test_type == "freshness"
    assert result.command == "source freshness"
    assert result.column_name == "_loaded_at"
    assert result.severity == "ERROR"
    assert "age=120s" in result.message
    assert "warn_after=24h" in result.message
    assert "error_after=7d" in result.message


# --- loading ----------------------------------------------------------------


def sample_result(**overrides) -> DqResult:
    defaults = {
        "invocation_id": INVOCATION,
        "generated_at": datetime(2026, 9, 23, 12, 0, tzinfo=UTC),
        "command": "build",
        "unique_id": "test.p.some_test.abc",
        "resource_type": "test",
        "node_name": "some_test",
        "test_type": "not_null",
        "model_name": "fact_sales",
        "column_name": "quantity",
        "status": "pass",
        "severity": "ERROR",
        "failures": 0,
        "execution_time_seconds": 0.1,
        "message": None,
    }
    return DqResult(**{**defaults, **overrides})


@pytest.fixture
def audit_db(test_database):
    """Reset audit.dq_results before each test, for independence.

    test_database is session-scoped, so without this the append test would count
    rows left behind by whichever tests ran before it.
    """
    with psycopg.connect(test_database.postgres.dsn, autocommit=True) as conn:
        conn.execute("drop table if exists audit.dq_results")
    return test_database


@pytest.mark.integration
def test_results_land_in_audit_dq_results(audit_db) -> None:
    test_database = audit_db
    written = load_dq_results(test_database.postgres, [sample_result()])
    assert written == 1

    with psycopg.connect(test_database.postgres.dsn) as conn:
        row = conn.execute(
            """
            select unique_id, node_name, model_name, column_name, status, severity, failures
            from audit.dq_results
            """
        ).fetchone()
    assert row == (
        "test.p.some_test.abc",
        "some_test",
        "fact_sales",
        "quantity",
        "pass",
        "ERROR",
        0,
    )


@pytest.mark.integration
def test_loading_appends_rather_than_replaces(audit_db) -> None:
    """The table's value is its history: yesterday's run must still be there."""
    test_database = audit_db
    load_dq_results(test_database.postgres, [sample_result()])
    load_dq_results(
        test_database.postgres,
        [sample_result(invocation_id="99999999-0000-0000-0000-000000000000", status="fail")],
    )

    with psycopg.connect(test_database.postgres.dsn) as conn:
        count = conn.execute("select count(*) from audit.dq_results").fetchone()[0]
        statuses = conn.execute(
            "select status from audit.dq_results order by dq_result_id"
        ).fetchall()
    assert count == 2
    assert [s for (s,) in statuses] == ["pass", "fail"]


@pytest.mark.integration
def test_loading_nothing_is_harmless(audit_db) -> None:
    assert load_dq_results(audit_db.postgres, []) == 0

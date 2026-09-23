"""``audit.dq_results``: one row per dbt node outcome, per invocation.

dbt already knows whether every test passed, how long it took, and how many rows
failed — but it knows it in ``target/run_results.json``, which nobody can join
against a table. This turns that artifact into SQL, so "which tests have been
failing this week, and against which model?" is a query rather than an
archaeology expedition through CI logs.

Two artifacts are read:

* ``run_results.json`` — status, failure count, duration, message per node.
* ``manifest.json`` — the static description of each node: its severity, the
  column it guards, and the model it attaches to. run_results does not carry
  these, and a failure is much harder to act on without them.

Freshness runs write ``sources.json`` instead, in the same shape, so source
freshness lands in the same table as everything else.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import psycopg

from ingestion.config import PostgresSettings

logger = logging.getLogger(__name__)

RUN_RESULTS_FILE = "run_results.json"
SOURCES_FILE = "sources.json"
MANIFEST_FILE = "manifest.json"

CREATE_DQ_RESULTS = """
create table if not exists audit.dq_results (
    dq_result_id   bigserial primary key,
    invocation_id  text        not null,
    generated_at   timestamptz not null,
    command        text        not null,
    unique_id      text        not null,
    resource_type  text        not null,
    node_name      text        not null,
    test_type      text,
    model_name     text,
    column_name    text,
    status         text        not null,
    severity       text,
    failures       integer,
    execution_time_seconds numeric(10, 3),
    message        text
);
comment on table audit.dq_results is
    'One row per dbt node outcome per invocation, parsed from run_results.json and sources.json.';
create index if not exists dq_results_invocation_idx
    on audit.dq_results (invocation_id);
create index if not exists dq_results_node_idx
    on audit.dq_results (node_name, generated_at desc);
create index if not exists dq_results_status_idx
    on audit.dq_results (status, generated_at desc);
"""

# Statuses dbt reports that mean the node did not do what it should have.
FAILING_STATUSES = frozenset({"fail", "error", "runtime error"})


@dataclass(frozen=True)
class DqResult:
    """One node's outcome in one dbt invocation."""

    invocation_id: str
    generated_at: datetime
    command: str
    unique_id: str
    resource_type: str
    node_name: str
    test_type: str | None
    model_name: str | None
    column_name: str | None
    status: str
    severity: str | None
    failures: int | None
    execution_time_seconds: float | None
    message: str | None

    @property
    def is_failure(self) -> bool:
        return self.status in FAILING_STATUSES

    def as_row(self) -> list[object]:
        return [
            self.invocation_id,
            self.generated_at,
            self.command,
            self.unique_id,
            self.resource_type,
            self.node_name,
            self.test_type,
            self.model_name,
            self.column_name,
            self.status,
            self.severity,
            self.failures,
            self.execution_time_seconds,
            self.message,
        ]


def _read_json(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"{path} not found. Run dbt first.")
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_timestamp(value: str) -> datetime:
    """dbt writes RFC 3339 with a trailing Z, which fromisoformat rejects on 3.12."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _node_lookup(manifest: dict) -> dict[str, dict]:
    """Every node and source in the manifest, keyed by unique_id."""
    return {**manifest.get("nodes", {}), **manifest.get("sources", {})}


def _model_for(node: dict) -> str | None:
    """Which model a test guards.

    dbt sets ``attached_node`` for generic tests defined in YAML. Singular tests
    have no such field, so fall back to the last model they depend on — for a
    test named after the thing it asserts about, that is the subject.
    """
    attached = node.get("attached_node")
    if attached:
        return attached.split(".")[-1]
    depends_on = node.get("depends_on", {}).get("nodes", [])
    models = [ref for ref in depends_on if ref.startswith("model.")]
    return models[-1].split(".")[-1] if models else None


def _test_type(node: dict) -> str | None:
    """The generic test's name, or 'singular' for a bespoke one."""
    if node.get("resource_type") != "test":
        return None
    metadata = node.get("test_metadata")
    if metadata and metadata.get("name"):
        return str(metadata["name"])
    return "singular"


def _build(
    result: dict,
    node: dict,
    *,
    invocation_id: str,
    generated_at: datetime,
    command: str,
) -> DqResult:
    unique_id = result["unique_id"]
    config = node.get("config", {})
    execution_time = result.get("execution_time")
    return DqResult(
        invocation_id=invocation_id,
        generated_at=generated_at,
        command=command,
        unique_id=unique_id,
        resource_type=node.get("resource_type", unique_id.split(".")[0]),
        node_name=node.get("name", unique_id.split(".")[-1]),
        test_type=_test_type(node),
        model_name=_model_for(node),
        column_name=node.get("column_name"),
        status=result["status"],
        severity=config.get("severity"),
        failures=result.get("failures"),
        execution_time_seconds=round(execution_time, 3) if execution_time is not None else None,
        message=result.get("message"),
    )


def parse_run_results(target_dir: Path) -> list[DqResult]:
    """Outcomes from the last ``dbt run``, ``test`` or ``build``."""
    run_results = _read_json(target_dir / RUN_RESULTS_FILE)
    manifest = _read_json(target_dir / MANIFEST_FILE)
    nodes = _node_lookup(manifest)
    metadata = run_results["metadata"]
    command = run_results.get("args", {}).get("which", "unknown")

    return [
        _build(
            result,
            nodes.get(result["unique_id"], {}),
            invocation_id=metadata["invocation_id"],
            generated_at=_parse_timestamp(metadata["generated_at"]),
            command=command,
        )
        for result in run_results["results"]
    ]


def _threshold(criteria: dict, key: str) -> str | None:
    value = criteria.get(key)
    if not value:
        return None
    return f"{key}={value['count']}{value['period'][0]}"


def _freshness_message(result: dict, criteria: dict) -> str | None:
    """How stale the source was, and against what thresholds."""
    max_loaded_at = result.get("max_loaded_at")
    if not max_loaded_at:
        return None
    parts = [f"max_loaded_at={max_loaded_at}"]
    age = result.get("max_loaded_at_time_ago_in_s")
    if age is not None:
        parts.append(f"age={round(age)}s")
    parts.extend(filter(None, (_threshold(criteria, k) for k in ("warn_after", "error_after"))))
    return " ".join(parts)


def parse_sources(target_dir: Path) -> list[DqResult]:
    """Outcomes from the last ``dbt source freshness``.

    Freshness writes sources.json rather than run_results.json, but the shape is
    close enough that it lands in the same table — which is the point, since
    "is the data stale?" is a data-quality question like any other.
    """
    sources = _read_json(target_dir / SOURCES_FILE)
    manifest = _read_json(target_dir / MANIFEST_FILE)
    nodes = _node_lookup(manifest)
    metadata = sources["metadata"]

    results = []
    for result in sources["results"]:
        node = nodes.get(result["unique_id"], {})
        # The thresholds live on the result, not the manifest node: a freshness
        # run records the criteria it actually applied.
        criteria = result.get("criteria") or {}
        results.append(
            DqResult(
                invocation_id=metadata["invocation_id"],
                generated_at=_parse_timestamp(metadata["generated_at"]),
                command="source freshness",
                unique_id=result["unique_id"],
                resource_type="source",
                node_name=node.get("name", result["unique_id"].split(".")[-1]),
                test_type="freshness",
                model_name=None,
                column_name=node.get("loaded_at_field"),
                status=result["status"],
                # The configured policy, not the outcome: a source with an
                # error_after threshold can break a build, one with only
                # warn_after cannot, and that is worth knowing on a passing row.
                severity="ERROR" if criteria.get("error_after") else "WARN",
                failures=None,
                execution_time_seconds=round(result.get("execution_time", 0), 3),
                message=_freshness_message(result, criteria),
            )
        )
    return results


def load_dq_results(settings: PostgresSettings, results: list[DqResult]) -> int:
    """Append results to ``audit.dq_results``, returning the row count written.

    Appends rather than replaces: the table's value is the history. A
    row-count anomaly test needs the previous run to compare against, and
    "which tests started failing on Tuesday?" needs Monday still to be there.
    """
    if not results:
        return 0

    with psycopg.connect(settings.dsn, autocommit=True) as conn:
        conn.execute("create schema if not exists audit")
        conn.execute(CREATE_DQ_RESULTS)
        with conn.cursor() as cursor:
            cursor.executemany(
                """
                insert into audit.dq_results (
                    invocation_id, generated_at, command, unique_id, resource_type,
                    node_name, test_type, model_name, column_name, status, severity,
                    failures, execution_time_seconds, message
                ) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [result.as_row() for result in results],
            )
    logger.info("wrote %d dq results", len(results))
    return len(results)

"""Typer entrypoint for the ingestion pipeline.

* ``generate`` — Phase 2, deterministic synthetic CSVs
* ``ingest``   — Phase 3, CSV + FX loading into the ``raw`` schema
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import Path

import typer

from ingestion import __version__
from ingestion.config import REPO_ROOT, Settings

app = typer.Typer(
    add_completion=False,
    help="Sales analytics ingestion pipeline.",
    no_args_is_help=True,
)


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )


@app.command()
def version() -> None:
    """Print the ingestion package version."""
    typer.echo(__version__)


@app.command()
def config() -> None:
    """Show the resolved configuration (password redacted)."""
    settings = Settings.from_env()
    typer.echo(
        f"postgres      : {settings.postgres.user}@{settings.postgres.host}:"
        f"{settings.postgres.port}/{settings.postgres.database}"
    )
    typer.echo(f"raw data dir  : {settings.raw_data_dir}")
    typer.echo(f"seed / scale  : {settings.generator_seed} / {settings.generator_scale}")
    typer.echo(f"fx api        : {settings.fx_api_base_url} (base {settings.fx_base_currency})")
    typer.echo(f"log level     : {settings.log_level}")


@app.command()
def generate(
    scale: float | None = typer.Option(
        None, "--scale", help="Row-count multiplier. 1.0 is ~8k customers / ~60k orders."
    ),
    seed: int | None = typer.Option(
        None, "--seed", help="Random seed. The same seed produces byte-identical files."
    ),
    out: Path | None = typer.Option(
        None, "--out", help="Output directory for the CSVs. Defaults to DATA_RAW_DIR."
    ),
    late_batch: bool = typer.Option(
        False,
        "--late-batch",
        help="Withhold a slice of orders into orders_late.csv / order_lines_late.csv.",
    ),
    force: bool = typer.Option(
        False, "--force", help="Overwrite an output directory that already holds CSVs."
    ),
) -> None:
    """Generate the synthetic dataset as CSVs."""
    # Imported here so `ingest version` stays fast and dependency-light.
    from ingestion.generate import generate_dataset
    from ingestion.generate.config import GeneratorConfig

    settings = Settings.from_env()
    _configure_logging(settings.log_level)

    output_dir = out or settings.raw_data_dir
    existing = sorted(output_dir.glob("*.csv")) if output_dir.exists() else []
    if existing and not force:
        typer.secho(
            f"{output_dir} already contains {len(existing)} CSV file(s). "
            "Pass --force to overwrite.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    generator_config = GeneratorConfig(
        seed=settings.generator_seed if seed is None else seed,
        scale=settings.generator_scale if scale is None else scale,
        output_dir=output_dir,
        late_batch=late_batch,
        # An explicit `ingest generate` is what refreshes the committed
        # description of the dataset; library callers and tests do not.
        write_repo_docs=True,
    )
    result = generate_dataset(generator_config)

    typer.echo("")
    typer.echo(f"{'table':<24}{'rows':>10}")
    typer.echo("-" * 34)
    for name, count in result.row_counts.items():
        typer.echo(f"{name:<24}{count:>10,}")
    typer.echo("-" * 34)
    typer.echo(f"{'total':<24}{sum(result.row_counts.values()):>10,}")
    typer.echo("")
    manifest = result.manifest
    typer.echo(
        f"injected {manifest.total_rows_affected:,} defective rows "
        f"({manifest.share_of_all_rows:.2%}) across "
        f"{len(manifest.injections)} documented issues"
    )
    typer.echo(f"wrote {len(result.paths)} CSVs to {output_dir} in {result.elapsed_seconds:.2f}s")


if __name__ == "__main__":
    app()


# --- Phase 3: ingestion -----------------------------------------------------

# Starts before the order window so staging's forward-fill has a rate to carry
# onto 2023-01-01, which is a public holiday with no published rate.
DEFAULT_FX_START = date(2022, 12, 1)
DEFAULT_FX_END = date(2026, 8, 31)


def _parse_date(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise typer.BadParameter(f"{value!r} is not a YYYY-MM-DD date") from exc


def _report(result) -> None:
    typer.echo("")
    typer.echo(f"{'table':<24}{'loaded':>10}{'replaced':>10}{'in table':>11}")
    typer.echo("-" * 55)
    for table in result.tables:
        typer.echo(
            f"{table.table:<24}{table.rows_loaded:>10,}"
            f"{table.rows_replaced:>10,}{table.total_rows:>11,}"
        )
    typer.echo("-" * 55)
    typer.echo(f"batch {result.batch_id}: {result.total_rows_loaded:,} rows loaded")


@app.command("csv")
def load_csv(
    source_dir: Path | None = typer.Option(
        None, "--source-dir", help="Directory holding the generated CSVs."
    ),
    as_of: str | None = typer.Option(
        None,
        "--as-of",
        help=(
            "Materialise customer state as of this date (YYYY-MM-DD) by replaying "
            "customer_changes.csv. Defaults to current state."
        ),
    ),
    include_delta: bool = typer.Option(
        False, "--include-delta", help="Also load orders_late.csv / order_lines_late.csv."
    ),
    only: list[str] | None = typer.Option(
        None,
        "--only",
        help=(
            "Load only these raw tables (repeatable). The replay loop uses "
            "--only customers to reload one table per as-of step."
        ),
    ),
    batch_id: str | None = typer.Option(None, "--batch-id", help="Override the batch id."),
) -> None:
    """Load the generated CSVs into the raw schema."""
    from ingestion.load.loaders import ingest_csvs

    settings = Settings.from_env()
    _configure_logging(settings.log_level)
    try:
        result = ingest_csvs(
            settings,
            batch_id=batch_id,
            source_dir=source_dir,
            as_of=_parse_date(as_of),
            include_delta=include_delta,
            only=only,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--only") from exc
    _report(result)


@app.command("fx")
def load_fx(
    start: str = typer.Option(
        DEFAULT_FX_START.isoformat(), "--start", help="First rate date (YYYY-MM-DD)."
    ),
    end: str = typer.Option(
        DEFAULT_FX_END.isoformat(), "--end", help="Last rate date (YYYY-MM-DD)."
    ),
    batch_id: str | None = typer.Option(None, "--batch-id", help="Override the batch id."),
) -> None:
    """Fetch ECB reference rates from Frankfurter and load them into raw."""
    from ingestion.load.loaders import ingest_fx

    settings = Settings.from_env()
    _configure_logging(settings.log_level)
    result = ingest_fx(
        settings,
        batch_id=batch_id,
        start=_parse_date(start),
        end=_parse_date(end),
    )
    _report(result)


# --- Phase 8: data quality --------------------------------------------------

DEFAULT_TARGET_DIR = REPO_ROOT / "warehouse" / "target"


@app.command("dq-publish")
def dq_publish(
    target_dir: Path | None = typer.Option(
        None, "--target-dir", help="dbt target/ directory holding the artifacts."
    ),
    sources: bool = typer.Option(
        False,
        "--sources",
        help="Publish sources.json from `dbt source freshness` instead of run_results.json.",
    ),
) -> None:
    """Parse dbt's artifacts into audit.dq_results."""
    from ingestion.quality import load_dq_results, parse_run_results, parse_sources

    settings = Settings.from_env()
    _configure_logging(settings.log_level)
    directory = target_dir or DEFAULT_TARGET_DIR

    try:
        results = parse_sources(directory) if sources else parse_run_results(directory)
    except FileNotFoundError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    written = load_dq_results(settings.postgres, results)

    by_status: dict[str, int] = {}
    for result in results:
        by_status[result.status] = by_status.get(result.status, 0) + 1

    typer.echo("")
    typer.echo(f"{'status':<16}{'nodes':>8}")
    typer.echo("-" * 24)
    for status in sorted(by_status):
        typer.echo(f"{status:<16}{by_status[status]:>8,}")
    typer.echo("-" * 24)
    typer.echo(f"wrote {written:,} rows to audit.dq_results")

    failures = [r for r in results if r.is_failure]
    if failures:
        typer.echo("")
        typer.secho(f"{len(failures)} failing node(s):", fg=typer.colors.RED)
        for result in failures[:20]:
            typer.echo(f"  {result.status:<8} {result.node_name}")


@app.command("data-dictionary")
def data_dictionary(
    target_dir: Path | None = typer.Option(
        None, "--target-dir", help="dbt target/ directory holding the artifacts."
    ),
    output: Path | None = typer.Option(None, "--output", help="Where to write the dictionary."),
) -> None:
    """Generate docs/data_dictionary.md from dbt's manifest and catalogue."""
    from ingestion.quality import generate

    settings = Settings.from_env()
    _configure_logging(settings.log_level)

    directory = target_dir or DEFAULT_TARGET_DIR
    destination = output or (REPO_ROOT / "docs" / "data_dictionary.md")

    try:
        models, undocumented = generate(directory, destination)
    except FileNotFoundError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"wrote {destination.relative_to(REPO_ROOT)} — {models} models")
    if undocumented:
        typer.secho(
            f"{undocumented} column(s) have no description; they are listed in the document",
            fg=typer.colors.YELLOW,
        )
    else:
        typer.secho("every column is documented", fg=typer.colors.GREEN)


@app.command("dq-summary")
def dq_summary(
    limit: int = typer.Option(20, "--limit", help="Rows to show."),
) -> None:
    """Show the most recent data-quality outcomes that were not clean."""
    import psycopg

    settings = Settings.from_env()
    _configure_logging(settings.log_level)

    with psycopg.connect(settings.postgres.dsn) as conn:
        exists = conn.execute("select to_regclass('audit.dq_results') is not null").fetchone()
        if not exists or not exists[0]:
            typer.secho(
                "audit.dq_results does not exist yet. Run `make dq` first.",
                fg=typer.colors.YELLOW,
                err=True,
            )
            raise typer.Exit(code=1)

        # Skips are excluded: when an upstream test fails dbt skips everything
        # downstream, so a single real failure can bury itself under a hundred
        # consequences. The count is reported separately instead.
        rows = conn.execute(
            """
            select generated_at, status, severity, node_name, model_name, failures
            from audit.dq_results
            where status not in ('pass', 'success', 'skipped')
            order by generated_at desc, status, node_name
            limit %s
            """,
            [limit],
        ).fetchall()
        skipped = conn.execute(
            """
            select count(*) from audit.dq_results
            where status = 'skipped'
                and invocation_id = (
                    select invocation_id from audit.dq_results
                    order by generated_at desc limit 1
                )
            """
        ).fetchone()[0]

    if not rows:
        typer.secho("no warnings or failures recorded", fg=typer.colors.GREEN)
        return

    def truncate(value: str, width: int) -> str:
        return value if len(value) <= width else value[: width - 1] + "\u2026"

    typer.echo("")
    typer.echo(f"{'when':<22}{'status':<9}{'severity':<10}{'model':<22}{'check':<42}{'rows':>7}")
    typer.echo("-" * 112)
    for generated_at, status, severity, node_name, model_name, failures in rows:
        typer.echo(
            f"{generated_at:%Y-%m-%d %H:%M:%S}  {status:<9}{severity or '':<10}"
            f"{truncate(model_name or '-', 20):<22}{truncate(node_name, 40):<42}"
            f"{failures if failures is not None else '':>7}"
        )

    if skipped:
        typer.echo("")
        typer.echo(f"{skipped} node(s) skipped in the latest run, downstream of a failure")


@app.command("all")
def load_all(
    source_dir: Path | None = typer.Option(
        None, "--source-dir", help="Directory holding the generated CSVs."
    ),
    as_of: str | None = typer.Option(
        None, "--as-of", help="Materialise customer state as of this date (YYYY-MM-DD)."
    ),
    include_delta: bool = typer.Option(
        False, "--include-delta", help="Also load orders_late.csv / order_lines_late.csv."
    ),
    only: list[str] | None = typer.Option(
        None,
        "--only",
        help=(
            "Load only these raw tables (repeatable). The replay loop uses "
            "--only customers to reload one table per as-of step."
        ),
    ),
    start: str = typer.Option(DEFAULT_FX_START.isoformat(), "--fx-start"),
    end: str = typer.Option(DEFAULT_FX_END.isoformat(), "--fx-end"),
) -> None:
    """Load CSVs and FX rates in one batch."""
    from ingestion.load.loaders import BatchResult, ingest_csvs, ingest_fx, new_batch_id

    settings = Settings.from_env()
    _configure_logging(settings.log_level)
    batch = new_batch_id()

    try:
        csv_result = ingest_csvs(
            settings,
            batch_id=batch,
            source_dir=source_dir,
            as_of=_parse_date(as_of),
            include_delta=include_delta,
            only=only,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--only") from exc
    fx_result = ingest_fx(settings, batch_id=batch, start=_parse_date(start), end=_parse_date(end))
    _report(BatchResult(batch_id=batch, tables=[*csv_result.tables, *fx_result.tables]))
